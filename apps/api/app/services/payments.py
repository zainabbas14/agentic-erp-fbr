import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DocStatus,
    DocType,
    Document,
    LedgerEntry,
    Party,
    Payment,
    PaymentAllocation,
    PaymentDirection,
)
from app.schemas import AllocationIn, PaymentIn
from app.services.documents import Actor, DocError
from app.services.numbering import next_number

TARGET = {
    PaymentDirection.incoming: DocType.sales_invoice,
    PaymentDirection.outgoing: DocType.purchase_bill,
}


def _party(db: Session, actor: Actor, party_id: uuid.UUID, direction: PaymentDirection) -> Party:
    p = db.scalar(select(Party).where(Party.id == party_id, Party.tenant_id == actor.tenant.id))
    if p is None or p.deleted_at is not None:
        raise DocError("Customer/supplier not found", 404)
    if direction == PaymentDirection.incoming and not p.is_customer:
        raise DocError(f"{p.name} isn't a customer")
    if direction == PaymentDirection.outgoing and not p.is_supplier:
        raise DocError(f"{p.name} isn't a supplier")
    return p


def allocate(db: Session, actor: Actor, payment: Payment, allocations: list[AllocationIn]) -> None:
    """Apply (part of) a payment to open invoices or bills of the same party."""
    target = TARGET[payment.direction]
    # Lock in a stable order to avoid deadlocks between two allocations.
    ids = sorted({a.document_id for a in allocations}, key=str)
    docs = {
        d.id: d
        for d in db.scalars(
            select(Document)
            .where(Document.tenant_id == actor.tenant.id, Document.id.in_(ids))
            .order_by(Document.id)
            .with_for_update()
        )
    }
    for a in allocations:
        d = docs.get(a.document_id)
        if d is None:
            raise DocError("Document to allocate against not found", 404)
        if d.doc_type != target or d.status != DocStatus.posted:
            raise DocError(f"{d.number or 'That document'} can't take this payment")
        if d.party_id != payment.party_id:
            raise DocError(f"{d.number} belongs to a different customer/supplier")
        left = d.total - d.amount_settled
        if a.amount > left:
            raise DocError(f"{d.number} only has PKR {left:,.2f} outstanding", 409)
        d.amount_settled += a.amount
        payment.allocated += a.amount
        db.add(
            PaymentAllocation(
                tenant_id=actor.tenant.id, payment_id=payment.id, document_id=d.id, amount=a.amount
            )
        )
    if payment.allocated > payment.amount:
        raise DocError("Allocations add up to more than the payment", 409)


def record(db: Session, actor: Actor, body: PaymentIn) -> Payment:
    _party(db, actor, body.party_id, body.direction)
    on = body.pay_date or date.today()
    kind = "receipt" if body.direction == PaymentDirection.incoming else "payment"
    pay = Payment(
        id=uuid.uuid4(),
        tenant_id=actor.tenant.id,
        number=next_number(db, actor.tenant.id, kind, on),
        direction=body.direction,
        party_id=body.party_id,
        pay_date=on,
        amount=body.amount,
        allocated=Decimal(0),
        method=body.method,
        reference=body.reference,
        notes=body.notes,
        created_by=actor.user_id,
    )
    db.add(pay)
    db.flush()
    # Receipts reduce what a customer owes; payments reduce what we owe a supplier.
    sign = -1 if body.direction == PaymentDirection.incoming else 1
    db.add(
        LedgerEntry(
            tenant_id=actor.tenant.id,
            party_id=body.party_id,
            entry_date=on,
            kind=kind,
            source_id=pay.id,
            number=pay.number,
            amount=body.amount * sign,
        )
    )
    if body.allocations:
        allocate(db, actor, pay, body.allocations)
    db.flush()
    return pay
