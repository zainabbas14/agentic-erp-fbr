"""Ask your data: natural-language questions answered through a fixed set of read-only tools.

The model never writes SQL and never sees other businesses' data. It can only call the
tools below, each of which runs through the normal tenant-scoped (RLS) session, and the
answer comes back with the trace of tool calls that produced it.
"""

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.ai.llm import LLM, LLMError, Msg, Tool
from app.models import DocStatus, DocType, Document, FbrStatus, Product, StockLevel, Tenant
from app.services import reports

MAX_STEPS = 5


def _d(x: Any) -> str:
    return f"{Decimal(x):,.2f}"


def _date(s: Any, default: date) -> date:
    try:
        return date.fromisoformat(str(s))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- tools


def sales_summary(db: Session, tenant: Tenant, args: dict[str, Any]) -> dict[str, Any]:
    today = date.today()
    start = _date(args.get("from"), today.replace(day=1))
    end = _date(args.get("to"), today)
    base = select(Document).where(
        Document.tenant_id == tenant.id,
        Document.doc_type == DocType.sales_invoice,
        Document.status == DocStatus.posted,
        Document.doc_date >= start,
        Document.doc_date <= end,
    )
    docs = list(db.scalars(base))
    by_party: dict[str, Decimal] = {}
    for d in docs:
        by_party[d.party_name or "?"] = by_party.get(d.party_name or "?", Decimal(0)) + d.total
    top = sorted(by_party.items(), key=lambda kv: kv[1], reverse=True)[:5]
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "invoices": len(docs),
        "sales_excl_tax": _d(sum((d.subtotal for d in docs), Decimal(0))),
        "sales_tax": _d(sum((d.sales_tax_total + d.further_tax_total for d in docs), Decimal(0))),
        "total_invoiced": _d(sum((d.total for d in docs), Decimal(0))),
        "top_customers": [{"name": n, "total": _d(t)} for n, t in top],
    }


def outstanding(db: Session, tenant: Tenant, args: dict[str, Any]) -> dict[str, Any]:
    kind: Literal["receivable", "payable"] = (
        "payable" if args.get("kind") == "payable" else "receivable"
    )
    min_days = int(args.get("min_days_overdue") or 0)
    rows = reports.aging(db, tenant.id, kind, date.today())
    out = []
    for r in rows:
        overdue = {"1-30": r.d1_30, "31-60": r.d31_60, "61-90": r.d61_90, "90+": r.d90_plus}
        # Bucket lower bounds: 1, 31, 61, 91. Keep a party if any money is in a bucket that
        # is entirely past the threshold ("more than 30 days" = the 31-60 bucket onwards).
        lower = {"1-30": 1, "31-60": 31, "61-90": 61, "90+": 91}
        past = sum((v for k, v in overdue.items() if lower[k] > min_days), Decimal(0))
        if min_days and past == 0:
            continue
        out.append(
            {
                "party": r.name,
                "total": _d(r.total),
                "not_due": _d(r.current),
                **{f"overdue_{k}": _d(v) for k, v in overdue.items() if v},
            }
        )
    return {
        "kind": kind,
        "min_days_overdue": min_days,
        "parties": out[:20],
        "grand_total": _d(sum((Decimal(p["total"].replace(",", "")) for p in out), Decimal(0))),
    }


def find_documents(db: Session, tenant: Tenant, args: dict[str, Any]) -> dict[str, Any]:
    q = select(Document).where(Document.tenant_id == tenant.id)
    if args.get("type") in {t.value for t in DocType}:
        q = q.where(Document.doc_type == DocType(args["type"]))
    if args.get("status") in {s.value for s in DocStatus}:
        q = q.where(Document.status == DocStatus(args["status"]))
    if args.get("party"):
        q = q.where(Document.party_name.ilike(f"%{args['party']}%"))
    if args.get("min_total") is not None:
        q = q.where(Document.total >= Decimal(str(args["min_total"])))
    if args.get("from"):
        q = q.where(Document.doc_date >= _date(args["from"], date.min))
    if args.get("to"):
        q = q.where(Document.doc_date <= _date(args["to"], date.max))
    if args.get("unpaid_only"):
        q = q.where(Document.status == DocStatus.posted, Document.total > Document.amount_settled)
    rows = db.scalars(q.order_by(Document.doc_date.desc()).limit(20))
    return {
        "documents": [
            {
                "number": d.number or "draft",
                "type": d.doc_type.value,
                "status": d.status.value,
                "party": d.party_name,
                "date": d.doc_date.isoformat(),
                "total": _d(d.total),
                "outstanding": _d(d.total - d.amount_settled)
                if d.status == DocStatus.posted
                else None,
            }
            for d in rows
        ]
    }


def stock_levels(db: Session, tenant: Tenant, args: dict[str, Any]) -> dict[str, Any]:
    q = (
        select(Product, func.coalesce(func.sum(StockLevel.qty), 0))
        .outerjoin(StockLevel, StockLevel.product_id == Product.id)
        .where(
            Product.tenant_id == tenant.id,
            Product.deleted_at.is_(None),
            Product.track_inventory.is_(True),
        )
        .group_by(Product.id)
        .order_by(Product.sku)
    )
    if args.get("product"):
        like = f"%{args['product']}%"
        q = q.where(or_(Product.name.ilike(like), Product.sku.ilike(like)))
    rows = []
    for p, qty in db.execute(q).all():
        low = p.reorder_level is not None and Decimal(qty) <= p.reorder_level
        if args.get("low_only") and not low:
            continue
        rows.append(
            {
                "sku": p.sku,
                "name": p.name,
                "on_hand": f"{Decimal(qty).normalize():f}",
                "unit": p.uom,
                "reorder_level": None
                if p.reorder_level is None
                else f"{p.reorder_level.normalize():f}",
                "low": low,
            }
        )
    return {"products": rows[:30]}


def fbr_status(db: Session, tenant: Tenant, args: dict[str, Any]) -> dict[str, Any]:
    rows = db.execute(
        select(Document.fbr_status, func.count())
        .where(Document.tenant_id == tenant.id, Document.fbr_status.is_not(None))
        .group_by(Document.fbr_status)
    ).all()
    counts = {s.value: 0 for s in FbrStatus}
    counts.update({s.value: n for s, n in rows if s is not None})
    problems = db.scalars(
        select(Document)
        .where(
            Document.tenant_id == tenant.id,
            Document.fbr_status.in_([FbrStatus.rejected, FbrStatus.failed]),
        )
        .limit(10)
    )
    return {
        "fbr_enabled": tenant.fbr_enabled,
        "counts": counts,
        "needs_attention": [
            {"number": d.number, "status": d.fbr_status.value if d.fbr_status else None}
            for d in problems
        ],
    }


TOOLS: dict[str, tuple[Tool, Any]] = {
    "sales_summary": (
        Tool(
            "sales_summary",
            "Posted sales for a date range: totals, tax, count, top customers. Defaults to this month.",
            {
                "type": "object",
                "properties": {
                    "from": {"type": "string", "description": "YYYY-MM-DD"},
                    "to": {"type": "string", "description": "YYYY-MM-DD"},
                },
            },
        ),
        sales_summary,
    ),
    "outstanding": (
        Tool(
            "outstanding",
            "Who owes money (receivable) or whom we owe (payable), bucketed by days overdue.",
            {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["receivable", "payable"]},
                    "min_days_overdue": {"type": "integer", "minimum": 0},
                },
            },
        ),
        outstanding,
    ),
    "find_documents": (
        Tool(
            "find_documents",
            "Search quotations, orders, invoices, credit notes, POs, receipts and bills. Up to 20 results.",
            {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": [t.value for t in DocType]},
                    "status": {"type": "string", "enum": [s.value for s in DocStatus]},
                    "party": {
                        "type": "string",
                        "description": "part of the customer/supplier name",
                    },
                    "min_total": {"type": "number"},
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "unpaid_only": {"type": "boolean"},
                },
            },
        ),
        find_documents,
    ),
    "stock_levels": (
        Tool(
            "stock_levels",
            "Stock on hand per product, optionally only items at or below their reorder level.",
            {
                "type": "object",
                "properties": {"product": {"type": "string"}, "low_only": {"type": "boolean"}},
            },
        ),
        stock_levels,
    ),
    "fbr_status": (
        Tool(
            "fbr_status",
            "How many invoices FBR accepted, rejected, failed or is still sending.",
            {"type": "object", "properties": {}},
        ),
        fbr_status,
    ),
}


@dataclass
class Answer:
    answer: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    provider: str = "heuristic"
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


def _call(db: Session, tenant: Tenant, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name not in TOOLS:
        return {"error": f"unknown tool {name}"}
    try:
        result: dict[str, Any] = TOOLS[name][1](db, tenant, args or {})
        return result
    except Exception as e:  # a bad argument shouldn't crash the conversation
        return {"error": f"{e.__class__.__name__}: {e}"}


SYSTEM = """You answer questions about this business's ERP data. Today is {today}.
Use the tools to look things up; never guess figures. Amounts are in PKR. Answer in the
language of the question (English or Roman Urdu), in a few short sentences or a short
list, quoting figures exactly as the tools return them. If the tools can't answer, say so."""


def with_llm(llm: LLM, db: Session, tenant: Tenant, question: str) -> Answer:
    msgs: list[Msg] = [Msg("user", question)]
    ans = Answer("", provider=llm.provider)
    tools = [t for t, _ in TOOLS.values()]
    for _ in range(MAX_STEPS):
        resp = llm.complete(
            SYSTEM.format(today=date.today().isoformat()), msgs, tools=tools, max_tokens=700
        )
        ans.latency_ms += resp.latency_ms
        ans.input_tokens += resp.input_tokens or 0
        ans.output_tokens += resp.output_tokens or 0
        if not resp.tool_calls:
            ans.answer = resp.text.strip()
            return ans
        msgs.append(Msg("assistant", resp.text, tool_calls=resp.tool_calls))
        for tc in resp.tool_calls:
            result = _call(db, tenant, tc.name, tc.arguments)
            ans.steps.append({"tool": tc.name, "arguments": tc.arguments, "result": result})
            msgs.append(Msg("tool", json.dumps(result, default=str)[:6000], tool_call_id=tc.id))
    ans.answer = "I couldn't finish within the step limit; here's what I found so far."
    return ans


def heuristic(db: Session, tenant: Tenant, question: str) -> Answer:
    """Keyword routing to one tool, with a templated answer. Good for the demo and CI."""
    started = time.monotonic()
    q = question.lower()
    days = re.search(r"(\d+)\s*(din|days?)", q)
    if any(w in q for w in ("fbr", "pral", "rejected")):
        name, args = "fbr_status", {}
    elif (
        any(
            w in q
            for w in (
                "owe us",
                "owes us",
                "owing",
                "receivable",
                "udhaar",
                "udhar",
                "outstanding",
                "overdue",
                "baqi",
                "baaki",
                "dena hai",
            )
        )
        and "we owe" not in q
    ):
        name, args = (
            "outstanding",
            {"kind": "receivable", "min_days_overdue": int(days.group(1)) if days else 0},
        )
    elif any(w in q for w in ("we owe", "payable", "suppliers", "supplier")):
        name, args = "outstanding", {"kind": "payable"}
    elif any(w in q for w in ("stock", "low", "reorder", "khatam", "maal")):
        name, args = (
            "stock_levels",
            {"low_only": any(w in q for w in ("low", "reorder", "khatam", "kam"))},
        )
    elif any(w in q for w in ("unpaid", "invoice", "bill", "order", "quotation")):
        name, args = "find_documents", {"type": "sales_invoice", "unpaid_only": "unpaid" in q}
    else:
        today = date.today()
        start = today - timedelta(days=int(days.group(1))) if days else today.replace(day=1)
        name, args = "sales_summary", {"from": start.isoformat(), "to": today.isoformat()}
    r = _call(db, tenant, name, args)
    ans = Answer(_template(name, r), [{"tool": name, "arguments": args, "result": r}], "heuristic")
    ans.latency_ms = int((time.monotonic() - started) * 1000)
    return ans


def _template(name: str, r: dict[str, Any]) -> str:
    if "error" in r:
        return f"I couldn't look that up: {r['error']}"
    if name == "sales_summary":
        top = ", ".join(f"{c['name']} (Rs {c['total']})" for c in r["top_customers"]) or "none"
        return (
            f"From {r['from']} to {r['to']}: {r['invoices']} invoices, Rs {r['total_invoiced']} including "
            f"Rs {r['sales_tax']} tax. Top customers: {top}."
        )
    if name == "outstanding":
        who = "Customers owe you" if r["kind"] == "receivable" else "You owe suppliers"
        if not r["parties"]:
            return f"{who} nothing" + (
                f" more than {r['min_days_overdue']} days overdue."
                if r["min_days_overdue"]
                else "."
            )
        lines = "\n".join(f"• {p['party']}: Rs {p['total']}" for p in r["parties"][:10])
        return f"{who} Rs {r['grand_total']} in total:\n{lines}"
    if name == "stock_levels":
        if not r["products"]:
            return "No matching products."
        return "\n".join(
            f"• {p['sku']} {p['name']}: {p['on_hand']} {p['unit']}" + (" (low)" if p["low"] else "")
            for p in r["products"][:15]
        )
    if name == "fbr_status":
        c = r["counts"]
        att = ", ".join(f"{d['number']} ({d['status']})" for d in r["needs_attention"]) or "none"
        return (
            f"FBR: {c['accepted']} accepted, {c['pending']} sending, {c['rejected']} rejected, "
            f"{c['failed']} failed. Needs attention: {att}."
        )
    docs = r["documents"]
    if not docs:
        return "No matching documents."
    return "\n".join(
        f"• {d['number']} {d['party']} {d['date']}: Rs {d['total']}"
        + (f", outstanding Rs {d['outstanding']}" if d["outstanding"] else "")
        for d in docs[:10]
    )


def ask(llm: LLM | None, db: Session, tenant: Tenant, question: str) -> Answer:
    if llm is None:
        return heuristic(db, tenant, question)
    try:
        return with_llm(llm, db, tenant, question)
    except LLMError as e:
        ans = heuristic(db, tenant, question)
        ans.answer = (
            f"(Model unavailable: {e}. Answered with the rule-based fallback.)\n" + ans.answer
        )
        return ans
