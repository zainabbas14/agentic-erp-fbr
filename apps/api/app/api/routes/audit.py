from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.core.deps import Context, require_role
from app.models import AuditLog, Role
from app.schemas import AuditLogOut, Page

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=Page[AuditLogOut])
def list_audit_logs(
    ctx: Context = Depends(require_role(Role.owner, Role.accountant)),
    entity_type: str | None = None,
    before: int | None = Query(default=None, description="Cursor: id of the last item seen"),
    limit: int = Query(default=50, ge=1, le=200),
) -> Page[AuditLogOut]:
    q = select(AuditLog).where(AuditLog.tenant_id == ctx.tenant.id)
    if entity_type:
        q = q.where(AuditLog.entity_type == entity_type)
    if before:
        q = q.where(AuditLog.id < before)
    rows = list(ctx.db.scalars(q.order_by(AuditLog.id.desc()).limit(limit + 1)).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    return Page[AuditLogOut](
        items=[AuditLogOut.model_validate(r) for r in rows],
        next_cursor=rows[-1].id if has_more and rows else None,
    )
