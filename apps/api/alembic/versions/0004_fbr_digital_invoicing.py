"""M3: FBR digital invoicing: per-business PRAL settings, submission outbox, attempt log.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op
from app.core.config import get_settings
from app.core.rls import enable_tenant_rls

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    app_role = get_settings().app_db_role

    op.add_column(
        "tenants", sa.Column("fbr_enabled", sa.Boolean, nullable=False, server_default=sa.false())
    )
    op.add_column(
        "tenants",
        sa.Column("fbr_environment", sa.String(10), nullable=False, server_default="sandbox"),
    )
    op.add_column("tenants", sa.Column("fbr_token_encrypted", sa.String(1000)))
    op.add_column("tenants", sa.Column("fbr_token_hint", sa.String(10)))
    op.create_check_constraint(
        "ck_tenants_fbr_environment", "tenants", "fbr_environment IN ('sandbox', 'production')"
    )

    status = pg.ENUM(
        "pending", "accepted", "rejected", "failed", name="fbr_status", create_type=False
    )
    status.create(op.get_bind())
    op.add_column("documents", sa.Column("fbr_status", status))
    op.add_column("documents", sa.Column("fbr_invoice_number", sa.String(64)))
    op.add_column("documents", sa.Column("fbr_dated", sa.String(32)))
    op.add_column(
        "documents", sa.Column("fbr_attempts", sa.Integer, nullable=False, server_default="0")
    )
    op.add_column("documents", sa.Column("fbr_next_attempt_at", sa.DateTime(timezone=True)))
    op.add_column("documents", sa.Column("fbr_errors", pg.JSONB))
    # The worker's queue: only pending rows, ordered by when they're due.
    op.create_index(
        "ix_documents_fbr_queue",
        "documents",
        ["fbr_next_attempt_at"],
        postgresql_where=sa.text("fbr_status = 'pending'"),
    )
    op.create_index(
        "uq_documents_fbr_invoice_number",
        "documents",
        ["fbr_invoice_number"],
        unique=True,
        postgresql_where=sa.text("fbr_invoice_number IS NOT NULL"),
    )

    op.create_table(
        "fbr_attempts",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("document_id", pg.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("endpoint", sa.String(40), nullable=False),
        sa.Column("http_status", sa.Integer),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("request", pg.JSONB, nullable=False),
        sa.Column("response", pg.JSONB),
        sa.Column("error", sa.Text),
        sa.Column("duration_ms", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_fbr_attempts_document",
        ),
    )
    enable_tenant_rls(op, "fbr_attempts", append_only=True)
    op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON fbr_attempts FROM "{app_role}"')

    # The background worker connects as the RLS-restricted app role, so on its own it can't
    # see any tenant's queue. This narrow SECURITY DEFINER function hands it due jobs across
    # tenants (ids only) and leases them, so two workers never take the same job. The
    # worker then sets each job's tenant context and does the real work under RLS.
    op.execute(f"""
        CREATE FUNCTION fbr_claim_due(p_limit integer, p_lease_seconds integer)
        RETURNS TABLE (tenant_id uuid, document_id uuid)
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public AS $$
            UPDATE documents d
               SET fbr_next_attempt_at = now() + make_interval(secs => p_lease_seconds)
             WHERE d.id IN (
                   SELECT id FROM documents
                    WHERE fbr_status = 'pending' AND fbr_next_attempt_at <= now()
                    ORDER BY fbr_next_attempt_at
                    LIMIT p_limit
                    FOR UPDATE SKIP LOCKED)
            RETURNING d.tenant_id, d.id
        $$;
        REVOKE ALL ON FUNCTION fbr_claim_due(integer, integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION fbr_claim_due(integer, integer) TO "{app_role}";
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS fbr_claim_due(integer, integer)")
    op.drop_table("fbr_attempts")
    op.drop_index("uq_documents_fbr_invoice_number", "documents")
    op.drop_index("ix_documents_fbr_queue", "documents")
    for c in (
        "fbr_errors",
        "fbr_next_attempt_at",
        "fbr_attempts",
        "fbr_dated",
        "fbr_invoice_number",
        "fbr_status",
    ):
        op.drop_column("documents", c)
    op.execute("DROP TYPE IF EXISTS fbr_status")
    op.drop_constraint("ck_tenants_fbr_environment", "tenants")
    for c in ("fbr_token_hint", "fbr_token_encrypted", "fbr_environment", "fbr_enabled"):
        op.drop_column("tenants", c)
