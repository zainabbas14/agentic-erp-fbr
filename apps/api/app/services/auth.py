import uuid
from dataclasses import dataclass

from fastapi import Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import set_context
from app.core.security import create_token
from app.models import Membership, Role, User
from app.schemas import TokenOut

REFRESH_COOKIE = "erp_refresh"


@dataclass(frozen=True)
class AuthLookup:
    id: uuid.UUID
    password_hash: str
    is_active: bool
    token_version: int


def lookup_user_by_email(db: Session, email: str) -> AuthLookup | None:
    """The users table is RLS-protected, so an anonymous caller can't read it. Login goes
    through a narrow SECURITY DEFINER function that returns only what auth needs."""
    row = db.execute(
        text("SELECT id, password_hash, is_active, token_version FROM auth_lookup_user(:e)"),
        {"e": email},
    ).first()
    return AuthLookup(*row) if row else None


def load_self(db: Session, user_id: uuid.UUID) -> User:
    set_context(db, user_id=user_id)
    user = db.get(User, user_id)
    if user is None:  # pragma: no cover - lookup and RLS disagree only if data is corrupt
        raise LookupError("user vanished")
    return user


def default_membership(db: Session, user_id: uuid.UUID) -> Membership | None:
    """Oldest active membership: the business a user lands in after login."""
    set_context(db, user_id=user_id)
    return db.scalar(
        select(Membership)
        .where(Membership.user_id == user_id, Membership.is_active.is_(True))
        .order_by(Membership.created_at)
        .limit(1)
    )


def issue_tokens(response: Response, user: User, tenant_id: uuid.UUID, role: Role) -> TokenOut:
    access, ttl = create_token(
        user_id=user.id, tenant_id=tenant_id, token_version=user.token_version, token_type="access"
    )
    refresh, refresh_ttl = create_token(
        user_id=user.id, tenant_id=tenant_id, token_version=user.token_version, token_type="refresh"
    )
    s = get_settings()
    response.set_cookie(
        REFRESH_COOKIE,
        refresh,
        max_age=refresh_ttl,
        httponly=True,
        secure=s.is_production,
        samesite="lax",
        path="/",
    )
    return TokenOut(
        access_token=access, refresh_token=refresh, expires_in=ttl, tenant_id=tenant_id, role=role
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path="/")
