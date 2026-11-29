"""Automatic audit trail.

Any model with `__audited__ = True` gets a row in `audit_logs` for every insert, update
and soft/hard delete, written in the same transaction as the change itself, so a change
can never be committed without its audit entry. Request metadata (actor, IP, user agent,
request id) is read from `session.info`, populated by the auth dependency.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session, UOWTransaction

from app.core.db import TENANT_KEY, USER_KEY
from app.models import AuditLog, Base

REQUEST_META_KEY = "request_meta"
REDACTED = "[redacted]"
_SKIP = {"created_at", "updated_at"}


@dataclass(frozen=True)
class RequestMeta:
    ip: str | None = None
    user_agent: str | None = None
    request_id: str | None = None


def _jsonable(value: Any) -> Any:
    if isinstance(value, uuid.UUID | Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return value


def _column_keys(obj: Base) -> list[str]:
    return [c.key for c in inspect(obj).mapper.column_attrs if c.key not in _SKIP]


def _snapshot(obj: Base) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in _column_keys(obj):
        out[key] = REDACTED if key in obj.__audit_redact__ else _jsonable(getattr(obj, key))
    return out


def _diff(obj: Base) -> dict[str, Any]:
    state = inspect(obj)
    out: dict[str, Any] = {}
    for key in _column_keys(obj):
        hist = state.attrs[key].history
        if not hist.has_changes():
            continue
        if key in obj.__audit_redact__:
            out[key] = {"from": REDACTED, "to": REDACTED}
        else:
            old = hist.deleted[0] if hist.deleted else None
            new = hist.added[0] if hist.added else None
            out[key] = {"from": _jsonable(old), "to": _jsonable(new)}
    return out


def _entry(session: Session, obj: Base, action: str, changes: dict[str, Any]) -> AuditLog | None:
    tenant_id = getattr(obj, "tenant_id", None) or session.info.get(TENANT_KEY)
    if tenant_id is None:
        return None
    if getattr(obj, "id", None) is None:
        # Python-side default hasn't fired yet; assign now so the audit row can reference it.
        obj.id = uuid.uuid4()  # type: ignore[attr-defined]
    meta: RequestMeta = session.info.get(REQUEST_META_KEY) or RequestMeta()
    return AuditLog(
        tenant_id=tenant_id,
        actor_user_id=session.info.get(USER_KEY),
        action=action,
        entity_type=type(obj).__tablename__,
        entity_id=str(obj.id),  # type: ignore[attr-defined]
        changes=changes,
        ip=meta.ip,
        user_agent=meta.user_agent,
        request_id=meta.request_id,
    )


@event.listens_for(Session, "before_flush")
def _audit_before_flush(session: Session, flush_context: UOWTransaction, instances: Any) -> None:
    entries: list[AuditLog | None] = []
    for obj in session.new:
        if isinstance(obj, Base) and obj.__audited__:
            created = {k: v for k, v in _snapshot(obj).items() if v is not None}
            entries.append(_entry(session, obj, "create", created))
    for obj in session.dirty:
        if isinstance(obj, Base) and obj.__audited__ and session.is_modified(obj):
            changes = _diff(obj)
            if not changes:
                continue
            action = (
                "delete" if "deleted_at" in changes and changes["deleted_at"]["to"] else "update"
            )
            entries.append(_entry(session, obj, action, changes))
    for obj in session.deleted:
        if isinstance(obj, Base) and obj.__audited__:
            entries.append(_entry(session, obj, "delete", _snapshot(obj)))
    for e in entries:
        if e is not None:
            session.add(e)


def record_event(
    session: Session,
    *,
    entity_type: str,
    entity_id: str | None,
    action: str = "event",
    details: dict[str, Any] | None = None,
) -> None:
    """Log a non-CRUD event such as login, logout_all, tenant_switch or invite_accepted."""
    tenant_id = session.info.get(TENANT_KEY)
    if tenant_id is None:
        return
    meta: RequestMeta = session.info.get(REQUEST_META_KEY) or RequestMeta()
    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=session.info.get(USER_KEY),
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            changes=details or {},
            ip=meta.ip,
            user_agent=meta.user_agent,
            request_id=meta.request_id,
        )
    )
