import csv
import io
import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DocStatus, DocType, Document, LedgerEntry, Party
from app.schemas import AgingRow, StatementEntry, StatementOut, TaxRegisterOut, TaxRegisterRow
from app.services.documents import DocError

ZERO = Decimal(0)


def statement(
    db: Session,
    tenant_id: uuid.UUID,
    party_id: uuid.UUID,
    date_from: date | None,
    date_to: date | None,
) -> StatementOut:
    party = db.scalar(select(Party).where(Party.id == party_id, Party.tenant_id == tenant_id))
    if party is None:
        raise DocError("Customer/supplier not found", 404)
    base = select(LedgerEntry).where(
        LedgerEntry.tenant_id == tenant_id, LedgerEntry.party_id == party_id
    )
    opening = ZERO
    if date_from:
        opening = Decimal(
            db.scalar(
                select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                    LedgerEntry.tenant_id == tenant_id,
                    LedgerEntry.party_id == party_id,
                    LedgerEntry.entry_date < date_from,
                )
            )
            or 0
        )
        base = base.where(LedgerEntry.entry_date >= date_from)
    if date_to:
        base = base.where(LedgerEntry.entry_date <= date_to)
    balance = opening
    entries: list[StatementEntry] = []
    for e in db.scalars(base.order_by(LedgerEntry.entry_date, LedgerEntry.id)):
        balance += e.amount
        entries.append(
            StatementEntry(
                entry_date=e.entry_date,
                kind=e.kind,
                number=e.number,
                source_id=e.source_id,
                debit=e.amount if e.amount > 0 else ZERO,
                credit=-e.amount if e.amount < 0 else ZERO,
                balance=balance,
            )
        )
    return StatementOut(
        party_id=party.id,
        party_code=party.code,
        party_name=party.name,
        date_from=date_from,
        date_to=date_to,
        opening_balance=opening,
        entries=entries,
        closing_balance=balance,
    )


def aging(
    db: Session, tenant_id: uuid.UUID, kind: Literal["receivable", "payable"], as_of: date
) -> list[AgingRow]:
    """Open invoices (receivable) or bills (payable) bucketed by days past due."""
    doc_type = DocType.sales_invoice if kind == "receivable" else DocType.purchase_bill
    docs = db.execute(
        select(Document, Party)
        .join(Party, Party.id == Document.party_id)
        .where(
            Document.tenant_id == tenant_id,
            Document.doc_type == doc_type,
            Document.status == DocStatus.posted,
            Document.total > Document.amount_settled,
        )
    ).all()
    rows: dict[uuid.UUID, AgingRow] = {}
    for d, p in docs:
        row = rows.setdefault(
            p.id,
            AgingRow(
                party_id=p.id,
                code=p.code,
                name=p.name,
                current=ZERO,
                d1_30=ZERO,
                d31_60=ZERO,
                d61_90=ZERO,
                d90_plus=ZERO,
                total=ZERO,
            ),
        )
        due = d.total - d.amount_settled
        late = (as_of - (d.due_date or d.doc_date)).days
        bucket = (
            "current"
            if late <= 0
            else "d1_30"
            if late <= 30
            else "d31_60"
            if late <= 60
            else "d61_90"
            if late <= 90
            else "d90_plus"
        )
        setattr(row, bucket, getattr(row, bucket) + due)
        row.total += due
    return sorted(rows.values(), key=lambda r: r.total, reverse=True)


def tax_register(
    db: Session,
    tenant_id: uuid.UUID,
    kind: Literal["output", "input"],
    date_from: date,
    date_to: date,
) -> TaxRegisterOut:
    """Output tax: sales invoices less credit notes. Input tax: purchase bills."""
    types = (
        [DocType.sales_invoice, DocType.credit_note]
        if kind == "output"
        else [DocType.purchase_bill]
    )
    docs = db.scalars(
        select(Document)
        .where(
            Document.tenant_id == tenant_id,
            Document.doc_type.in_(types),
            Document.status.in_([DocStatus.posted, DocStatus.closed]),
            Document.doc_date >= date_from,
            Document.doc_date <= date_to,
        )
        .order_by(Document.doc_date, Document.posted_at)
    )
    rows: list[TaxRegisterRow] = []
    for d in docs:
        s = -1 if d.doc_type == DocType.credit_note else 1
        rows.append(
            TaxRegisterRow(
                doc_date=d.doc_date,
                number=d.number or "",
                doc_type=d.doc_type,
                party_name=d.party_name or "",
                registration_type=d.party_registration_type,
                ntn_or_cnic=d.party_ntn or d.party_cnic,
                strn=d.party_strn,
                value_excl_tax=d.subtotal * s,
                sales_tax=d.sales_tax_total * s,
                further_tax=d.further_tax_total * s,
                total=d.total * s,
            )
        )
    return TaxRegisterOut(
        kind=kind,
        date_from=date_from,
        date_to=date_to,
        rows=rows,
        value_excl_tax=sum((r.value_excl_tax for r in rows), ZERO),
        sales_tax=sum((r.sales_tax for r in rows), ZERO),
        further_tax=sum((r.further_tax for r in rows), ZERO),
        total=sum((r.total for r in rows), ZERO),
    )


def tax_register_csv(reg: TaxRegisterOut) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "Date",
            "Number",
            "Type",
            "Party",
            "Registration",
            "NTN/CNIC",
            "STRN",
            "Value excl. tax",
            "Sales tax",
            "Further tax",
            "Total",
        ]
    )
    for r in reg.rows:
        w.writerow(
            [
                r.doc_date.isoformat(),
                r.number,
                r.doc_type.value,
                r.party_name,
                r.registration_type or "",
                r.ntn_or_cnic or "",
                r.strn or "",
                r.value_excl_tax,
                r.sales_tax,
                r.further_tax,
                r.total,
            ]
        )
    w.writerow(
        [
            "",
            "",
            "",
            "TOTAL",
            "",
            "",
            "",
            reg.value_excl_tax,
            reg.sales_tax,
            reg.further_tax,
            reg.total,
        ]
    )
    return buf.getvalue()
