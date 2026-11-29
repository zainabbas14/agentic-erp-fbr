"""M1: master data (products, parties, warehouses) and the stock ledger."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDelete, TenantScoped, Timestamps, UUIDPk

MONEY = Numeric(14, 2)
QTY = Numeric(14, 3)
RATE = Numeric(5, 2)
COST = Numeric(16, 4)


def _enum(e: type[enum.Enum], name: str) -> Enum:
    return Enum(e, name=name, values_callable=lambda x: [m.value for m in x])


class SaleType(enum.StrEnum):
    """How sales tax applies. Mapped to FBR's `saleType` strings in M3."""

    standard = "standard"  # goods at standard rate (18%)
    reduced = "reduced"  # goods at reduced rate
    third_schedule = "third_schedule"  # tax charged on printed retail price (MRP)
    exempt = "exempt"
    zero_rated = "zero_rated"


class RegistrationType(enum.StrEnum):
    registered = "registered"  # sales-tax registered: NTN/CNIC (+ STRN) required on invoices
    unregistered = "unregistered"


class MovementKind(enum.StrEnum):
    opening = "opening"
    receipt = "receipt"
    issue = "issue"
    adjustment = "adjustment"
    transfer_in = "transfer_in"
    transfer_out = "transfer_out"


class Product(UUIDPk, TenantScoped, Timestamps, SoftDelete, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("tenant_id", "sku", name="uq_products_tenant_sku"),
        # Target for composite FKs, so a row can only reference a product of its own tenant.
        UniqueConstraint("tenant_id", "id", name="uq_products_tenant_id"),
    )
    __audited__ = True

    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    hs_code: Mapped[str | None] = mapped_column(String(9))  # "8471.3010"
    uom: Mapped[str] = mapped_column(String(50), nullable=False)
    sale_type: Mapped[SaleType] = mapped_column(_enum(SaleType, "sale_type"), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False)
    sale_price: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    purchase_price: Mapped[Decimal | None] = mapped_column(MONEY)
    retail_price: Mapped[Decimal | None] = mapped_column(MONEY)  # MRP, for 3rd-schedule goods
    track_inventory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reorder_level: Mapped[Decimal | None] = mapped_column(QTY)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Party(UUIDPk, TenantScoped, Timestamps, SoftDelete, Base):
    """Customers and suppliers share one table: plenty of businesses are both."""

    __tablename__ = "parties"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_parties_tenant_code"),
        UniqueConstraint("tenant_id", "id", name="uq_parties_tenant_id"),
    )
    __audited__ = True

    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_customer: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_supplier: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    registration_type: Mapped[RegistrationType] = mapped_column(
        _enum(RegistrationType, "registration_type"), nullable=False
    )
    ntn: Mapped[str | None] = mapped_column(String(9))  # 7 digits, optional "-check"
    cnic: Mapped[str | None] = mapped_column(String(13))  # 13 digits
    strn: Mapped[str | None] = mapped_column(String(13))
    province: Mapped[str | None] = mapped_column(String(50))
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(20))
    whatsapp: Mapped[str | None] = mapped_column(String(20))  # E.164, used by M4
    email: Mapped[str | None] = mapped_column(String(320))
    credit_limit: Mapped[Decimal | None] = mapped_column(MONEY)
    payment_terms_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Warehouse(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "warehouses"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_warehouses_tenant_code"),
        UniqueConstraint("tenant_id", "id", name="uq_warehouses_tenant_id"),
    )
    __audited__ = True

    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class StockMovement(TenantScoped, Base):
    """Append-only ledger. Never edited: corrections are new adjustment rows."""

    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint("qty <> 0", name="nonzero_qty"),
        ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["products.tenant_id", "products.id"],
            name="fk_stock_movements_product",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name="fk_stock_movements_warehouse",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    kind: Mapped[MovementKind] = mapped_column(_enum(MovementKind, "movement_kind"), nullable=False)
    qty: Mapped[Decimal] = mapped_column(QTY, nullable=False)  # signed: + in, - out
    unit_cost: Mapped[Decimal | None] = mapped_column(COST)
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    reference_type: Mapped[str | None] = mapped_column(String(32))  # e.g. "sales_invoice" in M2
    reference_id: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class StockLevel(TenantScoped, Base):
    """Running balance per product per warehouse, updated atomically with each movement.
    A CHECK constraint makes negative stock impossible even under concurrent requests."""

    __tablename__ = "stock_levels"
    __table_args__ = (
        CheckConstraint("qty >= 0", name="non_negative"),
        ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["products.tenant_id", "products.id"],
            name="fk_stock_levels_product",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name="fk_stock_levels_warehouse",
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    qty: Mapped[Decimal] = mapped_column(QTY, nullable=False, default=Decimal(0))
    avg_cost: Mapped[Decimal | None] = mapped_column(COST)  # weighted average
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
