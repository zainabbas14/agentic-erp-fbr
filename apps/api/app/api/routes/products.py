import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.routes._common import MASTER_WRITERS, commit_unique, merged
from app.core.deps import Context, get_context, require_role
from app.models import Product, StockLevel
from app.schemas import ImportResult, Listing, ProductIn, ProductOut, ProductPatch
from app.services import csv_import

router = APIRouter(prefix="/products", tags=["products"])
writer = require_role(*MASTER_WRITERS)

PRODUCT_BOOLS = {"track_inventory", "is_active"}


def _on_hand(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    if not ids:
        return {}
    rows = db.execute(
        select(StockLevel.product_id, func.sum(StockLevel.qty))
        .where(StockLevel.product_id.in_(ids))
        .group_by(StockLevel.product_id)
    ).all()
    return {pid: qty for pid, qty in rows}


def _out(p: Product, on_hand: Decimal | None) -> ProductOut:
    out = ProductOut.model_validate(p)
    out.on_hand = on_hand or Decimal(0)
    return out


def _get(ctx: Context, product_id: uuid.UUID) -> Product:
    p = ctx.db.scalar(
        select(Product).where(
            Product.id == product_id,
            Product.tenant_id == ctx.tenant.id,
            Product.deleted_at.is_(None),
        )
    )
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return p


@router.get("", response_model=Listing[ProductOut])
def list_products(
    ctx: Context = Depends(get_context),
    q: str | None = Query(default=None, max_length=100, description="Search SKU, name or HS code"),
    active: bool | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Listing[ProductOut]:
    base = select(Product).where(Product.tenant_id == ctx.tenant.id, Product.deleted_at.is_(None))
    if q:
        like = f"%{q.strip()}%"
        base = base.where(
            or_(Product.sku.ilike(like), Product.name.ilike(like), Product.hs_code.ilike(like))
        )
    if active is not None:
        base = base.where(Product.is_active.is_(active))
    total = ctx.db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(ctx.db.scalars(base.order_by(Product.sku).limit(limit).offset(offset)))
    stock = _on_hand(ctx.db, [p.id for p in rows])
    return Listing[ProductOut](items=[_out(p, stock.get(p.id)) for p in rows], total=total)


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(body: ProductIn, ctx: Context = Depends(writer)) -> ProductOut:
    p = Product(tenant_id=ctx.tenant.id, **body.model_dump())
    ctx.db.add(p)
    commit_unique(ctx.db, "SKU")
    ctx.db.refresh(p)
    return _out(p, None)


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: uuid.UUID, ctx: Context = Depends(get_context)) -> ProductOut:
    p = _get(ctx, product_id)
    return _out(p, _on_hand(ctx.db, [p.id]).get(p.id))


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(
    product_id: uuid.UUID, body: ProductPatch, ctx: Context = Depends(writer)
) -> ProductOut:
    p = _get(ctx, product_id)
    new = merged(ProductIn, ProductIn.model_validate(p, from_attributes=True), body)
    for k, val in new.model_dump().items():
        setattr(p, k, val)
    commit_unique(ctx.db, "SKU")
    ctx.db.refresh(p)
    return _out(p, _on_hand(ctx.db, [p.id]).get(p.id))


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(product_id: uuid.UUID, ctx: Context = Depends(writer)) -> None:
    p = _get(ctx, product_id)
    if _on_hand(ctx.db, [p.id]).get(p.id, Decimal(0)) > 0:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This product still has stock. Issue or adjust it to zero first.",
        )
    p.deleted_at = datetime.now(UTC)
    p.is_active = False
    ctx.db.commit()


@router.post("/import", response_model=ImportResult)
def import_products(
    file: UploadFile = File(...),
    dry_run: bool = Query(default=True),
    ctx: Context = Depends(writer),
) -> ImportResult:
    """CSV columns: sku, name, hs_code, uom, sale_type, tax_rate, sale_price, purchase_price,
    retail_price, track_inventory, reorder_level, description. Existing SKUs are updated."""
    try:
        rows = csv_import.parse(file.file.read())
    except csv_import.CsvError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    items, errors = csv_import.validate_rows(rows, ProductIn, key="sku", bool_fields=PRODUCT_BOOLS)
    if errors or dry_run:
        existing_skus = set(
            ctx.db.scalars(
                select(Product.sku).where(
                    Product.tenant_id == ctx.tenant.id, Product.sku.in_([i.sku for i in items])
                )
            )
        )
        upd = sum(1 for i in items if i.sku in existing_skus)
        return ImportResult(dry_run=True, created=len(items) - upd, updated=upd, errors=errors)

    existing = {
        p.sku: p
        for p in ctx.db.scalars(
            select(Product).where(
                Product.tenant_id == ctx.tenant.id, Product.sku.in_([i.sku for i in items])
            )
        )
    }
    created, updated = csv_import.apply(
        items,
        key="sku",
        existing=existing,
        create=lambda i: ctx.db.add(Product(tenant_id=ctx.tenant.id, **i.model_dump())),
    )
    commit_unique(ctx.db, "SKU")
    return ImportResult(dry_run=False, created=created, updated=updated, errors=[])
