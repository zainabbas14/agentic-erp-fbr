"""The WhatsApp order agent: one inbound message in, one suggestion out.

    message ─► identify customer ─► read intent & items (model or rules)
            ─► ERP prices, stock and tax ─► draft sales order (orders only)
            ─► reply draft in the customer's language ─► grounding check
            ─► Suggestion (open) ─► a person approves, edits or dismisses

The agent can draft, never commit: it creates only a *draft* sales order and an unsent
reply. Issuing the order and sending the reply happen when a person approves.
"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.ai import llm as llm_mod
from app.ai import nlp, orders, reply
from app.core.db import SessionLocal, set_context
from app.models import (
    AgentStatus,
    AiRun,
    Conversation,
    DocType,
    Message,
    Party,
    Product,
    StockLevel,
    Suggestion,
    SuggestionStatus,
    Tenant,
)
from app.schemas import DocumentUpdate, LineIn
from app.services import documents as docs

MAX_ATTEMPTS = 3
LEASE_SECONDS = 120


def _log(
    db: Session,
    tenant_id: uuid.UUID,
    purpose: str,
    provider: str,
    model: str,
    *,
    ok: bool,
    latency_ms: int,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    error: str | None = None,
    ref: str | None = None,
) -> None:
    db.add(
        AiRun(
            tenant_id=tenant_id,
            purpose=purpose,
            provider=provider,
            model=model,
            ok=ok,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            error=error,
            ref_id=ref,
        )
    )


def find_party(db: Session, tenant_id: uuid.UUID, wa_id: str) -> Party | None:
    e164 = "+" + wa_id.lstrip("+")
    return db.scalar(
        select(Party)
        .where(
            Party.tenant_id == tenant_id,
            Party.deleted_at.is_(None),
            or_(Party.whatsapp == e164, Party.phone == e164),
        )
        .order_by(Party.is_customer.desc())
        .limit(1)
    )


def catalog(db: Session, tenant_id: uuid.UUID) -> list[nlp.CatalogItem]:
    rows = db.scalars(
        select(Product)
        .where(
            Product.tenant_id == tenant_id,
            Product.deleted_at.is_(None),
            Product.is_active.is_(True),
        )
        .order_by(Product.sku)
        .limit(300)
    )
    return [nlp.CatalogItem(str(p.id), p.sku, p.name, p.uom) for p in rows]


def _available(db: Session, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    rows = db.execute(
        select(StockLevel.product_id, func.sum(StockLevel.qty))
        .where(StockLevel.product_id.in_(product_ids))
        .group_by(StockLevel.product_id)
    ).all()
    return {pid: Decimal(q) for pid, q in rows}


def run(db: Session, tenant: Tenant, msg: Message) -> Suggestion:
    conv = db.get(Conversation, msg.conversation_id)
    if conv is None:  # pragma: no cover - FK guarantees it
        raise LookupError("conversation missing")
    party = db.get(Party, conv.party_id) if conv.party_id else find_party(db, tenant.id, conv.wa_id)
    if party is not None and conv.party_id is None:
        conv.party_id = party.id

    notes: list[str] = []
    try:
        model = llm_mod.get_llm()
    except llm_mod.LLMError as e:
        model = None
        notes.append(f"LLM not configured correctly ({e}); used the rule-based reader")
    provider, model_name = llm_mod.describe() if model else ("heuristic", "rules-v1")

    ex = orders.extract(model, msg.body, catalog(db, tenant.id))
    notes += ex.notes
    _log(
        db,
        tenant.id,
        "extract",
        ex.provider,
        model_name if ex.provider != "heuristic" else "rules-v1",
        ok=not any("failed" in n for n in ex.notes),
        latency_ms=ex.latency_ms,
        input_tokens=ex.input_tokens,
        output_tokens=ex.output_tokens,
        ref=str(msg.id),
    )

    pids = [uuid.UUID(i.product_id) for i in ex.items if i.product_id]
    products = (
        {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(pids)))} if pids else {}
    )
    stock = _available(db, pids) if pids else {}
    lines = [
        reply.Line(
            name=p.name,
            qty=Decimal(str(i.qty)),
            uom=p.uom,
            unit_price=p.sale_price,
            available=stock.get(p.id, Decimal(0)) if p.track_inventory else None,
        )
        for i in ex.items
        if i.product_id and (p := products.get(uuid.UUID(i.product_id))) is not None
    ]

    document_id: uuid.UUID | None = None
    total: Decimal | None = None
    if ex.intent == "order" and ex.items:
        if party is None or not party.is_customer:
            notes.append("Unknown WhatsApp number: add them as a customer to draft the order")
        else:
            try:
                with db.begin_nested():
                    doc = docs.create_draft(
                        db,
                        docs.Actor(tenant=tenant, user_id=None),
                        DocType.sales_order,
                        DocumentUpdate(
                            party_id=party.id,
                            reference=f"WhatsApp +{conv.wa_id}"[:64],
                            notes=f"Drafted by the WhatsApp agent from: {msg.body}"[:2000],
                            lines=[
                                LineIn(product_id=uuid.UUID(i.product_id), qty=Decimal(str(i.qty)))
                                for i in ex.items
                                if i.product_id
                            ],
                        ),
                    )
                document_id, total = doc.id, doc.total
            except docs.DocError as e:
                notes.append(f"Couldn't draft the order: {e.message}")
        for ln in lines:
            if reply.short(ln):
                notes.append(
                    f"Short on {ln.name}: {reply._qty(ln.available or Decimal(0))} {ln.uom} available, {reply._qty(ln.qty)} asked"
                )

    facts = reply.Facts(
        customer=(party.name if party else conv.profile_name),
        language=ex.language,
        intent=ex.intent,
        lines=lines,
        total_incl_tax=total,
        unmatched=ex.unmatched,
        business=tenant.name,
    )
    rd = reply.draft(model, facts)
    if model is not None:
        _log(
            db,
            tenant.id,
            "reply",
            provider,
            model_name,
            ok=rd.note is None or "failed" not in rd.note,
            latency_ms=rd.latency_ms,
            input_tokens=rd.input_tokens,
            output_tokens=rd.output_tokens,
            error=rd.note,
            ref=str(msg.id),
        )
    if rd.note:
        notes.append(rd.note)

    sug = Suggestion(
        tenant_id=tenant.id,
        conversation_id=conv.id,
        message_id=msg.id,
        status=SuggestionStatus.open,
        intent=ex.intent,
        language=ex.language,
        summary=ex.summary,
        items=[
            {
                "query": i.query,
                "qty": i.qty,
                "sku": i.sku,
                "product_id": i.product_id,
                "name": i.name,
                "uom": i.uom,
            }
            for i in ex.items
        ],
        unmatched=ex.unmatched,
        notes=notes,
        document_id=document_id,
        quote_total=total,
        reply_draft=rd.text,
        grounded=rd.grounded,
        provider=ex.provider,
    )
    db.add(sug)
    msg.agent_status = AgentStatus.done
    msg.agent_next_attempt_at = None
    db.flush()
    return sug


def process(db: Session, message_id: uuid.UUID) -> Suggestion | None:
    """Worker step for one message. Caller set the tenant context and commits."""
    msg = db.scalar(select(Message).where(Message.id == message_id).with_for_update())
    if msg is None or msg.agent_status != AgentStatus.pending:
        return None
    tenant = db.get(Tenant, msg.tenant_id)
    if tenant is None:  # pragma: no cover - FK guarantees it
        return None
    msg.agent_attempts += 1
    try:
        with db.begin_nested():
            return run(db, tenant, msg)
    except Exception as e:  # keep the message; retry a few times, then park it
        if msg.agent_attempts >= MAX_ATTEMPTS:
            msg.agent_status, msg.agent_next_attempt_at = AgentStatus.failed, None
        else:
            msg.agent_next_attempt_at = datetime.now(UTC) + timedelta(
                seconds=30 * msg.agent_attempts
            )
        _log(
            db,
            tenant.id,
            "agent",
            "-",
            "-",
            ok=False,
            latency_ms=0,
            error=f"{e.__class__.__name__}: {e}"[:500],
            ref=str(msg.id),
        )
        db.flush()
        return None


def run_once(limit: int = 10) -> int:
    with SessionLocal() as db:
        jobs = db.execute(
            text("SELECT tenant_id, message_id FROM agent_claim_due(:n, :lease)"),
            {"n": limit, "lease": LEASE_SECONDS},
        ).all()
        db.commit()
    for tenant_id, message_id in jobs:
        with SessionLocal() as db:
            set_context(db, tenant_id=tenant_id)
            process(db, message_id)
            db.commit()
    return len(jobs)
