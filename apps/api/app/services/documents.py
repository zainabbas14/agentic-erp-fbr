"""The document engine: drafts, conversions, issuing, posting and their side effects.

Every state change runs inside the caller's transaction and locks what it touches
(`SELECT ... FOR UPDATE`), so concurrent requests serialise instead of double-counting.
The routes commit; anything raised here rolls the whole change back.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    PURCHASE_TYPES,
    SALES_TYPES,
    DocStatus,
    DocType,
    Document,
    DocumentLine,
    LedgerEntry,
    MovementKind,
    Party,
    Product,
    RegistrationType,
    StockMovement,
    Tenant,
)
from app.schemas import DocumentUpdate, LineIn
from app.services import stock
from app.services.fbr import preflight as fbr_preflight
from app.services.fbr import submit as fbr_submit
from app.services.numbering import next_number
from app.services.tax import compute_line


class DocError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True)
class Actor:
    tenant: Tenant
    user_id: uuid.UUID | None  # None = the system (e.g. the WhatsApp agent drafting an order)


# Which document each type converts into, and the source states that allow it.
CHILD_OF: dict[DocType, DocType] = {
    DocType.quotation: DocType.sales_order,
    DocType.sales_order: DocType.sales_invoice,
    DocType.sales_invoice: DocType.credit_note,
    DocType.purchase_order: DocType.goods_receipt,
    DocType.goods_receipt: DocType.purchase_bill,
}
CONVERTIBLE_FROM: dict[DocType, frozenset[DocStatus]] = {
    DocType.quotation: frozenset({DocStatus.open}),
    DocType.sales_order: frozenset({DocStatus.open, DocStatus.partial}),
    DocType.sales_invoice: frozenset({DocStatus.posted}),
    DocType.purchase_order: frozenset({DocStatus.open, DocStatus.partial}),
    DocType.goods_receipt: frozenset({DocStatus.posted}),
}
ISSUED_TYPES = frozenset({DocType.quotation, DocType.sales_order, DocType.purchase_order})
POSTED_TYPES = frozenset(
    {DocType.sales_invoice, DocType.credit_note, DocType.goods_receipt, DocType.purchase_bill}
)
# Child lines must point at a source line for these (the pair tracks fulfilment).
TRACKED_SOURCES = frozenset(
    {DocType.sales_order, DocType.sales_invoice, DocType.purchase_order, DocType.goods_receipt}
)
# Prices on these children are copied from the source and can't be changed.
LOCKED_PRICES = frozenset({DocType.credit_note, DocType.goods_receipt})
STOCK_DOCS = frozenset(
    {DocType.sales_invoice, DocType.credit_note, DocType.goods_receipt, DocType.purchase_bill}
)
LEDGER_SIGN = {DocType.sales_invoice: 1, DocType.credit_note: -1, DocType.purchase_bill: -1}
SETTLEABLE = frozenset({DocType.sales_invoice, DocType.purchase_bill, DocType.credit_note})


def is_sale(t: DocType) -> bool:
    return t in SALES_TYPES


# ---------------------------------------------------------------- loading


def get(db: Session, tenant_id: uuid.UUID, doc_id: uuid.UUID, *, lock: bool = False) -> Document:
    q = select(Document).where(Document.id == doc_id, Document.tenant_id == tenant_id)
    if lock:
        q = q.with_for_update()
    doc = db.scalar(q)
    if doc is None:
        raise DocError("Document not found", 404)
    return doc


def _party(db: Session, tenant_id: uuid.UUID, party_id: uuid.UUID, doc_type: DocType) -> Party:
    p = db.scalar(select(Party).where(Party.id == party_id, Party.tenant_id == tenant_id))
    if p is None or p.deleted_at is not None:
        raise DocError("Customer/supplier not found", 404)
    if not p.is_active:
        raise DocError(f"{p.name} is inactive")
    if is_sale(doc_type) and not p.is_customer:
        raise DocError(f"{p.name} isn't set up as a customer")
    if doc_type in PURCHASE_TYPES and not p.is_supplier:
        raise DocError(f"{p.name} isn't set up as a supplier")
    return p


def outstanding(doc: Document) -> Decimal:
    if doc.status != DocStatus.posted or doc.doc_type not in SETTLEABLE:
        return Decimal(0)
    return doc.total - doc.amount_settled


def party_balance(db: Session, tenant_id: uuid.UUID, party_id: uuid.UUID) -> Decimal:
    total = db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
            LedgerEntry.tenant_id == tenant_id, LedgerEntry.party_id == party_id
        )
    )
    return Decimal(total or 0)


# ---------------------------------------------------------------- lines & totals


def _build_lines(
    db: Session,
    actor: Actor,
    doc: Document,
    party: Party,
    lines_in: Iterable[LineIn],
    source: Document | None,
) -> list[DocumentLine]:
    lines_in = list(lines_in)
    pids = {ln.product_id for ln in lines_in}
    products = {
        p.id: p
        for p in db.scalars(
            select(Product).where(Product.tenant_id == actor.tenant.id, Product.id.in_(pids))
        )
    }
    src_lines = {ln.id: ln for ln in (source.lines if source else [])}
    sale = is_sale(doc.doc_type)
    reg = (
        source.party_registration_type if source and doc.doc_type == DocType.credit_note else None
    ) or (party.registration_type.value)
    unregistered = reg == RegistrationType.unregistered.value

    out: list[DocumentLine] = []
    for i, ln in enumerate(lines_in, start=1):
        p = products.get(ln.product_id)
        if p is None or p.deleted_at is not None:
            raise DocError(f"Line {i}: product not found", 404)
        src: DocumentLine | None = None
        if ln.source_line_id is not None:
            src = src_lines.get(ln.source_line_id)
            if src is None:
                raise DocError(f"Line {i}: it doesn't belong to the source document")
            if src.product_id != p.id:
                raise DocError(f"Line {i}: product differs from the source line")
        elif source is not None and source.doc_type in TRACKED_SOURCES:
            raise DocError(f"Line {i}: every line must come from {source.number}")
        if src is None and not p.is_active:
            raise DocError(f"Line {i}: {p.sku} is inactive")

        locked = src is not None and doc.doc_type in LOCKED_PRICES
        if locked and src is not None:
            unit_price, discount_per_unit, rate = (
                src.unit_price,
                src.discount / src.qty,
                src.tax_rate,
            )
            discount = (discount_per_unit * ln.qty).quantize(Decimal("0.01"))
        else:
            default_price = (src.unit_price if src else None) or (
                p.sale_price if sale else (p.purchase_price or Decimal(0))
            )
            unit_price = ln.unit_price if ln.unit_price is not None else default_price
            discount = ln.discount
            rate = ln.tax_rate if ln.tax_rate is not None else (src.tax_rate if src else p.tax_rate)

        sale_type = src.sale_type if src else p.sale_type
        retail = src.retail_price if src else p.retail_price
        try:
            amounts = compute_line(
                qty=ln.qty,
                unit_price=unit_price,
                discount=discount,
                tax_rate=rate,
                sale_type=sale_type,
                retail_price=retail,
                unregistered_buyer=unregistered,
                further_tax_rate=actor.tenant.further_tax_rate,
                is_sale=sale,
            )
        except ValueError as e:
            raise DocError(f"Line {i}: {e}") from None
        out.append(
            DocumentLine(
                tenant_id=actor.tenant.id,
                line_no=i,
                product_id=p.id,
                source_line_id=src.id if src else None,
                description=ln.description or (src.description if src else p.name),
                hs_code=src.hs_code if src else p.hs_code,
                uom=src.uom if src else p.uom,
                sale_type=sale_type,
                retail_price=retail,
                qty=ln.qty,
                unit_price=unit_price,
                discount=discount,
                tax_rate=rate,
                value_excl_tax=amounts.value_excl_tax,
                sales_tax=amounts.sales_tax,
                further_tax=amounts.further_tax,
                line_total=amounts.line_total,
                sro_schedule_no=ln.sro_schedule_no or (src.sro_schedule_no if src else None),
                sro_item_serial_no=ln.sro_item_serial_no
                or (src.sro_item_serial_no if src else None),
            )
        )
    return out


def _totals(doc: Document) -> None:
    doc.subtotal = sum((ln.value_excl_tax for ln in doc.lines), Decimal(0))
    doc.discount_total = sum((ln.discount for ln in doc.lines), Decimal(0))
    doc.sales_tax_total = sum((ln.sales_tax for ln in doc.lines), Decimal(0))
    doc.further_tax_total = sum((ln.further_tax for ln in doc.lines), Decimal(0))
    doc.total = sum((ln.line_total for ln in doc.lines), Decimal(0))


def _snapshot(doc: Document, party: Party) -> None:
    doc.party_name = party.name
    doc.party_registration_type = party.registration_type.value
    doc.party_ntn = party.ntn
    doc.party_cnic = party.cnic
    doc.party_strn = party.strn
    doc.party_province = party.province
    doc.party_address = party.address


def _apply(
    db: Session, actor: Actor, doc: Document, body: DocumentUpdate, source: Document | None
) -> None:
    party = _party(db, actor.tenant.id, body.party_id, doc.doc_type)
    if source is not None and party.id != source.party_id:
        raise DocError("The customer/supplier must match the source document")
    doc.party_id = party.id
    doc.doc_date = body.doc_date or doc.doc_date or date.today()
    doc.due_date = body.due_date
    if (
        doc.due_date is None
        and party.payment_terms_days
        and doc.doc_type
        in (
            DocType.sales_invoice,
            DocType.purchase_bill,
        )
    ):
        doc.due_date = date.fromordinal(doc.doc_date.toordinal() + party.payment_terms_days)
    doc.reference, doc.notes = body.reference, body.notes
    if doc.doc_type in STOCK_DOCS or doc.doc_type in (DocType.sales_order, DocType.purchase_order):
        doc.warehouse_id = (
            body.warehouse_id
            or (source.warehouse_id if source else None)
            or stock.default_warehouse(db, actor.tenant.id).id
        )
    _snapshot(doc, party)
    doc.lines.clear()
    db.flush()  # delete old lines before re-numbering
    doc.lines.extend(_build_lines(db, actor, doc, party, body.lines, source))
    _totals(doc)


# ---------------------------------------------------------------- drafts


def create_draft(
    db: Session,
    actor: Actor,
    doc_type: DocType,
    body: DocumentUpdate,
    source: Document | None = None,
) -> Document:
    doc = Document(
        tenant_id=actor.tenant.id,
        doc_type=doc_type,
        status=DocStatus.draft,
        source_id=source.id if source else None,
        doc_date=body.doc_date or date.today(),
    )
    db.add(doc)
    _apply(db, actor, doc, body, source)
    db.flush()
    return doc


def update_draft(db: Session, actor: Actor, doc: Document, body: DocumentUpdate) -> Document:
    if doc.status != DocStatus.draft:
        raise DocError("Only drafts can be edited", 409)
    source = get(db, actor.tenant.id, doc.source_id) if doc.source_id else None
    _apply(db, actor, doc, body, source)
    db.flush()
    return doc


def delete_draft(db: Session, doc: Document) -> None:
    if doc.status != DocStatus.draft:
        raise DocError("Only drafts can be deleted; cancel or credit issued documents instead", 409)
    db.delete(doc)


def convert(db: Session, actor: Actor, source: Document, to: DocType) -> Document:
    if CHILD_OF.get(source.doc_type) != to:
        raise DocError(f"A {source.doc_type.value} can't become a {to.value}")
    if source.status not in CONVERTIBLE_FROM[source.doc_type]:
        raise DocError(
            f"{source.number or 'This draft'} is {source.status.value}; it can't be converted", 409
        )
    tracked = source.doc_type in TRACKED_SOURCES
    lines = [
        LineIn(
            product_id=ln.product_id,
            qty=(ln.qty - ln.fulfilled_qty) if tracked else ln.qty,
            unit_price=ln.unit_price,
            discount=(ln.discount * (ln.qty - ln.fulfilled_qty) / ln.qty).quantize(Decimal("0.01"))
            if tracked
            else ln.discount,
            tax_rate=ln.tax_rate,
            description=ln.description,
            source_line_id=ln.id,
        )
        for ln in source.lines
        if not tracked or ln.qty > ln.fulfilled_qty
    ]
    if not lines:
        raise DocError("Nothing left to convert: every line is already fulfilled", 409)
    body = DocumentUpdate(
        party_id=source.party_id,
        warehouse_id=source.warehouse_id,
        reference=source.reference if to != DocType.credit_note else source.number,
        lines=lines,
    )
    return create_draft(db, actor, to, body, source)


# ---------------------------------------------------------------- issue / post


def _fulfil_source(db: Session, actor: Actor, doc: Document) -> None:
    if doc.source_id is None:
        return
    source = get(db, actor.tenant.id, doc.source_id, lock=True)
    if source.status not in CONVERTIBLE_FROM[source.doc_type]:
        raise DocError(f"{source.number} is now {source.status.value}", 409)
    if source.doc_type == DocType.quotation:
        source.status = DocStatus.closed  # accepted and converted
        return
    src_lines = {
        ln.id: ln
        for ln in db.scalars(
            select(DocumentLine)
            .where(DocumentLine.document_id == source.id)
            .order_by(DocumentLine.id)
            .with_for_update()
        )
    }
    for ln in doc.lines:
        if ln.source_line_id is None:
            continue
        s = src_lines[ln.source_line_id]
        remaining = s.qty - s.fulfilled_qty
        if ln.qty > remaining:
            raise DocError(
                f"Line {ln.line_no}: only {remaining.normalize()} of {s.description} is left on "
                f"{source.number}",
                409,
            )
        s.fulfilled_qty += ln.qty
    if source.doc_type in (DocType.sales_order, DocType.purchase_order):
        lines = list(src_lines.values())
        if all(s.fulfilled_qty >= s.qty for s in lines):
            source.status = DocStatus.closed
        elif any(s.fulfilled_qty > 0 for s in lines):
            source.status = DocStatus.partial
    elif source.doc_type == DocType.goods_receipt and all(
        s.fulfilled_qty >= s.qty for s in src_lines.values()
    ):
        source.status = DocStatus.closed  # fully billed


def _invoice_issue_costs(db: Session, actor: Actor, invoice: Document) -> dict[uuid.UUID, Decimal]:
    rows = db.execute(
        select(StockMovement.product_id, StockMovement.unit_cost).where(
            StockMovement.tenant_id == actor.tenant.id,
            StockMovement.reference_type == DocType.sales_invoice.value,
            StockMovement.reference_id == invoice.number,
        )
    ).all()
    return {pid: cost for pid, cost in rows if cost is not None}


def _stock_effects(db: Session, actor: Actor, doc: Document) -> None:
    if doc.doc_type not in STOCK_DOCS:
        return
    if doc.doc_type == DocType.purchase_bill and doc.source_id is not None:
        return  # goods already came in on the goods receipt
    tracked = {
        p.id
        for p in db.scalars(
            select(Product).where(
                Product.tenant_id == actor.tenant.id,
                Product.id.in_({ln.product_id for ln in doc.lines}),
                Product.track_inventory.is_(True),
            )
        )
    }
    if doc.doc_type == DocType.sales_invoice:
        kind, sign, costs = MovementKind.issue, -1, {}
    elif doc.doc_type == DocType.credit_note:
        # Returned goods go back at what they cost when they left, not today's average.
        source = get(db, actor.tenant.id, doc.source_id) if doc.source_id else None
        kind, sign = MovementKind.receipt, 1
        costs = _invoice_issue_costs(db, actor, source) if source else {}
    else:
        kind, sign, costs = MovementKind.receipt, 1, {}

    lines = [
        stock.Line(
            ln.product_id,
            ln.qty * sign,
            costs.get(ln.product_id, ln.unit_price - ln.discount / ln.qty) if sign > 0 else None,
        )
        for ln in doc.lines
        if ln.product_id in tracked
    ]
    if not lines or doc.warehouse_id is None:
        return
    try:
        stock.post(
            db,
            tenant_id=actor.tenant.id,
            user_id=actor.user_id,
            kind=kind,
            warehouse_id=doc.warehouse_id,
            lines=lines,
            reference_type=doc.doc_type.value,
            reference_id=doc.number,
        )
    except stock.StockError as e:
        raise DocError(e.message, e.status) from None


def _ledger(db: Session, actor: Actor, doc: Document) -> None:
    sign = LEDGER_SIGN.get(doc.doc_type)
    if sign is None or doc.total == 0 or doc.number is None:
        return
    db.add(
        LedgerEntry(
            tenant_id=actor.tenant.id,
            party_id=doc.party_id,
            entry_date=doc.doc_date,
            kind=doc.doc_type.value,
            source_id=doc.id,
            number=doc.number,
            amount=doc.total * sign,
        )
    )


def _apply_credit_note(db: Session, actor: Actor, cn: Document) -> None:
    """A credit note first settles what's still owed on its invoice; any excess stays as
    customer credit on the ledger."""
    if cn.source_id is None:
        return
    inv = get(db, actor.tenant.id, cn.source_id, lock=True)
    applied = min(cn.total, inv.total - inv.amount_settled)
    if applied > 0:
        inv.amount_settled += applied
        cn.amount_settled = applied


def _check_credit_limit(db: Session, actor: Actor, doc: Document, override: bool) -> None:
    if doc.doc_type != DocType.sales_invoice or override:
        return
    party = db.get(Party, doc.party_id)
    if party is None or party.credit_limit is None:
        return
    balance = party_balance(db, actor.tenant.id, party.id)
    if balance + doc.total > party.credit_limit:
        raise DocError(
            f"{party.name} would owe PKR {balance + doc.total:,.2f}, over their credit limit of "
            f"PKR {party.credit_limit:,.2f}. An owner or accountant can override.",
            409,
        )


def issue_or_post(
    db: Session, actor: Actor, doc_id: uuid.UUID, *, override_credit: bool = False
) -> Document:
    doc = get(db, actor.tenant.id, doc_id, lock=True)
    if doc.status != DocStatus.draft:
        raise DocError(f"{doc.number} is already {doc.status.value}", 409)

    # Re-validate against current master data: the party may have changed since drafting.
    party = _party(db, actor.tenant.id, doc.party_id, doc.doc_type)
    _snapshot(doc, party)
    if (
        doc.doc_type == DocType.sales_invoice
        and party.registration_type == RegistrationType.registered
        and not (party.ntn or party.cnic)
    ):
        raise DocError("Registered buyers need an NTN or CNIC before invoicing")
    if fbr_submit.applies(doc, actor.tenant):
        # A posted invoice is immutable, so refuse now what FBR would certainly reject.
        issues = fbr_preflight.problems(doc, actor.tenant)
        if issues:
            raise DocError(
                "Fix these before posting (FBR would reject it): " + "; ".join(issues), 422
            )

    doc.number = next_number(db, actor.tenant.id, doc.doc_type.value, doc.doc_date)
    doc.status = DocStatus.open if doc.doc_type in ISSUED_TYPES else DocStatus.posted
    if doc.doc_type in POSTED_TYPES:
        doc.posted_at, doc.posted_by = datetime.now(UTC), actor.user_id
        _check_credit_limit(db, actor, doc, override_credit)
    try:
        with db.begin_nested():
            _fulfil_source(db, actor, doc)
            db.flush()
    except IntegrityError as e:
        if "fulfilment" in str(e.orig):
            raise DocError("Some lines exceed what's left on the source document", 409) from None
        raise
    _stock_effects(db, actor, doc)
    _ledger(db, actor, doc)
    if doc.doc_type == DocType.credit_note:
        _apply_credit_note(db, actor, doc)
    if fbr_submit.applies(doc, actor.tenant):
        fbr_submit.enqueue(doc)  # same transaction as the posting: the outbox pattern
    db.flush()
    return doc


def cancel(db: Session, actor: Actor, doc_id: uuid.UUID) -> Document:
    doc = get(db, actor.tenant.id, doc_id, lock=True)
    if doc.doc_type not in ISSUED_TYPES or doc.status != DocStatus.open:
        raise DocError(
            "Only open quotations and orders with nothing fulfilled can be cancelled. "
            "Posted documents are corrected with a credit note.",
            409,
        )
    doc.status = DocStatus.cancelled
    doc.cancelled_at = datetime.now(UTC)
    db.flush()
    return doc


def allowed_actions(doc: Document) -> list[str]:
    acts: list[str] = []
    if doc.status == DocStatus.draft:
        acts += ["edit", "delete", "issue" if doc.doc_type in ISSUED_TYPES else "post"]
    if doc.doc_type in ISSUED_TYPES and doc.status == DocStatus.open:
        acts.append("cancel")
    child = CHILD_OF.get(doc.doc_type)
    if child and doc.status in CONVERTIBLE_FROM[doc.doc_type]:
        acts.append(f"convert:{child.value}")
    if outstanding(doc) > 0 and doc.doc_type in (DocType.sales_invoice, DocType.purchase_bill):
        acts.append("pay")
    return acts
