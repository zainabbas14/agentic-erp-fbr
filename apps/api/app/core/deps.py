import ipaddress
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db, set_context
from app.core.security import decode_token
from app.models import Membership, Role, Tenant, User
from app.services.audit import REQUEST_META_KEY, RequestMeta

bearer = HTTPBearer(auto_error=False)

_UNAUTHORIZED = HTTPException(
    status.HTTP_401_UNAUTHORIZED,
    "Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


@dataclass(frozen=True)
class Context:
    """Who is calling and which business they are acting in."""

    db: Session
    user: User
    tenant: Tenant
    membership: Membership

    @property
    def role(self) -> Role:
        return self.membership.role


def _valid_ip(host: str | None) -> str | None:
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


def request_meta(request: Request) -> RequestMeta:
    return RequestMeta(
        ip=_valid_ip(request.client.host if request.client else None),
        user_agent=(request.headers.get("user-agent") or "")[:300] or None,
        request_id=request.headers.get("x-request-id"),
    )


def get_public_db(request: Request, db: Session = Depends(get_db)) -> Session:
    """DB session for unauthenticated routes; still records request metadata for audit."""
    db.info[REQUEST_META_KEY] = request_meta(request)
    return db


def load_membership(db: Session, user_id: uuid.UUID, tenant_id: uuid.UUID) -> Membership | None:
    set_context(db, tenant_id=tenant_id, user_id=user_id)
    m = db.scalar(
        select(Membership).where(
            Membership.user_id == user_id,
            Membership.tenant_id == tenant_id,
            Membership.is_active.is_(True),
        )
    )
    if m is None or not m.user.is_active or m.user.deleted_at or m.tenant.deleted_at:
        return None
    return m


def get_context(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_public_db),
) -> Context:
    if creds is None:
        raise _UNAUTHORIZED
    try:
        claims = decode_token(creds.credentials, "access")
        user_id = uuid.UUID(claims["sub"])
        tenant_id = uuid.UUID(claims["tid"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise _UNAUTHORIZED from None

    m = load_membership(db, user_id, tenant_id)
    if m is None or m.user.token_version != claims["ver"]:
        raise _UNAUTHORIZED
    return Context(db=db, user=m.user, tenant=m.tenant, membership=m)


def require_role(*roles: Role) -> Callable[[Context], Context]:
    allowed = frozenset(roles)

    def _guard(ctx: Context = Depends(get_context)) -> Context:
        if ctx.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role cannot do this")
        return ctx

    return _guard


def deny_in_demo(ctx: Context, what: str) -> None:
    """Demo sandboxes are public: anything that reaches outside the sandbox (real FBR or
    WhatsApp credentials, invitations, new businesses that would outlive it) is off."""
    if ctx.tenant.is_demo:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"{what} is turned off in the demo. Sign up to use it."
        )
