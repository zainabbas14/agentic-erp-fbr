import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select

from app.core.db import set_context
from app.core.deps import Context, deny_in_demo, get_context, require_role
from app.models import Membership, Role, Tenant, Warehouse
from app.schemas import (
    MeOut,
    MyTenantOut,
    TenantCreateIn,
    TenantOut,
    TenantUpdateIn,
    TokenOut,
    UserOut,
)
from app.services.auth import issue_tokens

router = APIRouter(tags=["tenants"])


@router.get("/me", response_model=MeOut)
def me(ctx: Context = Depends(get_context)) -> MeOut:
    # RLS lets a user see their own memberships across all businesses (for the switcher).
    rows = ctx.db.scalars(
        select(Membership)
        .where(Membership.user_id == ctx.user.id, Membership.is_active.is_(True))
        .order_by(Membership.created_at)
    ).all()
    return MeOut(
        user=UserOut.model_validate(ctx.user),
        tenant=TenantOut.model_validate(ctx.tenant),
        role=ctx.role,
        tenants=[
            MyTenantOut(tenant=TenantOut.model_validate(m.tenant), role=m.role)
            for m in rows
            if m.tenant.deleted_at is None
        ],
    )


@router.post("/tenants", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def create_tenant(
    body: TenantCreateIn, response: Response, ctx: Context = Depends(get_context)
) -> TokenOut:
    """Create another business owned by the caller, and switch into it."""
    deny_in_demo(ctx, "Creating another business")
    tenant_id = uuid.uuid4()
    set_context(ctx.db, tenant_id=tenant_id)
    ctx.db.add(Tenant(id=tenant_id, **body.model_dump()))
    ctx.db.flush()
    ctx.db.add(Membership(tenant_id=tenant_id, user_id=ctx.user.id, role=Role.owner))
    ctx.db.add(Warehouse(tenant_id=tenant_id, code="MAIN", name="Main warehouse", is_default=True))
    ctx.db.commit()
    return issue_tokens(response, ctx.user, tenant_id, Role.owner)


@router.patch("/tenants/current", response_model=TenantOut)
def update_current_tenant(
    body: TenantUpdateIn, ctx: Context = Depends(require_role(Role.owner))
) -> TenantOut:
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is None and k in ("name", "further_tax_rate"):
            continue  # required settings can't be blanked
        setattr(ctx.tenant, k, v)
    ctx.db.commit()
    return TenantOut.model_validate(ctx.tenant)
