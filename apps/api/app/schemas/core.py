import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import Role

Password = Field(min_length=10, max_length=128)


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def _lower(v: str) -> str:
    return v.strip().lower()


class SignupIn(BaseModel):
    business_name: str = Field(min_length=2, max_length=200)
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str = Password

    _norm = field_validator("email")(_lower)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)
    tenant_id: uuid.UUID | None = None

    _norm = field_validator("email")(_lower)


class RefreshIn(BaseModel):
    refresh_token: str | None = None


class SwitchTenantIn(BaseModel):
    tenant_id: uuid.UUID


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    tenant_id: uuid.UUID
    role: Role


class TenantCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    ntn: str | None = Field(default=None, max_length=20)
    strn: str | None = Field(default=None, max_length=20)
    province: str | None = Field(default=None, max_length=50)


class TenantUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    ntn: str | None = Field(default=None, max_length=20)
    strn: str | None = Field(default=None, max_length=20)
    province: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=300)
    further_tax_rate: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)


class TenantOut(_Out):
    id: uuid.UUID
    name: str
    ntn: str | None
    strn: str | None
    province: str | None
    address: str | None = None
    further_tax_rate: Decimal = Decimal("4.00")
    is_demo: bool = False
    demo_expires_at: datetime | None = None


class UserOut(_Out):
    id: uuid.UUID
    email: str
    full_name: str


class MembershipOut(_Out):
    id: uuid.UUID
    role: Role
    is_active: bool
    user: UserOut
    created_at: datetime


class MyTenantOut(BaseModel):
    tenant: TenantOut
    role: Role


class MeOut(BaseModel):
    user: UserOut
    tenant: TenantOut
    role: Role
    tenants: list[MyTenantOut]


class InviteIn(BaseModel):
    email: EmailStr
    role: Role

    _norm = field_validator("email")(_lower)


class InviteOut(_Out):
    id: uuid.UUID
    email: str
    role: Role
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None


class InviteCreatedOut(InviteOut):
    # Shown once. Email delivery lands in M5; until then the owner shares this link.
    token: str
    invite_url: str


class AcceptInviteIn(BaseModel):
    token: str = Field(min_length=40, max_length=200)
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    password: str = Field(max_length=128)


class MembershipUpdateIn(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


class AuditLogOut(_Out):
    id: int
    actor_user_id: uuid.UUID | None
    action: str
    entity_type: str
    entity_id: str | None
    changes: dict[str, Any]
    ip: Any | None
    request_id: str | None
    created_at: datetime


class Page[T](BaseModel):
    items: list[T]
    next_cursor: int | None


__all__ = [
    "AcceptInviteIn",
    "AuditLogOut",
    "InviteCreatedOut",
    "InviteIn",
    "InviteOut",
    "LoginIn",
    "MeOut",
    "MembershipOut",
    "MembershipUpdateIn",
    "MyTenantOut",
    "Page",
    "RefreshIn",
    "SignupIn",
    "SwitchTenantIn",
    "TenantCreateIn",
    "TenantOut",
    "TenantUpdateIn",
    "TokenOut",
    "UserOut",
]
