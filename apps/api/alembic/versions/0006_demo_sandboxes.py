"""M5: per-visitor demo sandboxes that clean themselves up.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.core.config import get_settings

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    app_role = get_settings().app_db_role
    op.add_column(
        "tenants", sa.Column("is_demo", sa.Boolean, nullable=False, server_default=sa.false())
    )
    op.add_column("tenants", sa.Column("demo_expires_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_tenants_demo_expires_at",
        "tenants",
        ["demo_expires_at"],
        postgresql_where=sa.text("is_demo"),
    )

    # The app role can't delete append-only rows (audit log, ledger, stock movements) and
    # can't see other tenants, by design. Expired demo businesses are removed through this
    # one narrow function instead: it only ever touches tenants flagged is_demo, and only
    # after they expire. Every tenant-owned table cascades from tenants except the audit log.
    op.execute(
        """
        CREATE FUNCTION demo_purge_expired(max_tenants integer) RETURNS integer
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public AS $$
        DECLARE
            t uuid;
            members uuid[];
            n integer := 0;
        BEGIN
            FOR t IN
                SELECT id FROM tenants
                WHERE is_demo AND demo_expires_at < now()
                ORDER BY demo_expires_at
                LIMIT max_tenants
                FOR UPDATE SKIP LOCKED
            LOOP
                SELECT coalesce(array_agg(user_id), '{}') INTO members
                FROM memberships WHERE tenant_id = t;
                DELETE FROM audit_logs WHERE tenant_id = t;  -- kept without an FK on purpose
                DELETE FROM tenants WHERE id = t;
                -- Demo visitors' throwaway accounts go too, unless they joined a real business.
                DELETE FROM users u
                WHERE u.id = ANY(members)
                  AND right(u.email, 13) = '@demo.invalid'
                  AND NOT EXISTS (SELECT 1 FROM memberships m WHERE m.user_id = u.id);
                n := n + 1;
            END LOOP;
            RETURN n;
        END $$;
        REVOKE ALL ON FUNCTION demo_purge_expired(integer) FROM PUBLIC;
        """
    )
    op.execute(f'GRANT EXECUTE ON FUNCTION demo_purge_expired(integer) TO "{app_role}"')

    # Live demo count for the global cap (the app role can only see its own tenant).
    op.execute(
        """
        CREATE FUNCTION demo_live_count() RETURNS integer
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
        $$ SELECT count(*)::integer FROM tenants WHERE is_demo AND demo_expires_at >= now() $$;
        REVOKE ALL ON FUNCTION demo_live_count() FROM PUBLIC;
        """
    )
    op.execute(f'GRANT EXECUTE ON FUNCTION demo_live_count() TO "{app_role}"')


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS demo_live_count()")
    op.execute("DROP FUNCTION IF EXISTS demo_purge_expired(integer)")
    op.drop_index("ix_tenants_demo_expires_at", table_name="tenants")
    op.drop_column("tenants", "demo_expires_at")
    op.drop_column("tenants", "is_demo")
