import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select

from app.core.deps import Context, get_context
from app.models import (
    PURCHASE_TYPES,
    DocStatus,
    DocType,
    Document,
    PaymentDirection,
    Role,
)
from app.schemas import (
    ConvertIn,
    DocLink,
    DocumentCreate,
    DocumentOut,
    DocumentSummary,
    DocumentUpdate,
    Listing,
    OutstandingDoc,
    PostIn,
)
from app.services import documents as svc

router = APIRouter(prefix="/documents", tags=["sales & purchase documents"])

WRITERS: dict[DocType, frozenset[Role]] = {
    DocType.quotation: frozenset({Role.owner, Role.accountant, Role.sales}),
    DocType.sales_order: frozenset({Role.owner, Role.accountant, Role.sales}),
    DocType.sales_invoice: frozenset({Role.owner, Role.accountant, Role.sales}),
    DocType.credit_note: frozenset({Role.owner, Role.accountant}),
    **{t: frozenset({Role.owner, Role.accountant}) for t in PURCHASE_TYPES},
}
# Only created by converting a source document.
CONVERT_ONLY = frozenset({DocType.credit_note})


def _guard(ctx: Context, doc_type: DocType) -> svc.Actor:
    if ctx.role not in WRITERS[doc_type]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Your role can't change {doc_type.value}s")
    return svc.Actor(tenant=ctx.tenant, user_id=ctx.user.id)


def _summary(d: Document) -> DocumentSummary:
    out = DocumentSummary.model_validate(d)
    out.outstanding = svc.outstanding(d)
    return out


def _link(d: Document) -> DocLink:
    return DocLink(id=d.id, doc_type=d.doc_type, number=d.number, status=d.status, total=d.total)


def _full(ctx: Context, d: Document) -> DocumentOut:
    out = DocumentOut.model_validate(d)
    out.outstanding = svc.outstanding(d)
    if d.source_id:
        out.source = _link(svc.get(ctx.db, ctx.tenant.id, d.source_id))
    out.children = [
        _link(c)
        for c in ctx.db.scalars(
            select(Document)
            .where(Document.tenant_id == ctx.tenant.id, Document.source_id == d.id)
            .order_by(Document.created_at)
        )
    ]
    acts = svc.allowed_actions(d)
    if ctx.role not in WRITERS[d.doc_type]:
        acts = [a for a in acts if a == "pay"]
    if svc.CHILD_OF.get(d.doc_type) and ctx.role not in WRITERS[svc.CHILD_OF[d.doc_type]]:
        acts = [a for a in acts if not a.startswith("convert:")]
    out.allowed_actions = acts
    return out


@router.get("", response_model=Listing[DocumentSummary])
def list_documents(
    ctx: Context = Depends(get_context),
    type: list[DocType] = Query(default=[]),
    status_: list[DocStatus] = Query(default=[], alias="status"),
    party_id: uuid.UUID | None = None,
    q: str | None = Query(default=None, max_length=64, description="Number, party or reference"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Listing[DocumentSummary]:
    base = select(Document).where(Document.tenant_id == ctx.tenant.id)
    if type:
        base = base.where(Document.doc_type.in_(type))
    if status_:
        base = base.where(Document.status.in_(status_))
    if party_id:
        base = base.where(Document.party_id == party_id)
    if q:
        like = f"%{q.strip()}%"
        base = base.where(
            or_(
                Document.number.ilike(like),
                Document.party_name.ilike(like),
                Document.reference.ilike(like),
            )
        )
    total = ctx.db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = ctx.db.scalars(
        base.order_by(Document.doc_date.desc(), Document.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return Listing[DocumentSummary](items=[_summary(d) for d in rows], total=total)


@router.get("/outstanding", response_model=list[OutstandingDoc])
def outstanding_documents(
    party_id: uuid.UUID, direction: PaymentDirection, ctx: Context = Depends(get_context)
) -> list[OutstandingDoc]:
    """Open invoices (for a receipt) or bills (for a payment), oldest first."""
    doc_type = (
        DocType.sales_invoice if direction == PaymentDirection.incoming else DocType.purchase_bill
    )
    rows = ctx.db.scalars(
        select(Document)
        .where(
            Document.tenant_id == ctx.tenant.id,
            Document.party_id == party_id,
            Document.doc_type == doc_type,
            Document.status == DocStatus.posted,
            Document.total > Document.amount_settled,
        )
        .order_by(Document.due_date.nulls_last(), Document.doc_date)
    )
    return [
        OutstandingDoc(
            id=d.id,
            doc_type=d.doc_type,
            number=d.number or "",
            doc_date=d.doc_date,
            due_date=d.due_date,
            total=d.total,
            outstanding=d.total - d.amount_settled,
        )
        for d in rows
    ]


@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def create_document(body: DocumentCreate, ctx: Context = Depends(get_context)) -> DocumentOut:
    actor = _guard(ctx, body.doc_type)
    if body.doc_type in CONVERT_ONLY:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Create credit notes from the invoice they correct"
        )
    if any(ln.source_line_id for ln in body.lines):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Use convert to build from another document"
        )
    doc = svc.create_draft(ctx.db, actor, body.doc_type, body)
    ctx.db.commit()
    ctx.db.expire_all()
    return _full(ctx, doc)


@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: uuid.UUID, ctx: Context = Depends(get_context)) -> DocumentOut:
    return _full(ctx, svc.get(ctx.db, ctx.tenant.id, doc_id))


@router.put("/{doc_id}", response_model=DocumentOut)
def update_document(
    doc_id: uuid.UUID, body: DocumentUpdate, ctx: Context = Depends(get_context)
) -> DocumentOut:
    doc = svc.get(ctx.db, ctx.tenant.id, doc_id, lock=True)
    actor = _guard(ctx, doc.doc_type)
    svc.update_draft(ctx.db, actor, doc, body)
    ctx.db.commit()
    ctx.db.expire_all()
    return _full(ctx, doc)


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(doc_id: uuid.UUID, ctx: Context = Depends(get_context)) -> None:
    doc = svc.get(ctx.db, ctx.tenant.id, doc_id, lock=True)
    _guard(ctx, doc.doc_type)
    svc.delete_draft(ctx.db, doc)
    ctx.db.commit()


@router.post("/{doc_id}/convert", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def convert_document(
    doc_id: uuid.UUID, body: ConvertIn, ctx: Context = Depends(get_context)
) -> DocumentOut:
    actor = _guard(ctx, body.to)
    source = svc.get(ctx.db, ctx.tenant.id, doc_id)
    child = svc.convert(ctx.db, actor, source, body.to)
    ctx.db.commit()
    ctx.db.expire_all()
    return _full(ctx, child)


def _transition(ctx: Context, doc_id: uuid.UUID, override: bool) -> DocumentOut:
    doc = svc.get(ctx.db, ctx.tenant.id, doc_id)
    actor = _guard(ctx, doc.doc_type)
    if override and ctx.role not in (Role.owner, Role.accountant):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only an owner or accountant can override credit limits"
        )
    doc = svc.issue_or_post(ctx.db, actor, doc_id, override_credit=override)
    ctx.db.commit()
    ctx.db.expire_all()
    return _full(ctx, doc)


@router.post("/{doc_id}/issue", response_model=DocumentOut)
def issue_document(doc_id: uuid.UUID, ctx: Context = Depends(get_context)) -> DocumentOut:
    """Quotations and orders: draft → open, with a number."""
    doc = svc.get(ctx.db, ctx.tenant.id, doc_id)
    if doc.doc_type not in svc.ISSUED_TYPES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"A {doc.doc_type.value} is posted, not issued"
        )
    return _transition(ctx, doc_id, False)


@router.post("/{doc_id}/post", response_model=DocumentOut)
def post_document(
    doc_id: uuid.UUID, body: PostIn | None = None, ctx: Context = Depends(get_context)
) -> DocumentOut:
    """Invoices, credit notes, goods receipts and bills: draft → posted. Moves stock,
    writes the party ledger and marks the source document as fulfilled."""
    doc = svc.get(ctx.db, ctx.tenant.id, doc_id)
    if doc.doc_type not in svc.POSTED_TYPES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"A {doc.doc_type.value} is issued, not posted"
        )
    return _transition(ctx, doc_id, bool(body and body.override_credit_limit))


@router.post("/{doc_id}/cancel", response_model=DocumentOut)
def cancel_document(doc_id: uuid.UUID, ctx: Context = Depends(get_context)) -> DocumentOut:
    doc = svc.get(ctx.db, ctx.tenant.id, doc_id)
    actor = _guard(ctx, doc.doc_type)
    doc = svc.cancel(ctx.db, actor, doc_id)
    ctx.db.commit()
    ctx.db.expire_all()
    return _full(ctx, doc)
