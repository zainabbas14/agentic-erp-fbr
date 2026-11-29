import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from app.core.deps import Context, get_context, require_role
from app.models import Document, Party, Payment, PaymentAllocation, PaymentDirection, Role
from app.schemas import AllocateIn, AllocationOut, Listing, PaymentIn, PaymentOut
from app.services import payments as svc
from app.services.documents import Actor

router = APIRouter(prefix="/payments", tags=["payments"])
writer = require_role(Role.owner, Role.accountant)


def _out(ctx: Context, p: Payment) -> PaymentOut:
    out = PaymentOut.model_validate(p)
    party = ctx.db.get(Party, p.party_id)
    out.party_name = party.name if party else ""
    out.allocations = [
        AllocationOut(document_id=doc_id, number=number, amount=amount)
        for doc_id, number, amount in ctx.db.execute(
            select(PaymentAllocation.document_id, Document.number, PaymentAllocation.amount)
            .join(Document, Document.id == PaymentAllocation.document_id)
            .where(PaymentAllocation.payment_id == p.id)
            .order_by(PaymentAllocation.id)
        ).all()
    ]
    return out


def _get(ctx: Context, payment_id: uuid.UUID, lock: bool = False) -> Payment:
    q = select(Payment).where(Payment.id == payment_id, Payment.tenant_id == ctx.tenant.id)
    p = ctx.db.scalar(q.with_for_update() if lock else q)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment not found")
    return p


@router.get("", response_model=Listing[PaymentOut])
def list_payments(
    ctx: Context = Depends(get_context),
    direction: PaymentDirection | None = None,
    party_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Listing[PaymentOut]:
    base = select(Payment).where(Payment.tenant_id == ctx.tenant.id)
    if direction:
        base = base.where(Payment.direction == direction)
    if party_id:
        base = base.where(Payment.party_id == party_id)
    total = ctx.db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = ctx.db.scalars(
        base.order_by(Payment.pay_date.desc(), Payment.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return Listing[PaymentOut](items=[_out(ctx, p) for p in rows], total=total)


@router.post("", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
def record_payment(body: PaymentIn, ctx: Context = Depends(writer)) -> PaymentOut:
    """Record a customer receipt (`in`) or supplier payment (`out`), optionally allocating
    it to open invoices/bills straight away. Unallocated money stays on account."""
    pay = svc.record(ctx.db, Actor(tenant=ctx.tenant, user_id=ctx.user.id), body)
    ctx.db.commit()
    ctx.db.expire_all()
    return _out(ctx, pay)


@router.get("/{payment_id}", response_model=PaymentOut)
def get_payment(payment_id: uuid.UUID, ctx: Context = Depends(get_context)) -> PaymentOut:
    return _out(ctx, _get(ctx, payment_id))


@router.post("/{payment_id}/allocations", response_model=PaymentOut)
def allocate_payment(
    payment_id: uuid.UUID, body: AllocateIn, ctx: Context = Depends(writer)
) -> PaymentOut:
    """Apply money received on account to invoices later."""
    pay = _get(ctx, payment_id, lock=True)
    svc.allocate(ctx.db, Actor(tenant=ctx.tenant, user_id=ctx.user.id), pay, body.allocations)
    ctx.db.commit()
    ctx.db.expire_all()
    return _out(ctx, pay)
