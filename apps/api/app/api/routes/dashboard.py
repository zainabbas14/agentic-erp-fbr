"""One call for the Overview page: the numbers an owner checks every morning."""

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import and_, case, func, select

from app.core.deps import Context, get_context
from app.models import (
    Conversation,
    DocStatus,
    DocType,
    Document,
    FbrStatus,
    Product,
    StockLevel,
    Suggestion,
    SuggestionStatus,
)

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

TREND_DAYS = 30


class DayPoint(BaseModel):
    day: date
    sales: Decimal
    invoices: int


class LowStockRow(BaseModel):
    product_id: str
    sku: str
    name: str
    on_hand: Decimal
    reorder_level: Decimal


class TopCustomer(BaseModel):
    name: str
    sales: Decimal


class SummaryOut(BaseModel):
    sales_this_month: Decimal
    # Same days of last month (1st to today's day), so mid-month comparisons are fair.
    sales_last_month_to_date: Decimal
    invoices_this_month: int
    receivables: Decimal
    overdue: Decimal
    overdue_count: int
    payables: Decimal
    open_orders: int
    low_stock: list[LowStockRow]
    fbr: dict[str, int]
    whatsapp_open_suggestions: int
    whatsapp_unread: int
    trend: list[DayPoint]
    top_customers: list[TopCustomer]


def _month_start(d: date) -> date:
    return d.replace(day=1)


@router.get("/summary", response_model=SummaryOut)
def summary(ctx: Context = Depends(get_context)) -> SummaryOut:
    db, tid = ctx.db, ctx.tenant.id
    today = date.today()
    this_month = _month_start(today)
    last_month = _month_start(this_month - timedelta(days=1))
    last_month_cutoff = min(last_month + timedelta(days=today.day), this_month)

    posted_sales = and_(
        Document.tenant_id == tid,
        Document.doc_type == DocType.sales_invoice,
        Document.status == DocStatus.posted,
    )
    # Net of credit notes would need a second pass; invoices are what owners track daily.
    this_m, last_m, n_this = db.execute(
        select(
            func.coalesce(func.sum(case((Document.doc_date >= this_month, Document.total))), 0),
            func.coalesce(
                func.sum(
                    case(
                        (
                            and_(
                                Document.doc_date >= last_month,
                                Document.doc_date < last_month_cutoff,
                            ),
                            Document.total,
                        )
                    )
                ),
                0,
            ),
            func.count().filter(Document.doc_date >= this_month),
        ).where(posted_sales)
    ).one()

    open_balance = Document.total - Document.amount_settled
    receivables, overdue, overdue_n = db.execute(
        select(
            func.coalesce(func.sum(open_balance), 0),
            func.coalesce(func.sum(case((Document.due_date < today, open_balance))), 0),
            func.count().filter(Document.due_date < today),
        ).where(posted_sales, Document.total > Document.amount_settled)
    ).one()
    payables = db.scalar(
        select(func.coalesce(func.sum(open_balance), 0)).where(
            Document.tenant_id == tid,
            Document.doc_type == DocType.purchase_bill,
            Document.status == DocStatus.posted,
        )
    )
    open_orders = db.scalar(
        select(func.count()).where(
            Document.tenant_id == tid,
            Document.doc_type == DocType.sales_order,
            Document.status.in_([DocStatus.open, DocStatus.partial]),
        )
    )

    on_hand = (
        select(StockLevel.product_id, func.sum(StockLevel.qty).label("qty"))
        .where(StockLevel.tenant_id == tid)
        .group_by(StockLevel.product_id)
        .subquery()
    )
    qty = func.coalesce(on_hand.c.qty, 0)
    low = db.execute(
        select(Product.id, Product.sku, Product.name, qty, Product.reorder_level)
        .outerjoin(on_hand, on_hand.c.product_id == Product.id)
        .where(
            Product.tenant_id == tid,
            Product.deleted_at.is_(None),
            Product.is_active.is_(True),
            Product.track_inventory.is_(True),
            Product.reorder_level.is_not(None),
            qty <= Product.reorder_level,
        )
        .order_by((qty / func.nullif(Product.reorder_level, 0)).asc().nulls_first(), Product.sku)
        .limit(8)
    ).all()

    fbr = {s.value: 0 for s in FbrStatus}
    for status_, n in db.execute(
        select(Document.fbr_status, func.count())
        .where(Document.tenant_id == tid, Document.fbr_status.is_not(None))
        .group_by(Document.fbr_status)
    ).all():
        if status_ is not None:
            fbr[status_.value] = n

    open_sugg = db.scalar(
        select(func.count()).where(
            Suggestion.tenant_id == tid, Suggestion.status == SuggestionStatus.open
        )
    )
    unread = db.scalar(
        select(func.coalesce(func.sum(Conversation.unread), 0)).where(Conversation.tenant_id == tid)
    )

    start = today - timedelta(days=TREND_DAYS - 1)
    by_day = {
        d: (total, n)
        for d, total, n in db.execute(
            select(Document.doc_date, func.sum(Document.total), func.count())
            .where(posted_sales, Document.doc_date >= start, Document.doc_date <= today)
            .group_by(Document.doc_date)
        ).all()
    }
    trend = [
        DayPoint(
            day=start + timedelta(days=i),
            sales=by_day.get(start + timedelta(days=i), (Decimal(0), 0))[0],
            invoices=by_day.get(start + timedelta(days=i), (Decimal(0), 0))[1],
        )
        for i in range(TREND_DAYS)
    ]

    top = db.execute(
        select(Document.party_name, func.sum(Document.total).label("s"))
        .where(posted_sales, Document.doc_date >= start)
        .group_by(Document.party_name)
        .order_by(func.sum(Document.total).desc())
        .limit(5)
    ).all()

    return SummaryOut(
        sales_this_month=Decimal(this_m),
        sales_last_month_to_date=Decimal(last_m),
        invoices_this_month=n_this,
        receivables=Decimal(receivables),
        overdue=Decimal(overdue),
        overdue_count=overdue_n,
        payables=Decimal(payables or 0),
        open_orders=open_orders or 0,
        low_stock=[
            LowStockRow(product_id=str(i), sku=s, name=n, on_hand=Decimal(q), reorder_level=r)
            for i, s, n, q, r in low
        ],
        fbr=fbr,
        whatsapp_open_suggestions=open_sugg or 0,
        whatsapp_unread=int(unread or 0),
        trend=trend,
        top_customers=[TopCustomer(name=n or "-", sales=s) for n, s in top],
    )
