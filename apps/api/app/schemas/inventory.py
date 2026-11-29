import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    model_validator,
)

from app.core import validators as v
from app.models import MovementKind, RegistrationType, SaleType

__all__ = [
    "ImportResult",
    "ImportRowError",
    "Listing",
    "MovementOut",
    "PartyIn",
    "PartyOut",
    "PartyPatch",
    "ProductIn",
    "ProductOut",
    "ProductPatch",
    "StockLevelOut",
    "StockLine",
    "StockPostIn",
    "TransferIn",
    "WarehouseIn",
    "WarehouseOut",
    "WarehousePatch",
]

STANDARD_RATE = Decimal("18.00")


def _blank_to_none(x: object) -> object:
    return None if isinstance(x, str) and not x.strip() else x


Opt = BeforeValidator(_blank_to_none)
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
Qty = Annotated[Decimal, Field(max_digits=14, decimal_places=3)]
NonNegQty = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=3)]
Rate = Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)]
UnitCost = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=4)]
Text = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(str.strip)]
Code = Annotated[
    str, Field(min_length=1, max_length=32), AfterValidator(lambda s: s.strip().upper())
]

NTN = Annotated[str | None, Opt, AfterValidator(v.ntn)]
CNIC = Annotated[str | None, Opt, AfterValidator(v.cnic)]
STRN = Annotated[str | None, Opt, AfterValidator(v.strn)]
HS = Annotated[str | None, Opt, AfterValidator(v.hs_code)]
Phone = Annotated[str | None, Opt, AfterValidator(v.phone_pk)]
Province = Annotated[str | None, Opt, AfterValidator(v.province)]
UOM = Annotated[str, AfterValidator(v.uom)]


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- products ----------


class ProductIn(BaseModel):
    sku: Code
    name: Text
    description: Annotated[str | None, Opt] = None
    hs_code: HS = None
    uom: UOM = "Numbers, pieces, units"
    sale_type: SaleType = SaleType.standard
    tax_rate: Annotated[Rate | None, Opt] = None
    sale_price: Money
    purchase_price: Annotated[Money | None, Opt] = None
    retail_price: Annotated[Money | None, Opt] = None
    track_inventory: bool = True
    reorder_level: Annotated[NonNegQty | None, Opt] = None
    is_active: bool = True

    @model_validator(mode="after")
    def _tax_rules(self) -> Self:
        if self.sale_type in (SaleType.exempt, SaleType.zero_rated):
            if self.tax_rate not in (None, Decimal(0)):
                raise ValueError(f"{self.sale_type.value} goods must have a 0% tax rate")
            self.tax_rate = Decimal(0)
        elif self.tax_rate is None:
            if self.sale_type == SaleType.reduced:
                raise ValueError("Reduced-rate goods need an explicit tax rate")
            self.tax_rate = STANDARD_RATE
        if self.sale_type == SaleType.third_schedule and self.retail_price is None:
            raise ValueError("Third Schedule goods need a printed retail price (MRP)")
        return self


class ProductPatch(BaseModel):
    """Every field optional; merged with the stored product and re-validated as ProductIn."""

    model_config = ConfigDict(extra="forbid")

    sku: str | None = None
    name: str | None = None
    description: str | None = None
    hs_code: str | None = None
    uom: str | None = None
    sale_type: SaleType | None = None
    tax_rate: Decimal | None = None
    sale_price: Decimal | None = None
    purchase_price: Decimal | None = None
    retail_price: Decimal | None = None
    track_inventory: bool | None = None
    reorder_level: Decimal | None = None
    is_active: bool | None = None


class ProductOut(_Out):
    id: uuid.UUID
    sku: str
    name: str
    description: str | None
    hs_code: str | None
    uom: str
    sale_type: SaleType
    tax_rate: Decimal
    sale_price: Decimal
    purchase_price: Decimal | None
    retail_price: Decimal | None
    track_inventory: bool
    reorder_level: Decimal | None
    is_active: bool
    on_hand: Decimal = Decimal(0)
    created_at: datetime


# ---------- parties ----------


class PartyIn(BaseModel):
    code: Code
    name: Text
    is_customer: bool = True
    is_supplier: bool = False
    registration_type: RegistrationType = RegistrationType.unregistered
    ntn: NTN = None
    cnic: CNIC = None
    strn: STRN = None
    province: Province = None
    address: Annotated[str | None, Opt] = None
    phone: Phone = None
    whatsapp: Phone = None
    email: Annotated[EmailStr | None, Opt] = None
    credit_limit: Annotated[Money | None, Opt] = None
    payment_terms_days: int = Field(default=0, ge=0, le=365)
    is_active: bool = True

    @model_validator(mode="after")
    def _rules(self) -> Self:
        if not (self.is_customer or self.is_supplier):
            raise ValueError("A party must be a customer, a supplier, or both")
        if self.registration_type == RegistrationType.registered and not (self.ntn or self.cnic):
            raise ValueError("Registered parties need an NTN or CNIC (FBR requires it on invoices)")
        return self


class PartyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None = None
    name: str | None = None
    is_customer: bool | None = None
    is_supplier: bool | None = None
    registration_type: RegistrationType | None = None
    ntn: str | None = None
    cnic: str | None = None
    strn: str | None = None
    province: str | None = None
    address: str | None = None
    phone: str | None = None
    whatsapp: str | None = None
    email: str | None = None
    credit_limit: Decimal | None = None
    payment_terms_days: int | None = None
    is_active: bool | None = None


class PartyOut(_Out):
    id: uuid.UUID
    code: str
    name: str
    is_customer: bool
    is_supplier: bool
    registration_type: RegistrationType
    ntn: str | None
    cnic: str | None
    strn: str | None
    province: str | None
    address: str | None
    phone: str | None
    whatsapp: str | None
    email: str | None
    credit_limit: Decimal | None
    payment_terms_days: int
    is_active: bool
    created_at: datetime


# ---------- warehouses ----------


class WarehouseIn(BaseModel):
    code: Annotated[
        str, Field(min_length=1, max_length=16), AfterValidator(lambda s: s.strip().upper())
    ]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    address: Annotated[str | None, Opt] = None
    is_default: bool = False


class WarehousePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    address: str | None = None
    is_default: Literal[True] | None = None  # set a new default; you can't "unset" the only one
    is_active: bool | None = None


class WarehouseOut(_Out):
    id: uuid.UUID
    code: str
    name: str
    address: str | None
    is_default: bool
    is_active: bool


# ---------- stock ----------


class StockLine(BaseModel):
    product_id: uuid.UUID
    qty: Qty
    unit_cost: UnitCost | None = None


class StockPostIn(BaseModel):
    kind: Literal["opening", "receipt", "issue", "adjustment"]
    warehouse_id: uuid.UUID | None = None  # default warehouse if omitted
    lines: list[StockLine] = Field(min_length=1, max_length=500)
    note: Annotated[Annotated[str, Field(max_length=500)] | None, Opt] = None
    reference_type: Annotated[str, Field(max_length=32)] | None = None
    reference_id: Annotated[str, Field(max_length=64)] | None = None

    @model_validator(mode="after")
    def _signs(self) -> Self:
        for i, ln in enumerate(self.lines, 1):
            if ln.qty == 0:
                raise ValueError(f"Line {i}: quantity can't be zero")
            if self.kind != "adjustment" and ln.qty < 0:
                raise ValueError(f"Line {i}: use positive quantities; the kind sets the direction")
        if self.kind == "adjustment" and not self.note:
            raise ValueError("Adjustments need a note explaining why (counted, damaged, …)")
        if self.kind in ("opening", "receipt") and any(ln.unit_cost is None for ln in self.lines):
            raise ValueError("Opening stock and receipts need a unit cost on every line")
        return self


class TransferIn(BaseModel):
    from_warehouse_id: uuid.UUID
    to_warehouse_id: uuid.UUID
    lines: list[StockLine] = Field(min_length=1, max_length=500)
    note: Annotated[Annotated[str, Field(max_length=500)] | None, Opt] = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.from_warehouse_id == self.to_warehouse_id:
            raise ValueError("Pick two different warehouses")
        if any(ln.qty <= 0 for ln in self.lines):
            raise ValueError("Transfer quantities must be positive")
        return self


class MovementOut(_Out):
    id: int
    batch_id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    product_name: str
    warehouse_id: uuid.UUID
    warehouse_code: str
    kind: MovementKind
    qty: Decimal
    unit_cost: Decimal | None
    reference_type: str | None
    reference_id: str | None
    note: str | None
    created_by: uuid.UUID | None
    created_at: datetime


class StockLevelOut(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    uom: str
    warehouse_id: uuid.UUID
    warehouse_code: str
    qty: Decimal
    avg_cost: Decimal | None
    value: Decimal | None
    reorder_level: Decimal | None
    low: bool


# ---------- CSV import ----------


class ImportRowError(BaseModel):
    row: int  # 1-based, header is row 1
    key: str | None
    errors: list[str]


class ImportResult(BaseModel):
    dry_run: bool
    created: int
    updated: int
    errors: list[ImportRowError]


class Listing[T](BaseModel):
    items: list[T]
    total: int
