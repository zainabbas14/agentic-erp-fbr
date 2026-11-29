"""Stock posting.

Every change to stock goes through `post()`, which in ONE transaction:
  1. updates the running balance in `stock_levels` with an atomic upsert, and
  2. appends the matching row to the `stock_movements` ledger.

Negative stock is prevented by a CHECK constraint on `stock_levels.qty`, not by a
read-then-write check in Python. Two concurrent issues for the last unit therefore can't
both succeed: Postgres serialises the row updates and the second violates the constraint.

Valuation uses a weighted average cost per product per warehouse. Outflows are recorded
at the current average, which is the cost-of-goods figure M2 will post to the ledger.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import MovementKind, Product, StockMovement, Warehouse

_UPSERT = text("""
    INSERT INTO stock_levels (tenant_id, product_id, warehouse_id, qty, avg_cost)
    VALUES (:tenant_id, :product_id, :warehouse_id, CAST(:qty AS numeric),
            CASE WHEN CAST(:qty AS numeric) > 0 THEN CAST(:cost AS numeric) END)
    ON CONFLICT (product_id, warehouse_id) DO UPDATE SET
        qty = stock_levels.qty + EXCLUDED.qty,
        avg_cost = CASE
            WHEN EXCLUDED.qty > 0 AND EXCLUDED.avg_cost IS NOT NULL THEN round(
                (stock_levels.qty * coalesce(stock_levels.avg_cost, EXCLUDED.avg_cost)
                 + EXCLUDED.qty * EXCLUDED.avg_cost) / (stock_levels.qty + EXCLUDED.qty), 4)
            ELSE stock_levels.avg_cost
        END,
        updated_at = now()
    RETURNING qty, avg_cost
""")


# Outflows can't use the upsert: Postgres checks the proposed INSERT row (negative qty)
# against the CHECK constraint before resolving the conflict. A plain UPDATE does the job,
# and "no row" simply means there was never any stock there.
_DECREMENT = text("""
    UPDATE stock_levels SET qty = qty + CAST(:qty AS numeric), updated_at = now()
    WHERE product_id = :product_id AND warehouse_id = :warehouse_id
    RETURNING qty, avg_cost
""")


class StockError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True)
class Line:
    product_id: uuid.UUID
    qty: Decimal  # signed
    unit_cost: Decimal | None = None


def default_warehouse(db: Session, tenant_id: uuid.UUID) -> Warehouse:
    wh = db.scalar(
        select(Warehouse).where(Warehouse.tenant_id == tenant_id, Warehouse.is_default.is_(True))
    )
    if wh is None:
        raise StockError("No default warehouse set up", 409)
    return wh


def _load(
    db: Session, tenant_id: uuid.UUID, product_ids: set[uuid.UUID], warehouse_ids: set[uuid.UUID]
) -> tuple[dict[uuid.UUID, Product], dict[uuid.UUID, Warehouse]]:
    products = {
        p.id: p
        for p in db.scalars(
            select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(product_ids))
        )
    }
    for pid in product_ids:
        p = products.get(pid)
        if p is None or p.deleted_at is not None:
            raise StockError(f"Product {pid} not found", 404)
        if not p.track_inventory:
            raise StockError(f"{p.sku} is not stock-tracked (e.g. a service)")
    warehouses = {
        w.id: w
        for w in db.scalars(
            select(Warehouse).where(
                Warehouse.tenant_id == tenant_id, Warehouse.id.in_(warehouse_ids)
            )
        )
    }
    for wid in warehouse_ids:
        w = warehouses.get(wid)
        if w is None:
            raise StockError(f"Warehouse {wid} not found", 404)
        if not w.is_active:
            raise StockError(f"Warehouse {w.code} is inactive")
    return products, warehouses


def post(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    kind: MovementKind,
    warehouse_id: uuid.UUID,
    lines: list[Line],
    note: str | None = None,
    reference_type: str | None = None,
    reference_id: str | None = None,
    batch_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Post lines to one warehouse. Caller commits. Returns the batch id."""
    products, warehouses = _load(db, tenant_id, {ln.product_id for ln in lines}, {warehouse_id})
    batch_id = batch_id or uuid.uuid4()
    # Lock rows in a stable order so two multi-line postings can't deadlock each other.
    for ln in sorted(lines, key=lambda x: str(x.product_id)):
        params = {
            "tenant_id": tenant_id,
            "product_id": ln.product_id,
            "warehouse_id": warehouse_id,
            "qty": ln.qty,
            "cost": ln.unit_cost,
        }
        short = StockError(
            f"Not enough stock of {products[ln.product_id].sku} in "
            f"{warehouses[warehouse_id].code} to remove {abs(ln.qty)}",
            409,
        )
        try:
            with db.begin_nested():
                level = db.execute(_UPSERT if ln.qty > 0 else _DECREMENT, params).first()
        except IntegrityError as e:
            if "non_negative" in str(e.orig):
                raise short from None
            raise
        if level is None:
            raise short
        # Outflows are valued at the average cost at the time they leave.
        cost = ln.unit_cost if ln.qty > 0 and ln.unit_cost is not None else level.avg_cost
        db.add(
            StockMovement(
                tenant_id=tenant_id,
                product_id=ln.product_id,
                warehouse_id=warehouse_id,
                kind=kind,
                qty=ln.qty,
                unit_cost=cost,
                batch_id=batch_id,
                reference_type=reference_type,
                reference_id=reference_id,
                note=note,
                created_by=user_id,
            )
        )
    db.flush()
    return batch_id


def transfer(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    from_warehouse_id: uuid.UUID,
    to_warehouse_id: uuid.UUID,
    lines: list[Line],
    note: str | None = None,
) -> uuid.UUID:
    """Move stock between warehouses; the destination receives it at the source's avg cost."""
    batch_id = uuid.uuid4()
    post(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        kind=MovementKind.transfer_out,
        warehouse_id=from_warehouse_id,
        lines=[Line(ln.product_id, -abs(ln.qty)) for ln in lines],
        note=note,
        batch_id=batch_id,
    )
    out_costs = {
        m.product_id: m.unit_cost
        for m in db.scalars(select(StockMovement).where(StockMovement.batch_id == batch_id))
    }
    post(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        kind=MovementKind.transfer_in,
        warehouse_id=to_warehouse_id,
        lines=[Line(ln.product_id, abs(ln.qty), out_costs.get(ln.product_id)) for ln in lines],
        note=note,
        batch_id=batch_id,
    )
    return batch_id
