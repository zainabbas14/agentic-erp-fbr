"""M4: WhatsApp inbox, agent suggestions, AI run log.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op
from app.core.config import get_settings
from app.core.rls import enable_tenant_rls

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = pg.UUID(as_uuid=True)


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


def _fk(cols: list[str], table: str, name: str, **kw: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", *cols], [f"{table}.tenant_id", f"{table}.id"], name=name, **kw
    )


def upgrade() -> None:
    app_role = get_settings().app_db_role
    bind = op.get_bind()

    op.add_column("tenants", sa.Column("whatsapp_phone_number_id", sa.String(40), unique=True))
    op.add_column("tenants", sa.Column("whatsapp_token_encrypted", sa.String(1000)))
    op.add_column("tenants", sa.Column("whatsapp_token_hint", sa.String(10)))

    direction = pg.ENUM("in", "out", name="message_direction", create_type=False)
    agent_status = pg.ENUM(
        "pending", "done", "failed", "skipped", name="agent_status", create_type=False
    )
    sugg_status = pg.ENUM(
        "open", "approved", "dismissed", name="suggestion_status", create_type=False
    )
    for e in (direction, agent_status, sugg_status):
        e.create(bind)

    op.create_table(
        "conversations",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("wa_id", sa.String(20), nullable=False),
        sa.Column("profile_name", sa.String(200)),
        sa.Column("party_id", UUID),
        sa.Column("unread", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_message_at", sa.DateTime(timezone=True), index=True),
        sa.Column("last_preview", sa.String(200)),
        *_ts(),
        sa.UniqueConstraint("tenant_id", "wa_id", name="uq_conversations_wa_id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id"),
        _fk(["party_id"], "parties", "fk_conversations_party"),
    )
    op.create_table(
        "messages",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("conversation_id", UUID, nullable=False, index=True),
        sa.Column("direction", direction, nullable=False),
        sa.Column("wa_message_id", sa.String(128)),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("sent_by", UUID),
        sa.Column("delivery", sa.String(20)),
        sa.Column("agent_status", agent_status),
        sa.Column("agent_next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("agent_attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            index=True,
        ),
        sa.UniqueConstraint("tenant_id", "wa_message_id", name="uq_messages_wa_message_id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_messages_tenant_id"),
        _fk(["conversation_id"], "conversations", "fk_messages_conversation", ondelete="CASCADE"),
    )
    op.create_index(
        "ix_messages_agent_queue",
        "messages",
        ["agent_next_attempt_at"],
        postgresql_where=sa.text("agent_status = 'pending'"),
    )
    op.create_table(
        "agent_suggestions",
        sa.Column("id", UUID, primary_key=True),
        _tenant(),
        sa.Column("conversation_id", UUID, nullable=False, index=True),
        sa.Column("message_id", UUID, nullable=False, index=True),
        sa.Column("status", sugg_status, nullable=False),
        sa.Column("intent", sa.String(32), nullable=False),
        sa.Column("language", sa.String(16), nullable=False),
        sa.Column("summary", sa.Text),
        sa.Column("items", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("unmatched", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("notes", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("document_id", UUID),
        sa.Column("quote_total", sa.Numeric(14, 2)),
        sa.Column("reply_draft", sa.Text, nullable=False),
        sa.Column("grounded", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("decided_by", UUID),
        *_ts(),
        _fk(["message_id"], "messages", "fk_suggestions_message"),
        _fk(["conversation_id"], "conversations", "fk_suggestions_conversation"),
        _fk(["document_id"], "documents", "fk_suggestions_document"),
    )
    op.create_table(
        "ai_runs",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant(),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("model", sa.String(80), nullable=False),
        sa.Column("ok", sa.Boolean, nullable=False),
        sa.Column("latency_ms", sa.Integer, nullable=False),
        sa.Column("input_tokens", sa.Integer),
        sa.Column("output_tokens", sa.Integer),
        sa.Column("error", sa.Text),
        sa.Column("ref_id", sa.String(64)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), index=True
        ),
    )

    for t in ("conversations", "messages", "agent_suggestions"):
        enable_tenant_rls(op, t)
    enable_tenant_rls(op, "ai_runs", append_only=True)
    op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON ai_runs FROM "{app_role}"')

    # The webhook is unauthenticated (Meta signs it instead), so it can't read tenants
    # under RLS. This returns only which business owns a WhatsApp phone_number_id.
    op.execute(f"""
        CREATE FUNCTION whatsapp_tenant_for(p_phone_number_id text) RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
        $$ SELECT id FROM tenants WHERE whatsapp_phone_number_id = p_phone_number_id AND deleted_at IS NULL $$;
        REVOKE ALL ON FUNCTION whatsapp_tenant_for(text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION whatsapp_tenant_for(text) TO "{app_role}";

        CREATE FUNCTION agent_claim_due(p_limit integer, p_lease_seconds integer)
        RETURNS TABLE (tenant_id uuid, message_id uuid)
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public AS $$
            UPDATE messages m
               SET agent_next_attempt_at = now() + make_interval(secs => p_lease_seconds)
             WHERE m.id IN (
                   SELECT id FROM messages
                    WHERE agent_status = 'pending' AND agent_next_attempt_at <= now()
                    ORDER BY agent_next_attempt_at
                    LIMIT p_limit
                    FOR UPDATE SKIP LOCKED)
            RETURNING m.tenant_id, m.id
        $$;
        REVOKE ALL ON FUNCTION agent_claim_due(integer, integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION agent_claim_due(integer, integer) TO "{app_role}";
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS agent_claim_due(integer, integer)")
    op.execute("DROP FUNCTION IF EXISTS whatsapp_tenant_for(text)")
    for t in ("ai_runs", "agent_suggestions", "messages", "conversations"):
        op.drop_table(t)
    for e in ("suggestion_status", "agent_status", "message_direction"):
        op.execute(f"DROP TYPE IF EXISTS {e}")
    for c in ("whatsapp_token_hint", "whatsapp_token_encrypted", "whatsapp_phone_number_id"):
        op.drop_column("tenants", c)
