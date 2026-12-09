"""M4: WhatsApp conversations, the agent's suggestions, and a log of every AI call."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk


def _enum(e: type[enum.Enum], name: str) -> Enum:
    return Enum(e, name=name, values_callable=lambda x: [m.value for m in x])


class MessageDirection(enum.StrEnum):
    inbound = "in"
    outbound = "out"


class AgentStatus(enum.StrEnum):
    pending = "pending"
    done = "done"
    failed = "failed"
    skipped = "skipped"


class SuggestionStatus(enum.StrEnum):
    open = "open"
    approved = "approved"
    dismissed = "dismissed"


class Conversation(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "wa_id", name="uq_conversations_wa_id"),
        UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "party_id"],
            ["parties.tenant_id", "parties.id"],
            name="fk_conversations_party",
        ),
    )

    wa_id: Mapped[str] = mapped_column(String(20), nullable=False)  # E.164 without "+"
    profile_name: Mapped[str | None] = mapped_column(String(200))
    party_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    unread: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_preview: Mapped[str | None] = mapped_column(String(200))


class Message(UUIDPk, TenantScoped, Base):
    __tablename__ = "messages"
    __table_args__ = (
        # Meta retries webhooks: the WhatsApp message id makes ingestion idempotent.
        UniqueConstraint("tenant_id", "wa_message_id", name="uq_messages_wa_message_id"),
        UniqueConstraint("tenant_id", "id", name="uq_messages_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_messages_conversation",
            ondelete="CASCADE",
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    direction: Mapped[MessageDirection] = mapped_column(
        _enum(MessageDirection, "message_direction"), nullable=False
    )
    wa_message_id: Mapped[str | None] = mapped_column(String(128))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    sent_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True)
    )  # user who approved a reply
    delivery: Mapped[str | None] = mapped_column(String(20))  # outbound: sent | simulated | failed
    agent_status: Mapped[AgentStatus | None] = mapped_column(_enum(AgentStatus, "agent_status"))
    agent_next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    agent_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class Suggestion(UUIDPk, TenantScoped, Timestamps, Base):
    """What the agent proposes for one inbound message. Nothing reaches the customer or
    the books until a person approves it."""

    __tablename__ = "agent_suggestions"
    __audited__ = True
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["messages.tenant_id", "messages.id"],
            name="fk_suggestions_message",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_suggestions_conversation",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_suggestions_document",
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    status: Mapped[SuggestionStatus] = mapped_column(
        _enum(SuggestionStatus, "suggestion_status"), nullable=False
    )
    intent: Mapped[str] = mapped_column(String(32), nullable=False)
    language: Mapped[str] = mapped_column(String(16), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    unmatched: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    notes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # draft sales order
    quote_total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    reply_draft: Mapped[str] = mapped_column(Text, nullable=False)
    grounded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class AiRun(TenantScoped, Base):
    """Append-only observability log: one row per model call."""

    __tablename__ = "ai_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)  # extract | reply | ask
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    ref_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
