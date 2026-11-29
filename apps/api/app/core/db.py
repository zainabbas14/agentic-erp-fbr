"""Database engine and the tenant context that drives Postgres row-level security.

Every request sets two transaction-local settings:
    app.tenant_id  -> the business the caller is acting in
    app.user_id    -> the authenticated user
RLS policies (see the 0001 migration) compare rows against these. Because they are
SET LOCAL, they vanish at commit, so we re-apply them at the start of every
transaction via the `after_begin` hook below.
"""

import uuid
from collections.abc import Iterator
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, SessionTransaction, sessionmaker

from app.core.config import get_settings

engine = create_engine(get_settings().database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

TENANT_KEY = "tenant_id"
USER_KEY = "user_id"


def _apply_context(conn: Connection, info: dict[str, Any]) -> None:
    conn.execute(
        text(
            "SELECT set_config('app.tenant_id', :tid, true), set_config('app.user_id', :uid, true)"
        ),
        {"tid": str(info.get(TENANT_KEY) or ""), "uid": str(info.get(USER_KEY) or "")},
    )


@event.listens_for(Session, "after_begin")
def _on_begin(session: Session, transaction: SessionTransaction, connection: Connection) -> None:
    _apply_context(connection, session.info)


def set_context(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> None:
    """Set the RLS context for this session (now and for every later transaction)."""
    if tenant_id is not None:
        session.info[TENANT_KEY] = tenant_id
    if user_id is not None:
        session.info[USER_KEY] = user_id
    if session.in_transaction():
        _apply_context(session.connection(), session.info)


def get_db() -> Iterator[Session]:
    """Routes that write call `db.commit()` themselves, so the commit happens before the
    response is built and a failed commit becomes an error response, not a silent loss."""
    session = SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
