"""M0 foundations: tenants, users, memberships, invitations, audit log, RLS.

Revision ID: 0001
Revises:
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op
from app.core.config import get_settings
from app.core.rls import enable_tenant_rls

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = ("owner", "accountant", "sales", "viewer")


def _ts() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    app_role = get_settings().app_db_role

    # Anything this owner creates later is usable by the app role automatically.
    op.execute(
        f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{app_role}"'
    )
    op.execute(
        f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO "{app_role}"'
    )

    # Context helpers read the transaction-local settings set by the API.
    op.execute("""
        CREATE FUNCTION app_current_tenant() RETURNS uuid LANGUAGE sql STABLE AS
        $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$;
        CREATE FUNCTION app_current_user() RETURNS uuid LANGUAGE sql STABLE AS
        $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;
    """)

    member_role = pg.ENUM(*ROLES, name="member_role", create_type=False)
    member_role.create(op.get_bind())

    op.create_table(
        "tenants",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("ntn", sa.String(20)),
        sa.Column("strn", sa.String(20)),
        sa.Column("province", sa.String(50)),
        *_ts(),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "users",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("token_version", sa.Integer, nullable=False, server_default="0"),
        *_ts(),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("email = lower(email)", name="email_lowercase"),
    )
    op.create_table(
        "memberships",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "user_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("role", member_role, nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        *_ts(),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_memberships_tenant_user"),
    )
    op.create_table(
        "invitations",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("role", member_role, nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "invited_by", pg.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        *_ts(),
    )
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", pg.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("actor_user_id", pg.UUID(as_uuid=True)),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", sa.String(64)),
        sa.Column("changes", pg.JSONB, nullable=False, server_default="{}"),
        sa.Column("ip", pg.INET),
        sa.Column("user_agent", sa.String(300)),
        sa.Column("request_id", sa.String(64)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            index=True,
        ),
    )

    # ---- Row-level security -------------------------------------------------------
    # tenants: visible if it's the active tenant or one the user belongs to (switcher).
    op.execute("""
        ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenants_select ON tenants FOR SELECT USING (
            id = app_current_tenant() OR EXISTS (
                SELECT 1 FROM memberships m
                WHERE m.tenant_id = tenants.id AND m.user_id = app_current_user() AND m.is_active
            )
        );
        CREATE POLICY tenants_insert ON tenants FOR INSERT WITH CHECK (id = app_current_tenant());
        CREATE POLICY tenants_update ON tenants FOR UPDATE
            USING (id = app_current_tenant()) WITH CHECK (id = app_current_tenant());
    """)
    # users: yourself, or people who share the active tenant. Only you can edit you.
    op.execute("""
        ALTER TABLE users ENABLE ROW LEVEL SECURITY;
        CREATE POLICY users_select ON users FOR SELECT USING (
            id = app_current_user() OR EXISTS (
                SELECT 1 FROM memberships m
                WHERE m.user_id = users.id AND m.tenant_id = app_current_tenant()
            )
        );
        CREATE POLICY users_insert ON users FOR INSERT WITH CHECK (id = app_current_user());
        CREATE POLICY users_update ON users FOR UPDATE
            USING (id = app_current_user()) WITH CHECK (id = app_current_user());
    """)
    # memberships: the active tenant's roster, plus your own memberships elsewhere (read only).
    op.execute("""
        ALTER TABLE memberships ENABLE ROW LEVEL SECURITY;
        CREATE POLICY memberships_select ON memberships FOR SELECT
            USING (tenant_id = app_current_tenant() OR user_id = app_current_user());
        CREATE POLICY memberships_insert ON memberships FOR INSERT
            WITH CHECK (tenant_id = app_current_tenant());
        CREATE POLICY memberships_update ON memberships FOR UPDATE
            USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());
        CREATE POLICY memberships_delete ON memberships FOR DELETE
            USING (tenant_id = app_current_tenant());
    """)
    enable_tenant_rls(op, "invitations")
    enable_tenant_rls(op, "audit_logs", append_only=True)

    # Audit log is append-only for the app, enforced by privileges, not just code.
    op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM "{app_role}"')

    # Login lookup: the only way an unauthenticated request can read from users.
    op.execute(f"""
        CREATE FUNCTION auth_lookup_user(p_email text)
        RETURNS TABLE (id uuid, password_hash text, is_active boolean, token_version integer)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
        $$ SELECT u.id, u.password_hash, u.is_active, u.token_version
           FROM users u WHERE u.email = lower(p_email) AND u.deleted_at IS NULL $$;
        REVOKE ALL ON FUNCTION auth_lookup_user(text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION auth_lookup_user(text) TO "{app_role}";
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS auth_lookup_user(text)")
    for t in ("audit_logs", "invitations", "memberships", "users", "tenants"):
        op.drop_table(t)
    op.execute("DROP TYPE IF EXISTS member_role")
    op.execute(
        "DROP FUNCTION IF EXISTS app_current_user(); DROP FUNCTION IF EXISTS app_current_tenant();"
    )
