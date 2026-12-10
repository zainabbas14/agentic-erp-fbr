import uuid
from datetime import UTC, datetime

import jwt
from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import set_context
from app.core.deps import Context, get_context, get_public_db, load_membership
from app.core.ratelimit import limit
from app.core.security import decode_token, hash_password, hash_secret, verify_password
from app.models import Invitation, Membership, Role, Tenant, User, Warehouse
from app.schemas import AcceptInviteIn, LoginIn, RefreshIn, SignupIn, SwitchTenantIn, TokenOut
from app.services.audit import record_event
from app.services.auth import (
    REFRESH_COOKIE,
    clear_refresh_cookie,
    default_membership,
    issue_tokens,
    load_self,
    lookup_user_by_email,
)

router = APIRouter(prefix="/auth", tags=["auth"])

_BAD_LOGIN = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
_BAD_REFRESH = HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired, please log in")


_signup_limit = limit("signup", lambda: get_settings().signup_limit_per_hour, 3600)
_login_limit = limit("login", lambda: get_settings().login_limit_per_15min, 900)


@router.post(
    "/signup",
    response_model=TokenOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_signup_limit)],
)
def signup(body: SignupIn, response: Response, db: Session = Depends(get_public_db)) -> TokenOut:
    """Create a business, its first user and make that user the owner."""
    if lookup_user_by_email(db, body.email):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")

    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    set_context(db, tenant_id=tenant_id, user_id=user_id)  # RLS WITH CHECK needs these first

    tenant = Tenant(id=tenant_id, name=body.business_name.strip())
    user = User(
        id=user_id,
        email=body.email,
        full_name=body.full_name.strip(),
        password_hash=hash_password(body.password),
    )
    db.add_all([tenant, user])
    db.flush()
    db.add(Membership(tenant_id=tenant_id, user_id=user_id, role=Role.owner))
    db.add(Warehouse(tenant_id=tenant_id, code="MAIN", name="Main warehouse", is_default=True))
    db.commit()
    return issue_tokens(response, user, tenant_id, Role.owner)


@router.post("/login", response_model=TokenOut, dependencies=[Depends(_login_limit)])
def login(body: LoginIn, response: Response, db: Session = Depends(get_public_db)) -> TokenOut:
    found = lookup_user_by_email(db, body.email)
    if not verify_password(body.password, found.password_hash if found else None):
        raise _BAD_LOGIN
    if found is None or not found.is_active:
        raise _BAD_LOGIN

    m = (
        load_membership(db, found.id, body.tenant_id)
        if body.tenant_id
        else default_membership(db, found.id)
    )
    if m is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No active business for this account")

    set_context(db, tenant_id=m.tenant_id, user_id=found.id)
    record_event(db, entity_type="users", entity_id=str(found.id), action="login")
    db.commit()
    return issue_tokens(response, m.user, m.tenant_id, m.role)


@router.post("/refresh", response_model=TokenOut)
def refresh(
    response: Response,
    body: RefreshIn | None = None,
    cookie_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    db: Session = Depends(get_public_db),
) -> TokenOut:
    token = (body.refresh_token if body else None) or cookie_token
    if not token:
        raise _BAD_REFRESH
    try:
        claims = decode_token(token, "refresh")
        user_id, tenant_id = uuid.UUID(claims["sub"]), uuid.UUID(claims["tid"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise _BAD_REFRESH from None

    m = load_membership(db, user_id, tenant_id)
    if m is None or m.user.token_version != claims["ver"]:
        clear_refresh_cookie(response)
        raise _BAD_REFRESH
    return issue_tokens(response, m.user, tenant_id, m.role)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response) -> None:
    clear_refresh_cookie(response)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(response: Response, ctx: Context = Depends(get_context)) -> None:
    """Revoke every access and refresh token this user holds, on every device."""
    ctx.user.token_version += 1
    record_event(ctx.db, entity_type="users", entity_id=str(ctx.user.id), action="logout_all")
    ctx.db.commit()
    clear_refresh_cookie(response)


@router.post("/switch-tenant", response_model=TokenOut)
def switch_tenant(
    body: SwitchTenantIn, response: Response, ctx: Context = Depends(get_context)
) -> TokenOut:
    m = load_membership(ctx.db, ctx.user.id, body.tenant_id)
    if m is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You are not a member of that business")
    record_event(ctx.db, entity_type="tenants", entity_id=str(m.tenant_id), action="switch_in")
    ctx.db.commit()
    return issue_tokens(response, ctx.user, m.tenant_id, m.role)


@router.post("/accept-invite", response_model=TokenOut, dependencies=[Depends(_login_limit)])
def accept_invite(
    body: AcceptInviteIn, response: Response, db: Session = Depends(get_public_db)
) -> TokenOut:
    invalid = HTTPException(status.HTTP_400_BAD_REQUEST, "This invite link is invalid or expired")
    try:
        tenant_part, secret = body.token.split(".", 1)
        tenant_id = uuid.UUID(tenant_part)
    except ValueError:
        raise invalid from None

    set_context(db, tenant_id=tenant_id)
    inv = db.scalar(
        select(Invitation).where(Invitation.token_hash == hash_secret(secret)).with_for_update()
    )
    now = datetime.now(UTC)
    if inv is None or inv.accepted_at or inv.revoked_at or inv.expires_at <= now:
        raise invalid

    found = lookup_user_by_email(db, inv.email)
    if found:
        # Existing account: prove ownership with its password.
        if not found.is_active or not verify_password(body.password, found.password_hash):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong password for this account")
        user = load_self(db, found.id)
    else:
        if not body.full_name or len(body.password) < 10:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Full name and a password of at least 10 characters are required",
            )
        user_id = uuid.uuid4()
        set_context(db, user_id=user_id)
        user = User(
            id=user_id,
            email=inv.email,
            full_name=body.full_name.strip(),
            password_hash=hash_password(body.password),
        )
        db.add(user)
        db.flush()

    set_context(db, user_id=user.id)
    existing = db.scalar(
        select(Membership).where(Membership.tenant_id == tenant_id, Membership.user_id == user.id)
    )
    if existing:
        existing.role, existing.is_active = inv.role, True
    else:
        db.add(Membership(tenant_id=tenant_id, user_id=user.id, role=inv.role))
    inv.accepted_at = now
    db.commit()
    return issue_tokens(response, user, tenant_id, inv.role)
