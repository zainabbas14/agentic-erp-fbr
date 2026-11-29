import uuid
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

PREFIX = {
    "quotation": "QT",
    "sales_order": "SO",
    "sales_invoice": "INV",
    "credit_note": "CN",
    "purchase_order": "PO",
    "goods_receipt": "GRN",
    "purchase_bill": "BILL",
    "receipt": "RCPT",
    "payment": "PAY",
}

_NEXT = text("""
    INSERT INTO document_sequences (tenant_id, series, next_number) VALUES (:t, :s, 2)
    ON CONFLICT (tenant_id, series) DO UPDATE SET next_number = document_sequences.next_number + 1
    RETURNING next_number - 1
""")


def fiscal_year(d: date) -> str:
    """Pakistan's fiscal year runs July-June: 2026-11-29 is FY 2026-27 -> '2627'."""
    start = d.year if d.month >= 7 else d.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


def next_number(db: Session, tenant_id: uuid.UUID, kind: str, on: date) -> str:
    """Gap-free per business, per document kind, per fiscal year: INV-2627-000001.
    The counter row stays locked until commit, so concurrent postings queue rather than
    collide, and a rolled-back posting gives its number back."""
    series = f"{kind}:{fiscal_year(on)}"
    n = db.execute(_NEXT, {"t": tenant_id, "s": series}).scalar_one()
    return f"{PREFIX[kind]}-{fiscal_year(on)}-{n:06d}"
