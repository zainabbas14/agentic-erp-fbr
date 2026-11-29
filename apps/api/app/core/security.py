import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.config import get_settings

_hasher = PasswordHasher()

# Used to keep login timing similar whether or not the email exists.
_DUMMY_HASH = _hasher.hash("timing-equaliser")

TokenType = Literal["access", "refresh"]


def hash_password(password: str) -> str:
    return str(_hasher.hash(password))


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return bool(_hasher.verify(password_hash or _DUMMY_HASH, password)) and bool(password_hash)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_token(
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    token_version: int,
    token_type: TokenType,
) -> tuple[str, int]:
    """Return (jwt, ttl_seconds). Roles are NOT in the token: they are read from the DB
    on every request so a demotion takes effect immediately."""
    s = get_settings()
    ttl = (
        timedelta(minutes=s.access_token_ttl_minutes)
        if token_type == "access"
        else timedelta(days=s.refresh_token_ttl_days)
    )
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "tid": str(tenant_id),
        "ver": token_version,
        "typ": token_type,
        "iat": now,
        "exp": now + ttl,
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm), int(ttl.total_seconds())


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    s = get_settings()
    payload: dict[str, Any] = jwt.decode(
        token,
        s.jwt_secret,
        algorithms=[s.jwt_algorithm],
        options={"require": ["sub", "tid", "ver", "typ", "exp"]},
    )
    if payload.get("typ") != expected_type:
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def new_invite_token(tenant_id: uuid.UUID) -> tuple[str, str]:
    """Invite tokens are '<tenant_id>.<secret>'. The tenant prefix lets us set the RLS
    tenant context before looking the invite up; only the secret's hash is stored."""
    secret = secrets.token_urlsafe(32)
    return f"{tenant_id}.{secret}", hash_secret(secret)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()
