"""M2: document engine (sales & purchase chains), numbering, payments, party ledger.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op
from app.core.config import get_settings
from app.core.rls import enable_tenant_rls

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY, QTY, RATE, COST = sa.Numeric(14, 2), sa.Numeric(14, 3), sa.Numeric(5, 2), sa.Numeric(16, 4)
UUID = pg.UUID(as_uuid=True)


def _fk(cols: list[str], table: str, name: str, **kw: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", *cols], [f"{table}.tenant_id", f"{table}.id"], name=name, **kw
    )


def _tenant() -> sa.Column[object]:
    return sa.Column(
        "tenant_id",
        UUID,
        sa.ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def _ts() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def money(name: str) -> sa.Column[object]:
    return sa.Column(name, MONEY, nullable=False, server_default="0")


def upgrade() -> None:
    app_role = get_settings().app_db_role
    bind = op.get_bind()

    op.add_column("tenants", sa.Column("address", sa.String(300)))
    op.add_column(
        "tenants", sa.Column("further_tax_rate", RATE, nullable=False, server_default="4.00")
    )
    op.create_unique_constraint("uq_parties_tenant_id", "parties", ["tenant_id", "id"])

    doc_type = pg.ENUM(
        "quotation",
        "sales_order",
        "sales_invoice",
        "credit_note",
        "purchase_order",
        "goods_receipt",
        "purchase_bill",
        name="doc_type",
        create_type=False,
    )
    doc_status = pg.ENUM(
        "draft",
        "open",
        "partial",
        "closed",
        "posted",
        "cancelled",
        name="doc_status",
        create_type=False,
    )
    direction = pg.ENUM("in", "out", name="payment_direction", create_type=False)
    method = pg.ENUM(
        "cash",
        "bank_transfer",
        "cheque",
        "online",
        "other",
        name="payment_method",
        create_type=False,
    )
    for e in (doc_type, doc_status, direction, method):
        e.create(bind)
    sale_type = pg.ENUM(name="sale_type", create_type=False)

    op.create_table(
        "documents",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("doc_type", doc_type, nullable=False),
        sa.Column("number", sa.String(32)),
        sa.Column("status", doc_status, nullable=False),
        sa.Column("party_id", UUID, nullable=False, index=True),
        sa.Column("warehouse_id", UUID),
        sa.Column("source_id", UUID, index=True),
        sa.Column("doc_date", sa.Date, nullable=False),
        sa.Column("due_date", sa.Date),
        sa.Column("reference", sa.String(64)),
        sa.Column("notes", sa.Text),
        sa.Column("party_name", sa.String(200)),
        sa.Column("party_registration_type", sa.String(20)),
        sa.Column("party_ntn", sa.String(9)),
        sa.Column("party_cnic", sa.String(13)),
        sa.Column("party_strn", sa.String(13)),
        sa.Column("party_province", sa.String(50)),
        sa.Column("party_address", sa.Text),
        money("subtotal"),
        money("discount_total"),
        money("sales_tax_total"),
        money("further_tax_total"),
        money("total"),
        money("amount_settled"),
        sa.Column("posted_at", sa.DateTime(timezone=True)),
        sa.Column("posted_by", UUID),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        *_ts(),
        sa.UniqueConstraint("tenant_id", "doc_type", "number", name="uq_documents_number"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_documents_tenant_id"),
        _fk(["party_id"], "parties", "fk_documents_party"),
        _fk(["warehouse_id"], "warehouses", "fk_documents_warehouse"),
        _fk(["source_id"], "documents", "fk_documents_source"),
        sa.CheckConstraint(
            "amount_settled >= 0 AND amount_settled <= total", name="ck_documents_settled_range"
        ),
        # A posted/issued document always has a number; a draft never does.
        sa.CheckConstraint(
            "(status = 'draft') = (number IS NULL)", name="ck_documents_number_iff_issued"
        ),
    )
    op.create_index("ix_documents_type_status", "documents", ["tenant_id", "doc_type", "status"])

    op.create_table(
        "document_lines",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("document_id", UUID, nullable=False, index=True),
        sa.Column("line_no", sa.Integer, nullable=False),
        sa.Column("product_id", UUID, nullable=False, index=True),
        sa.Column("source_line_id", UUID, index=True),
        sa.Column("description", sa.String(200), nullable=False),
        sa.Column("hs_code", sa.String(9)),
        sa.Column("uom", sa.String(50), nullable=False),
        sa.Column("sale_type", sale_type, nullable=False),
        sa.Column("retail_price", MONEY),
        sa.Column("qty", QTY, nullable=False),
        sa.Column("unit_price", COST, nullable=False),
        money("discount"),
        sa.Column("tax_rate", RATE, nullable=False),
        sa.Column("value_excl_tax", MONEY, nullable=False),
        sa.Column("sales_tax", MONEY, nullable=False),
        money("further_tax"),
        money("extra_tax"),
        money("fed_payable"),
        money("tax_withheld"),
        sa.Column("sro_schedule_no", sa.String(64)),
        sa.Column("sro_item_serial_no", sa.String(32)),
        sa.Column("line_total", MONEY, nullable=False),
        sa.Column("fulfilled_qty", QTY, nullable=False, server_default="0"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_document_lines_tenant_id"),
        sa.UniqueConstraint("document_id", "line_no", name="uq_document_lines_line_no"),
        _fk(["document_id"], "documents", "fk_document_lines_document", ondelete="CASCADE"),
        _fk(["product_id"], "products", "fk_document_lines_product"),
        _fk(["source_line_id"], "document_lines", "fk_document_lines_source"),
        sa.CheckConstraint("qty > 0", name="ck_document_lines_positive_qty"),
        sa.CheckConstraint(
            "fulfilled_qty >= 0 AND fulfilled_qty <= qty", name="ck_document_lines_fulfilment"
        ),
    )

    op.create_table(
        "document_sequences",
        _tenant(),
        sa.Column("series", sa.String(32), nullable=False),
        sa.Column("next_number", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "series"),
    )

    op.create_table(
        "payments",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("number", sa.String(32), nullable=False),
        sa.Column("direction", direction, nullable=False),
        sa.Column("party_id", UUID, nullable=False, index=True),
        sa.Column("pay_date", sa.Date, nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        money("allocated"),
        sa.Column("method", method, nullable=False),
        sa.Column("reference", sa.String(64)),
        sa.Column("notes", sa.Text),
        sa.Column("created_by", UUID),
        *_ts(),
        sa.UniqueConstraint("tenant_id", "number", name="uq_payments_number"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_payments_tenant_id"),
        _fk(["party_id"], "parties", "fk_payments_party"),
        sa.CheckConstraint("amount > 0", name="ck_payments_positive_amount"),
        sa.CheckConstraint(
            "allocated >= 0 AND allocated <= amount", name="ck_payments_allocated_range"
        ),
    )
    op.create_table(
        "payment_allocations",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant(),
        sa.Column("payment_id", UUID, nullable=False, index=True),
        sa.Column("document_id", UUID, nullable=False, index=True),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        _fk(["payment_id"], "payments", "fk_alloc_payment"),
        _fk(["document_id"], "documents", "fk_alloc_document"),
        sa.CheckConstraint("amount > 0", name="ck_payment_allocations_positive_amount"),
    )
    op.create_table(
        "ledger_entries",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant(),
        sa.Column("party_id", UUID, nullable=False, index=True),
        sa.Column("entry_date", sa.Date, nullable=False, index=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("source_id", UUID, nullable=False),
        sa.Column("number", sa.String(32), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        _fk(["party_id"], "parties", "fk_ledger_party"),
        sa.CheckConstraint("amount <> 0", name="ck_ledger_entries_nonzero"),
    )

    for t in ("documents", "document_lines", "document_sequences", "payments"):
        enable_tenant_rls(op, t)
    for t in ("payment_allocations", "ledger_entries"):
        enable_tenant_rls(op, t, append_only=True)
        op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON {t} FROM "{app_role}"')


def downgrade() -> None:
    for t in (
        "ledger_entries",
        "payment_allocations",
        "payments",
        "document_sequences",
        "document_lines",
        "documents",
    ):
        op.drop_table(t)
    for e in ("payment_method", "payment_direction", "doc_status", "doc_type"):
        op.execute(f"DROP TYPE IF EXISTS {e}")
    op.drop_constraint("uq_parties_tenant_id", "parties")
    op.drop_column("tenants", "further_tax_rate")
    op.drop_column("tenants", "address")
