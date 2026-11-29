import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, update

from app.api.routes._common import MASTER_WRITERS, commit_unique
from app.core.deps import Context, get_context, require_role
from app.models import StockLevel, Warehouse
from app.schemas import WarehouseIn, WarehouseOut, WarehousePatch

router = APIRouter(prefix="/warehouses", tags=["warehouses"])
writer = require_role(*MASTER_WRITERS)


def _get(ctx: Context, warehouse_id: uuid.UUID) -> Warehouse:
    w = ctx.db.scalar(
        select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.tenant_id == ctx.tenant.id)
    )
    if w is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Warehouse not found")
    return w


def _make_default(ctx: Context, w: Warehouse) -> None:
    # Clear the old default first: a partial unique index allows only one per business.
    ctx.db.execute(
        update(Warehouse)
        .where(Warehouse.tenant_id == ctx.tenant.id, Warehouse.id != w.id)
        .values(is_default=False)
    )
    ctx.db.flush()
    w.is_default = True
    w.is_active = True


@router.get("", response_model=list[WarehouseOut])
def list_warehouses(ctx: Context = Depends(get_context)) -> list[Warehouse]:
    return list(
        ctx.db.scalars(
            select(Warehouse)
            .where(Warehouse.tenant_id == ctx.tenant.id)
            .order_by(Warehouse.is_default.desc(), Warehouse.code)
        )
    )


@router.post("", response_model=WarehouseOut, status_code=status.HTTP_201_CREATED)
def create_warehouse(body: WarehouseIn, ctx: Context = Depends(writer)) -> Warehouse:
    w = Warehouse(tenant_id=ctx.tenant.id, **body.model_dump(exclude={"is_default"}))
    ctx.db.add(w)
    ctx.db.flush()
    if body.is_default:
        _make_default(ctx, w)
    commit_unique(ctx.db, "warehouse code")
    return w


@router.patch("/{warehouse_id}", response_model=WarehouseOut)
def update_warehouse(
    warehouse_id: uuid.UUID, body: WarehousePatch, ctx: Context = Depends(writer)
) -> Warehouse:
    w = _get(ctx, warehouse_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("is_active") is False:
        if w.is_default:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Make another warehouse the default before deactivating this one",
            )
        held = ctx.db.scalar(
            select(func.coalesce(func.sum(StockLevel.qty), 0)).where(
                StockLevel.warehouse_id == w.id
            )
        )
        if Decimal(held or 0) > 0:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "This warehouse still holds stock. Transfer it out first."
            )
    if data.pop("is_default", None):
        _make_default(ctx, w)
    for k, val in data.items():
        setattr(w, k, val)
    ctx.db.commit()
    return w
