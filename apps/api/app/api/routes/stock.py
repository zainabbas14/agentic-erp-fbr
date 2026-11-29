import uuid
from collections.abc import Callable
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.api.routes._common import STOCK_WRITERS
from app.core.deps import Context, get_context, require_role
from app.models import MovementKind, Product, StockLevel, StockMovement, Warehouse
from app.schemas import (
    MovementOut,
    Page,
    StockLevelOut,
    StockPostIn,
    TransferIn,
)
from app.services import stock

router = APIRouter(prefix="/stock", tags=["stock"])
writer = require_role(*STOCK_WRITERS)


def _batch(ctx: Context, batch_id: uuid.UUID) -> list[MovementOut]:
    return _movements(ctx, batch_id=batch_id, limit=1000).items


def _run[T](fn: Callable[[], T]) -> T:
    try:
        return fn()
    except stock.StockError as e:
        raise HTTPException(e.status, e.message) from None


@router.get("/levels", response_model=list[StockLevelOut])
def levels(
    ctx: Context = Depends(get_context),
    product_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    low_only: bool = False,
    include_zero: bool = False,
) -> list[StockLevelOut]:
    q = (
        select(StockLevel, Product, Warehouse)
        .join(Product, Product.id == StockLevel.product_id)
        .join(Warehouse, Warehouse.id == StockLevel.warehouse_id)
        .where(StockLevel.tenant_id == ctx.tenant.id, Product.deleted_at.is_(None))
    )
    if product_id:
        q = q.where(StockLevel.product_id == product_id)
    if warehouse_id:
        q = q.where(StockLevel.warehouse_id == warehouse_id)
    if not include_zero:
        q = q.where(StockLevel.qty > 0)
    out = []
    for lvl, p, w in ctx.db.execute(q.order_by(Product.sku, Warehouse.code)).all():
        low = p.reorder_level is not None and lvl.qty <= p.reorder_level
        if low_only and not low:
            continue
        out.append(
            StockLevelOut(
                product_id=p.id,
                sku=p.sku,
                name=p.name,
                uom=p.uom,
                warehouse_id=w.id,
                warehouse_code=w.code,
                qty=lvl.qty,
                avg_cost=lvl.avg_cost,
                value=(lvl.qty * lvl.avg_cost).quantize(Decimal("0.01"))
                if lvl.avg_cost is not None
                else None,
                reorder_level=p.reorder_level,
                low=low,
            )
        )
    return out


@router.get("/movements", response_model=Page[MovementOut])
def movements(
    ctx: Context = Depends(get_context),
    product_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    before: int | None = Query(default=None, description="Cursor: id of the last item seen"),
    limit: int = Query(default=50, ge=1, le=200),
) -> Page[MovementOut]:
    return _movements(
        ctx,
        product_id=product_id,
        warehouse_id=warehouse_id,
        batch_id=batch_id,
        before=before,
        limit=limit,
    )


def _movements(
    ctx: Context,
    *,
    product_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    before: int | None = None,
    limit: int = 50,
) -> Page[MovementOut]:
    q = (
        select(StockMovement, Product.sku, Product.name, Warehouse.code)
        .join(Product, Product.id == StockMovement.product_id)
        .join(Warehouse, Warehouse.id == StockMovement.warehouse_id)
        .where(StockMovement.tenant_id == ctx.tenant.id)
    )
    if product_id:
        q = q.where(StockMovement.product_id == product_id)
    if warehouse_id:
        q = q.where(StockMovement.warehouse_id == warehouse_id)
    if batch_id:
        q = q.where(StockMovement.batch_id == batch_id)
    if before:
        q = q.where(StockMovement.id < before)
    rows = ctx.db.execute(q.order_by(StockMovement.id.desc()).limit(limit + 1)).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = [
        MovementOut(
            id=m.id,
            batch_id=m.batch_id,
            product_id=m.product_id,
            sku=sku,
            product_name=name,
            warehouse_id=m.warehouse_id,
            warehouse_code=code,
            kind=m.kind,
            qty=m.qty,
            unit_cost=m.unit_cost,
            reference_type=m.reference_type,
            reference_id=m.reference_id,
            note=m.note,
            created_by=m.created_by,
            created_at=m.created_at,
        )
        for m, sku, name, code in rows
    ]
    return Page[MovementOut](items=items, next_cursor=items[-1].id if has_more and items else None)


@router.post("/movements", response_model=list[MovementOut], status_code=status.HTTP_201_CREATED)
def post_movements(body: StockPostIn, ctx: Context = Depends(writer)) -> list[MovementOut]:
    """Opening stock, receipts, issues and adjustments. Quantities are positive for
    opening/receipt/issue (the kind sets the direction) and signed for adjustments."""
    sign = -1 if body.kind == "issue" else 1

    def go() -> uuid.UUID:
        wid = body.warehouse_id or stock.default_warehouse(ctx.db, ctx.tenant.id).id
        return stock.post(
            ctx.db,
            tenant_id=ctx.tenant.id,
            user_id=ctx.user.id,
            kind=MovementKind(body.kind),
            warehouse_id=wid,
            lines=[stock.Line(ln.product_id, ln.qty * sign, ln.unit_cost) for ln in body.lines],
            note=body.note,
            reference_type=body.reference_type,
            reference_id=body.reference_id,
        )

    batch_id = _run(go)
    ctx.db.commit()
    return _batch(ctx, batch_id)


@router.post("/transfers", response_model=list[MovementOut], status_code=status.HTTP_201_CREATED)
def post_transfer(body: TransferIn, ctx: Context = Depends(writer)) -> list[MovementOut]:
    batch_id = _run(
        lambda: stock.transfer(
            ctx.db,
            tenant_id=ctx.tenant.id,
            user_id=ctx.user.id,
            from_warehouse_id=body.from_warehouse_id,
            to_warehouse_id=body.to_warehouse_id,
            lines=[stock.Line(ln.product_id, ln.qty) for ln in body.lines],
            note=body.note,
        )
    )
    ctx.db.commit()
    return _batch(ctx, batch_id)
