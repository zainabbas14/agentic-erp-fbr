"""M1: products, parties, warehouses, stock ledger and balances.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op
from app.core.config import get_settings
from app.core.rls import enable_tenant_rls

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY, QTY, RATE, COST = sa.Numeric(14, 2), sa.Numeric(14, 3), sa.Numeric(5, 2), sa.Numeric(16, 4)


def _ts() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _tenant() -> sa.Column[object]:
    return sa.Column(
        "tenant_id",
        pg.UUID(as_uuid=True),
        sa.ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def _same_tenant_fks(table: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["products.tenant_id", "products.id"],
            name=f"fk_{table}_product",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "warehouse_id"],
            ["warehouses.tenant_id", "warehouses.id"],
            name=f"fk_{table}_warehouse",
        ),
    ]


def upgrade() -> None:
    app_role = get_settings().app_db_role
    bind = op.get_bind()

    sale_type = pg.ENUM(
        "standard",
        "reduced",
        "third_schedule",
        "exempt",
        "zero_rated",
        name="sale_type",
        create_type=False,
    )
    reg_type = pg.ENUM("registered", "unregistered", name="registration_type", create_type=False)
    move_kind = pg.ENUM(
        "opening",
        "receipt",
        "issue",
        "adjustment",
        "transfer_in",
        "transfer_out",
        name="movement_kind",
        create_type=False,
    )
    for e in (sale_type, reg_type, move_kind):
        e.create(bind)

    op.create_table(
        "products",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        _tenant(),
        sa.Column("sku", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("hs_code", sa.String(9)),
        sa.Column("uom", sa.String(50), nullable=False),
        sa.Column("sale_type", sale_type, nullable=False),
        sa.Column("tax_rate", RATE, nullable=False),
        sa.Column("sale_price", MONEY, nullable=False),
        sa.Column("purchase_price", MONEY),
        sa.Column("retail_price", MONEY),
        sa.Column("track_inventory", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("reorder_level", QTY),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        *_ts(),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("tenant_id", "sku", name="uq_products_tenant_sku"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_products_tenant_id"),
        sa.CheckConstraint("tax_rate >= 0 AND tax_rate <= 100", name="ck_products_tax_rate"),
        sa.CheckConstraint("sale_price >= 0", name="ck_products_sale_price"),
        sa.CheckConstraint(
            "hs_code IS NULL OR hs_code ~ '^[0-9]{4}\\.[0-9]{4}$'", name="ck_products_hs_code"
        ),
        sa.CheckConstraint(
            "sale_type <> 'third_schedule' OR retail_price IS NOT NULL", name="ck_products_mrp"
        ),
    )
    op.create_table(
        "parties",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        _tenant(),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("is_customer", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("is_supplier", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("registration_type", reg_type, nullable=False),
        sa.Column("ntn", sa.String(9)),
        sa.Column("cnic", sa.String(13)),
        sa.Column("strn", sa.String(13)),
        sa.Column("province", sa.String(50)),
        sa.Column("address", sa.Text),
        sa.Column("phone", sa.String(20)),
        sa.Column("whatsapp", sa.String(20)),
        sa.Column("email", sa.String(320)),
        sa.Column("credit_limit", MONEY),
        sa.Column("payment_terms_days", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        *_ts(),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("tenant_id", "code", name="uq_parties_tenant_code"),
        sa.CheckConstraint("is_customer OR is_supplier", name="ck_parties_has_kind"),
        sa.CheckConstraint(
            "registration_type = 'unregistered' OR ntn IS NOT NULL OR cnic IS NOT NULL",
            name="ck_parties_registered_has_id",
        ),
    )
    op.create_table(
        "warehouses",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        _tenant(),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("address", sa.Text),
        sa.Column("is_default", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        *_ts(),
        sa.UniqueConstraint("tenant_id", "code", name="uq_warehouses_tenant_code"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_warehouses_tenant_id"),
    )
    # At most one default warehouse per business.
    op.create_index(
        "uq_warehouses_one_default",
        "warehouses",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )

    op.create_table(
        "stock_movements",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant(),
        sa.Column("product_id", pg.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("warehouse_id", pg.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("kind", move_kind, nullable=False),
        sa.Column("qty", QTY, nullable=False),
        sa.Column("unit_cost", COST),
        sa.Column("batch_id", pg.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("reference_type", sa.String(32)),
        sa.Column("reference_id", sa.String(64)),
        sa.Column("note", sa.Text),
        sa.Column("created_by", pg.UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            index=True,
        ),
        sa.CheckConstraint("qty <> 0", name="ck_stock_movements_nonzero_qty"),
        sa.CheckConstraint(
            "(kind IN ('opening','receipt','transfer_in') AND qty > 0)"
            " OR (kind IN ('issue','transfer_out') AND qty < 0)"
            " OR kind = 'adjustment'",
            name="ck_stock_movements_sign",
        ),
        *_same_tenant_fks("stock_movements"),
    )
    op.create_table(
        "stock_levels",
        _tenant(),
        sa.Column("product_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("warehouse_id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("qty", QTY, nullable=False, server_default="0"),
        sa.Column("avg_cost", COST),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("qty >= 0", name="ck_stock_levels_non_negative"),
        *_same_tenant_fks("stock_levels"),
    )

    for t in ("products", "parties", "warehouses", "stock_levels"):
        enable_tenant_rls(op, t)
    enable_tenant_rls(op, "stock_movements", append_only=True)
    op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON stock_movements FROM "{app_role}"')

    # Existing businesses get a default warehouse. Runs as the owner role, so RLS doesn't apply.
    op.execute("""
        INSERT INTO warehouses (id, tenant_id, code, name, is_default)
        SELECT gen_random_uuid(), t.id, 'MAIN', 'Main warehouse', true FROM tenants t
    """)


def downgrade() -> None:
    for t in ("stock_levels", "stock_movements", "warehouses", "parties", "products"):
        op.drop_table(t)
    for e in ("movement_kind", "registration_type", "sale_type"):
        op.execute(f"DROP TYPE IF EXISTS {e}")
