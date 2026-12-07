import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import DocStatus, DocType, PaymentDirection, PaymentMethod, SaleType

__all__ = [
    "AgingRow",
    "AllocateIn",
    "AllocationIn",
    "AllocationOut",
    "ConvertIn",
    "DocLink",
    "DocumentCreate",
    "DocumentOut",
    "DocumentSummary",
    "DocumentUpdate",
    "FbrAttemptOut",
    "FbrSettingsIn",
    "FbrSettingsOut",
    "FbrValidationOut",
    "LineIn",
    "LineOut",
    "OutstandingDoc",
    "PaymentIn",
    "PaymentOut",
    "PostIn",
    "StatementEntry",
    "StatementOut",
    "TaxRegisterOut",
    "TaxRegisterRow",
]

PosMoney = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
NonNegMoney = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
ShortText = Annotated[str, Field(max_length=64)]


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LineIn(BaseModel):
    product_id: uuid.UUID
    qty: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=3)]
    unit_price: Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=4)] | None = None
    discount: NonNegMoney = Decimal(0)
    tax_rate: Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)] | None = None
    description: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    source_line_id: uuid.UUID | None = None
    sro_schedule_no: Annotated[str, Field(max_length=64)] | None = None
    sro_item_serial_no: Annotated[str, Field(max_length=32)] | None = None


class DocumentUpdate(BaseModel):
    party_id: uuid.UUID
    doc_date: date | None = None
    due_date: date | None = None
    warehouse_id: uuid.UUID | None = None
    reference: ShortText | None = None
    notes: Annotated[str, Field(max_length=2000)] | None = None
    lines: list[LineIn] = Field(min_length=1, max_length=200)


class DocumentCreate(DocumentUpdate):
    doc_type: DocType


class ConvertIn(BaseModel):
    to: DocType


class PostIn(BaseModel):
    override_credit_limit: bool = False


class LineOut(_Out):
    id: uuid.UUID
    line_no: int
    product_id: uuid.UUID
    source_line_id: uuid.UUID | None
    description: str
    hs_code: str | None
    uom: str
    sale_type: SaleType
    retail_price: Decimal | None
    qty: Decimal
    unit_price: Decimal
    discount: Decimal
    tax_rate: Decimal
    value_excl_tax: Decimal
    sales_tax: Decimal
    further_tax: Decimal
    line_total: Decimal
    fulfilled_qty: Decimal
    sro_schedule_no: str | None
    sro_item_serial_no: str | None


class DocLink(BaseModel):
    id: uuid.UUID
    doc_type: DocType
    number: str | None
    status: DocStatus
    total: Decimal


class DocumentSummary(_Out):
    id: uuid.UUID
    doc_type: DocType
    number: str | None
    status: DocStatus
    party_id: uuid.UUID
    party_name: str | None
    doc_date: date
    due_date: date | None
    reference: str | None
    total: Decimal
    amount_settled: Decimal
    outstanding: Decimal = Decimal(0)
    fbr_status: str | None = None
    fbr_invoice_number: str | None = None
    created_at: datetime


class DocumentOut(DocumentSummary):
    warehouse_id: uuid.UUID | None
    source_id: uuid.UUID | None
    notes: str | None
    party_registration_type: str | None
    party_ntn: str | None
    party_cnic: str | None
    party_strn: str | None
    party_province: str | None
    party_address: str | None
    subtotal: Decimal
    discount_total: Decimal
    sales_tax_total: Decimal
    further_tax_total: Decimal
    posted_at: datetime | None
    fbr_status: str | None = None
    fbr_invoice_number: str | None = None
    fbr_dated: str | None = None
    fbr_attempts: int = 0
    fbr_next_attempt_at: datetime | None = None
    fbr_errors: list[dict[str, str]] | None = None
    lines: list[LineOut]
    source: DocLink | None = None
    children: list[DocLink] = []
    allowed_actions: list[str] = []


class AllocationIn(BaseModel):
    document_id: uuid.UUID
    amount: PosMoney


class AllocateIn(BaseModel):
    allocations: list[AllocationIn] = Field(min_length=1, max_length=100)


class PaymentIn(BaseModel):
    direction: PaymentDirection
    party_id: uuid.UUID
    pay_date: date | None = None
    amount: PosMoney
    method: PaymentMethod = PaymentMethod.bank_transfer
    reference: ShortText | None = None
    notes: Annotated[str, Field(max_length=1000)] | None = None
    allocations: list[AllocationIn] = Field(default_factory=list, max_length=100)


class AllocationOut(BaseModel):
    document_id: uuid.UUID
    number: str | None
    amount: Decimal


class PaymentOut(_Out):
    id: uuid.UUID
    number: str
    direction: PaymentDirection
    party_id: uuid.UUID
    party_name: str = ""
    pay_date: date
    amount: Decimal
    allocated: Decimal
    method: PaymentMethod
    reference: str | None
    notes: str | None
    allocations: list[AllocationOut] = []
    created_at: datetime


class OutstandingDoc(BaseModel):
    id: uuid.UUID
    doc_type: DocType
    number: str
    doc_date: date
    due_date: date | None
    total: Decimal
    outstanding: Decimal


class StatementEntry(BaseModel):
    entry_date: date
    kind: str
    number: str
    source_id: uuid.UUID
    debit: Decimal  # increases what the party owes the business
    credit: Decimal
    balance: Decimal


class StatementOut(BaseModel):
    party_id: uuid.UUID
    party_code: str
    party_name: str
    date_from: date | None
    date_to: date | None
    opening_balance: Decimal
    entries: list[StatementEntry]
    closing_balance: Decimal


class AgingRow(BaseModel):
    party_id: uuid.UUID
    code: str
    name: str
    current: Decimal
    d1_30: Decimal
    d31_60: Decimal
    d61_90: Decimal
    d90_plus: Decimal
    total: Decimal


class TaxRegisterRow(BaseModel):
    doc_date: date
    number: str
    doc_type: DocType
    party_name: str
    registration_type: str | None
    ntn_or_cnic: str | None
    strn: str | None
    value_excl_tax: Decimal
    sales_tax: Decimal
    further_tax: Decimal
    total: Decimal


class TaxRegisterOut(BaseModel):
    kind: Literal["output", "input"]
    date_from: date
    date_to: date
    rows: list[TaxRegisterRow]
    value_excl_tax: Decimal
    sales_tax: Decimal
    further_tax: Decimal
    total: Decimal


class FbrSettingsIn(BaseModel):
    enabled: bool | None = None
    environment: Literal["sandbox", "production"] | None = None
    token: Annotated[str, Field(min_length=8, max_length=500)] | None = None


class FbrSettingsOut(BaseModel):
    enabled: bool
    environment: str
    token_hint: str | None
    api_base: str
    using_mock: bool


class FbrAttemptOut(_Out):
    id: int
    endpoint: str
    http_status: int | None
    outcome: str
    error: str | None
    duration_ms: int
    request: dict[str, object]
    response: dict[str, object] | None
    created_at: datetime


class FbrValidationOut(BaseModel):
    valid: bool
    outcome: str
    errors: list[dict[str, str]]
    message: str | None
