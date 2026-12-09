"""Pre-posting risk checks for sales invoices: things that are legal but usually mistakes.

Deterministic on purpose: each finding cites the numbers behind it, so the person
deciding can verify it. FBR's hard rules live in services/fbr/preflight.py.
"""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DocStatus, DocType, Document, DocumentLine, Product, StockLevel


@dataclass
class Finding:
    level: str  # "warning" | "info"
    code: str
    message: str


def check(db: Session, doc: Document) -> list[Finding]:
    if doc.doc_type != DocType.sales_invoice:
        return []
    out: list[Finding] = []
    pids = [ln.product_id for ln in doc.lines]
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(pids)))}
    costs = dict(
        db.execute(
            select(StockLevel.product_id, func.max(StockLevel.avg_cost))
            .where(StockLevel.product_id.in_(pids))
            .group_by(StockLevel.product_id)
        ).all()
    )
    for ln in doc.lines:
        p = products.get(ln.product_id)
        if p is None:
            continue
        net = (ln.value_excl_tax / ln.qty) if ln.qty else Decimal(0)
        cost = costs.get(ln.product_id)
        if cost is not None and net < cost:
            out.append(
                Finding(
                    "warning",
                    "below_cost",
                    f"Line {ln.line_no} {p.sku}: selling at Rs {net:,.2f} net, below average cost Rs {cost:,.2f}",
                )
            )
        if ln.tax_rate != p.tax_rate:
            out.append(
                Finding(
                    "warning",
                    "tax_rate_changed",
                    f"Line {ln.line_no} {p.sku}: tax rate {ln.tax_rate}% differs from the product's {p.tax_rate}%",
                )
            )
        gross = ln.qty * ln.unit_price
        if gross and ln.discount / gross > Decimal("0.2"):
            out.append(
                Finding(
                    "warning",
                    "big_discount",
                    f"Line {ln.line_no} {p.sku}: {ln.discount / gross:.0%} discount",
                )
            )
        if ln.unit_price < p.sale_price * Decimal("0.8"):
            out.append(
                Finding(
                    "info",
                    "price_override",
                    f"Line {ln.line_no} {p.sku}: price Rs {ln.unit_price:,.2f} is over 20% below list Rs {p.sale_price:,.2f}",
                )
            )
        # Unusual quantity for this customer: more than 3x their largest previous order line.
        prev = db.scalar(
            select(func.max(DocumentLine.qty))
            .join(Document, Document.id == DocumentLine.document_id)
            .where(
                Document.party_id == doc.party_id,
                Document.doc_type == DocType.sales_invoice,
                Document.status == DocStatus.posted,
                DocumentLine.product_id == ln.product_id,
                Document.id != doc.id,
            )
        )
        if prev and ln.qty > prev * 3:
            out.append(
                Finding(
                    "info",
                    "unusual_quantity",
                    f"Line {ln.line_no} {p.sku}: {ln.qty.normalize():f} is over 3x this customer's largest previous order ({prev.normalize():f})",
                )
            )
    return out
