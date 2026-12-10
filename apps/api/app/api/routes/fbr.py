import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from app.core import crypto
from app.core.config import get_settings
from app.core.deps import Context, deny_in_demo, get_context, require_role
from app.models import DocType, Document, FbrAttempt, FbrStatus, Role
from app.schemas import (
    DocumentSummary,
    FbrAttemptOut,
    FbrSettingsIn,
    FbrSettingsOut,
    FbrValidationOut,
    Listing,
)
from app.services import documents as docs
from app.services.fbr import preflight, submit

router = APIRouter(tags=["FBR digital invoicing"])
owner = require_role(Role.owner)
finance = require_role(Role.owner, Role.accountant)


def _settings_out(ctx: Context) -> FbrSettingsOut:
    base = get_settings().fbr_api_base
    t = ctx.tenant
    return FbrSettingsOut(
        enabled=t.fbr_enabled,
        environment=t.fbr_environment,
        token_hint=t.fbr_token_hint,
        api_base=base,
        using_mock="gw.fbr.gov.pk" not in base,
    )


@router.get("/fbr/settings", response_model=FbrSettingsOut)
def get_fbr_settings(ctx: Context = Depends(get_context)) -> FbrSettingsOut:
    return _settings_out(ctx)


@router.put("/fbr/settings", response_model=FbrSettingsOut)
def update_fbr_settings(body: FbrSettingsIn, ctx: Context = Depends(owner)) -> FbrSettingsOut:
    deny_in_demo(ctx, "Changing FBR credentials")
    t = ctx.tenant
    if body.token is not None:
        token = body.token.strip()
        t.fbr_token_encrypted, t.fbr_token_hint = crypto.encrypt(token), crypto.hint(token)
    if body.environment is not None:
        t.fbr_environment = body.environment
    if body.enabled is not None:
        if body.enabled and not t.fbr_token_encrypted:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Save a PRAL token before enabling"
            )
        t.fbr_enabled = body.enabled
    ctx.db.commit()
    return _settings_out(ctx)


@router.get("/fbr/submissions", response_model=Listing[DocumentSummary])
def list_submissions(
    ctx: Context = Depends(get_context),
    status_: FbrStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
) -> Listing[DocumentSummary]:
    base = select(Document).where(
        Document.tenant_id == ctx.tenant.id, Document.fbr_status.is_not(None)
    )
    if status_:
        base = base.where(Document.fbr_status == status_)
    total = ctx.db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = ctx.db.scalars(base.order_by(Document.posted_at.desc()).limit(limit))
    return Listing[DocumentSummary](
        items=[DocumentSummary.model_validate(d) for d in rows], total=total
    )


@router.get("/fbr/summary")
def submission_summary(ctx: Context = Depends(get_context)) -> dict[str, int]:
    rows = ctx.db.execute(
        select(Document.fbr_status, func.count())
        .where(Document.tenant_id == ctx.tenant.id, Document.fbr_status.is_not(None))
        .group_by(Document.fbr_status)
    ).all()
    counts = {s.value: 0 for s in FbrStatus}
    counts.update({s.value: n for s, n in rows if s is not None})
    return counts


@router.get("/documents/{doc_id}/fbr/attempts", response_model=list[FbrAttemptOut])
def attempts(doc_id: uuid.UUID, ctx: Context = Depends(finance)) -> list[FbrAttempt]:
    docs.get(ctx.db, ctx.tenant.id, doc_id)
    return list(
        ctx.db.scalars(
            select(FbrAttempt)
            .where(FbrAttempt.tenant_id == ctx.tenant.id, FbrAttempt.document_id == doc_id)
            .order_by(FbrAttempt.id.desc())
        )
    )


@router.post("/documents/{doc_id}/fbr/retry", response_model=DocumentSummary)
def retry(doc_id: uuid.UUID, ctx: Context = Depends(finance)) -> DocumentSummary:
    doc = docs.get(ctx.db, ctx.tenant.id, doc_id, lock=True)
    try:
        submit.retry(doc)
    except ValueError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    ctx.db.commit()
    return DocumentSummary.model_validate(doc)


@router.post("/documents/{doc_id}/fbr/validate", response_model=FbrValidationOut)
def validate(doc_id: uuid.UUID, ctx: Context = Depends(get_context)) -> FbrValidationOut:
    """Check an invoice (draft or posted) against FBR without registering it: local
    pre-flight first, then PRAL's validate endpoint."""
    doc = docs.get(ctx.db, ctx.tenant.id, doc_id)
    if doc.doc_type != DocType.sales_invoice:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only sales invoices go to FBR")
    issues = preflight.problems(doc, ctx.tenant)
    if issues:
        return FbrValidationOut(
            valid=False,
            outcome="preflight",
            errors=[{"item": "", "code": "", "message": m} for m in issues],
            message="Fix these first",
        )
    try:
        res = submit.validate(doc, ctx.tenant)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e)) from None
    outcome = res.outcome
    return FbrValidationOut(
        valid=outcome == "accepted",
        outcome=outcome,
        errors=res.errors
        or (
            [] if outcome == "accepted" else [{"item": "", "code": "", "message": res.error or ""}]
        ),
        message="FBR would accept this invoice" if outcome == "accepted" else res.error,
    )
