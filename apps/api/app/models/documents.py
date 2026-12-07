"""M2: one document engine for the whole sales and purchase chain.

Seven document types share a header table and a line table:

    quotation ─► sales_order ─► sales_invoice ─► credit_note
    purchase_order ─► goods_receipt ─► purchase_bill

A child document points at its source (`source_id`, and per line `source_line_id`).
When a child is issued/posted, the source line's `fulfilled_qty` goes up (invoiced,
received, billed or credited, depending on the pair). A CHECK constraint keeps
`fulfilled_qty <= qty`, so a sales order can never be invoiced twice, even under
concurrent requests.
"""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk
from app.models.inventory import COST, MONEY, QTY, RATE, SaleType


def _enum(e: type[enum.Enum], name: str) -> Enum:
    return Enum(e, name=name, values_callable=lambda x: [m.value for m in x])


class DocType(enum.StrEnum):
    quotation = "quotation"
    sales_order = "sales_order"
    sales_invoice = "sales_invoice"
    credit_note = "credit_note"
    purchase_order = "purchase_order"
    goods_receipt = "goods_receipt"
    purchase_bill = "purchase_bill"


class DocStatus(enum.StrEnum):
    draft = "draft"
    open = "open"  # issued quotation / order, nothing fulfilled yet
    partial = "partial"  # order partly invoiced or received
    closed = "closed"  # fully fulfilled / converted / fully billed
    posted = "posted"  # financial document in the books
    cancelled = "cancelled"


class FbrStatus(enum.StrEnum):
    pending = "pending"  # queued or waiting to retry
    accepted = "accepted"  # FBR returned an invoice number
    rejected = "rejected"  # FBR said the data is invalid: fix with a credit note + new invoice
    failed = "failed"  # gave up after retries, or the token was refused: retry by hand


class PaymentDirection(enum.StrEnum):
    incoming = "in"  # customer receipt
    outgoing = "out"  # supplier payment


class PaymentMethod(enum.StrEnum):
    cash = "cash"
    bank_transfer = "bank_transfer"
    cheque = "cheque"
    online = "online"  # JazzCash, Easypaisa, Raast, card
    other = "other"


SALES_TYPES = frozenset(
    {DocType.quotation, DocType.sales_order, DocType.sales_invoice, DocType.credit_note}
)
PURCHASE_TYPES = frozenset({DocType.purchase_order, DocType.goods_receipt, DocType.purchase_bill})


class Document(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "documents"
    __audited__ = True
    __table_args__ = (
        UniqueConstraint("tenant_id", "doc_type", "number", name="uq_documents_number"),
        UniqueConstraint("tenant_id", "id", name="uq_documents_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "party_id"],
            ["parties.tenant_id", "parties.id"],
            name="fk_documents_party",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name="fk_documents_warehouse",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_documents_source",
        ),
        CheckConstraint("amount_settled >= 0 AND amount_settled <= total", name="settled_range"),
    )

    doc_type: Mapped[DocType] = mapped_column(_enum(DocType, "doc_type"), nullable=False)
    number: Mapped[str | None] = mapped_column(String(32))  # assigned on issue/post
    status: Mapped[DocStatus] = mapped_column(_enum(DocStatus, "doc_status"), nullable=False)
    party_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    warehouse_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    doc_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date)  # payment due, or quotation validity
    reference: Mapped[str | None] = mapped_column(String(64))  # customer PO / supplier invoice no
    notes: Mapped[str | None] = mapped_column(Text)

    # Party snapshot taken at posting: an invoice must keep showing the NTN it was issued to.
    party_name: Mapped[str | None] = mapped_column(String(200))
    party_registration_type: Mapped[str | None] = mapped_column(String(20))
    party_ntn: Mapped[str | None] = mapped_column(String(9))
    party_cnic: Mapped[str | None] = mapped_column(String(13))
    party_strn: Mapped[str | None] = mapped_column(String(13))
    party_province: Mapped[str | None] = mapped_column(String(50))
    party_address: Mapped[str | None] = mapped_column(Text)

    subtotal: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    discount_total: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    sales_tax_total: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    further_tax_total: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    total: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    # Paid (invoices/bills) or applied (credit notes).
    amount_settled: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))

    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    posted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # FBR submission state (sales invoices of businesses with FBR enabled). Doubles as a
    # transactional outbox: posting sets `pending` in the same commit as the invoice.
    fbr_status: Mapped[FbrStatus | None] = mapped_column(_enum(FbrStatus, "fbr_status"))
    fbr_invoice_number: Mapped[str | None] = mapped_column(String(64))
    fbr_dated: Mapped[str | None] = mapped_column(String(32))
    fbr_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fbr_next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fbr_errors: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB)

    lines: Mapped[list["DocumentLine"]] = relationship(
        order_by="DocumentLine.line_no", cascade="all, delete-orphan", lazy="selectin"
    )


class DocumentLine(UUIDPk, TenantScoped, Base):
    __tablename__ = "document_lines"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_document_lines_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_document_lines_document",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["products.tenant_id", "products.id"],
            name="fk_document_lines_product",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_line_id"],
            ["document_lines.tenant_id", "document_lines.id"],
            name="fk_document_lines_source",
        ),
        CheckConstraint("qty > 0", name="positive_qty"),
        CheckConstraint("fulfilled_qty >= 0 AND fulfilled_qty <= qty", name="fulfilment"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    source_line_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)

    # Product snapshot, so later edits to the product never rewrite an issued invoice.
    description: Mapped[str] = mapped_column(String(200), nullable=False)
    hs_code: Mapped[str | None] = mapped_column(String(9))
    uom: Mapped[str] = mapped_column(String(50), nullable=False)
    sale_type: Mapped[SaleType] = mapped_column(
        Enum(
            SaleType,
            name="sale_type",
            create_type=False,
            values_callable=lambda x: [m.value for m in x],
        ),
        nullable=False,
    )
    retail_price: Mapped[Decimal | None] = mapped_column(MONEY)

    qty: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(COST, nullable=False)  # excluding sales tax
    discount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    tax_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False)

    value_excl_tax: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    sales_tax: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    further_tax: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    extra_tax: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    fed_payable: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    tax_withheld: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    sro_schedule_no: Mapped[str | None] = mapped_column(String(64))
    sro_item_serial_no: Mapped[str | None] = mapped_column(String(32))
    line_total: Mapped[Decimal] = mapped_column(MONEY, nullable=False)

    fulfilled_qty: Mapped[Decimal] = mapped_column(QTY, nullable=False, default=Decimal(0))


class DocumentSequence(TenantScoped, Base):
    """Gap-free numbering: the counter row is locked by UPDATE and rolls back with the
    transaction, so a failed posting never burns a number."""

    __tablename__ = "document_sequences"

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    series: Mapped[str] = mapped_column(String(32), primary_key=True)
    next_number: Mapped[int] = mapped_column(Integer, nullable=False)


class Payment(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "payments"
    __audited__ = True
    __table_args__ = (
        UniqueConstraint("tenant_id", "number", name="uq_payments_number"),
        UniqueConstraint("tenant_id", "id", name="uq_payments_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "party_id"], ["parties.tenant_id", "parties.id"], name="fk_payments_party"
        ),
        CheckConstraint("amount > 0", name="positive_amount"),
        CheckConstraint("allocated >= 0 AND allocated <= amount", name="allocated_range"),
    )

    number: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[PaymentDirection] = mapped_column(
        _enum(PaymentDirection, "payment_direction"), nullable=False
    )
    party_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    pay_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    allocated: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal(0))
    method: Mapped[PaymentMethod] = mapped_column(
        _enum(PaymentMethod, "payment_method"), nullable=False
    )
    reference: Mapped[str | None] = mapped_column(String(64))  # cheque no, bank ref
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class PaymentAllocation(TenantScoped, Base):
    __tablename__ = "payment_allocations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            name="fk_alloc_payment",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_alloc_document",
        ),
        CheckConstraint("amount > 0", name="positive_amount"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LedgerEntry(TenantScoped, Base):
    """Append-only party ledger (accounts receivable and payable).

    `amount` is signed from the business's point of view: positive means the party owes
    the business (invoice, supplier payment), negative means the business owes the party
    or has been paid (customer receipt, credit note, purchase bill).
    """

    __tablename__ = "ledger_entries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "party_id"], ["parties.tenant_id", "parties.id"], name="fk_ledger_party"
        ),
        CheckConstraint("amount <> 0", name="nonzero"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    party_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # doc type or "receipt"/"payment"
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    number: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FbrAttempt(TenantScoped, Base):
    """Append-only log of every call made to PRAL: what was sent and what came back."""

    __tablename__ = "fbr_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_fbr_attempts_document",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    endpoint: Mapped[str] = mapped_column(String(40), nullable=False)  # postinvoicedata_sb …
    http_status: Mapped[int | None] = mapped_column(Integer)  # None = no response (timeout)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)  # accepted|rejected|retry|…
    request: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    response: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
