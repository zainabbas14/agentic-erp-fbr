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
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDelete, TenantScoped, Timestamps, UUIDPk


class Role(enum.StrEnum):
    owner = "owner"
    accountant = "accountant"
    sales = "sales"
    viewer = "viewer"


role_enum = Enum(Role, name="member_role", values_callable=lambda e: [m.value for m in e])


class Tenant(UUIDPk, Timestamps, SoftDelete, Base):
    """A business. NTN/STRN are needed later for FBR digital invoicing (M3)."""

    __tablename__ = "tenants"
    __audited__ = True

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    ntn: Mapped[str | None] = mapped_column(String(20))
    strn: Mapped[str | None] = mapped_column(String(20))
    province: Mapped[str | None] = mapped_column(String(50))
    address: Mapped[str | None] = mapped_column(String(300))
    # Further tax on supplies to unregistered buyers (Sales Tax Act s.3(1A)); a setting so a
    # Finance Act change is a settings edit, not a deploy.
    further_tax_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("4.00")
    )
    # FBR Digital Invoicing. The PRAL token is stored encrypted (app.core.crypto).
    fbr_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fbr_environment: Mapped[str] = mapped_column(String(10), nullable=False, default="sandbox")
    fbr_token_encrypted: Mapped[str | None] = mapped_column(String(1000))
    fbr_token_hint: Mapped[str | None] = mapped_column(String(10))
    # WhatsApp Business (Meta Cloud API). With no access token the inbox runs in simulator
    # mode: replies are recorded but not sent.
    whatsapp_phone_number_id: Mapped[str | None] = mapped_column(String(40), unique=True)
    whatsapp_token_encrypted: Mapped[str | None] = mapped_column(String(1000))
    whatsapp_token_hint: Mapped[str | None] = mapped_column(String(10))
    # "Try the live demo" sandboxes: deleted by demo_purge_expired() once expired.
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    demo_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class User(UUIDPk, Timestamps, SoftDelete, Base):
    """Global identity. One user can belong to many tenants through memberships."""

    __tablename__ = "users"
    __audited__ = True
    __audit_redact__ = frozenset({"password_hash"})

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Bumped on "log out everywhere" or password change; invalidates every issued token.
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Membership(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_memberships_tenant_user"),)
    __audited__ = True

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[Role] = mapped_column(role_enum, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    user: Mapped[User] = relationship(lazy="joined")
    tenant: Mapped[Tenant] = relationship(lazy="joined")


class Invitation(UUIDPk, TenantScoped, Timestamps, Base):
    __tablename__ = "invitations"
    __audited__ = True
    __audit_redact__ = frozenset({"token_hash"})

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[Role] = mapped_column(role_enum, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(TenantScoped, Base):
    """Append-only. The app DB role has INSERT and SELECT only (no UPDATE/DELETE)."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # create|update|delete|event
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(64))
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(300))
    request_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
