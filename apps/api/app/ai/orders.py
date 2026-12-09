"""Read a customer's WhatsApp message: what do they want, which products, how many.

The model only proposes intent, SKUs and quantities. Code then checks every SKU against
the real catalogue, bounds quantities, and never takes a price from the model: prices,
tax and totals always come from the ERP.
"""

import json
import time
from dataclasses import dataclass, field
from typing import Any

from app.ai import nlp
from app.ai.llm import LLM, LLMError, Msg, parse_json

INTENTS = ("order", "price_inquiry", "stock_inquiry", "payment", "complaint", "other")
LANGS = ("en", "ur", "roman_ur")
MAX_QTY = 100_000

SYSTEM = """You read WhatsApp messages sent to a Pakistani wholesale business. Customers
write in English, Urdu script or Roman Urdu, often mixed, with typos and local words
(bori = bag, darjan = dozen, chawal = rice, cheeni = sugar, tel = oil, aata = flour).

Return ONE JSON object:
{
  "intent": one of "order" | "price_inquiry" | "stock_inquiry" | "payment" | "complaint" | "other",
  "language": "en" | "ur" | "roman_ur"   (the customer's language),
  "items": [ {"query": "<their words>", "sku": "<SKU from the catalogue or null>", "qty": <number>} ],
  "summary": "<one short English sentence for staff>"
}

Rules:
- Only use SKUs that appear in the catalogue below. If nothing fits, use null.
- qty is a count in the catalogue item's unit. "2 dozen" = 24. If no quantity is given, use 1.
- Never invent prices or totals. Never include anything except the JSON object.
- A message asking the price of items is "price_inquiry", even if it names quantities,
  unless it clearly asks to send/deliver them ("order").
"""


@dataclass
class Item:
    query: str
    qty: float
    sku: str | None
    product_id: str | None
    name: str | None = None
    uom: str | None = None


@dataclass
class Extraction:
    intent: str
    language: str
    items: list[Item]
    unmatched: list[str]
    summary: str
    provider: str
    latency_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    notes: list[str] = field(default_factory=list)


def _catalog_text(catalog: list[nlp.CatalogItem]) -> str:
    return "\n".join(f"{c.sku} | {c.name} | unit: {c.uom}" for c in catalog[:300])


def _resolve(items: list[Item], catalog: list[nlp.CatalogItem]) -> tuple[list[Item], list[str]]:
    by_sku = {c.sku.upper(): c for c in catalog}
    out: list[Item] = []
    unmatched: list[str] = []
    seen: set[str] = set()
    for it in items:
        c = by_sku.get((it.sku or "").upper()) or nlp.match_product(it.query or "", catalog)
        if c is None:
            unmatched.append(it.query)
            continue
        if c.id in seen:
            continue
        seen.add(c.id)
        qty = it.qty if 0 < it.qty <= MAX_QTY else 1.0
        out.append(
            Item(query=it.query, qty=qty, sku=c.sku, product_id=c.id, name=c.name, uom=c.uom)
        )
    return out, unmatched


def heuristic(text: str, catalog: list[nlp.CatalogItem]) -> Extraction:
    started = time.monotonic()
    found = nlp.extract_items(text, catalog)
    intent = nlp.detect_intent(text)
    items, unmatched = _resolve(
        [Item(f.query, f.qty, f.item.sku if f.item else None, None) for f in found], catalog
    )
    if intent == "other" and items:
        intent = "order"
    names = ", ".join(f"{i.qty:g} x {i.sku}" for i in items)
    return Extraction(
        intent=intent,
        language=nlp.detect_language(text),
        items=items,
        unmatched=unmatched,
        summary=f"{intent.replace('_', ' ').capitalize()}{': ' + names if names else ''}",
        provider="heuristic",
        latency_ms=int((time.monotonic() - started) * 1000),
    )


def with_llm(llm: LLM, text: str, catalog: list[nlp.CatalogItem]) -> Extraction:
    resp = llm.complete(
        SYSTEM + "\nCatalogue (SKU | name | unit):\n" + _catalog_text(catalog),
        [Msg("user", text)],
        json_mode=True,
        max_tokens=600,
    )
    data = parse_json(resp.text)
    raw_items: list[dict[str, Any]] = data.get("items") or []
    proposed: list[Item] = []
    for r in raw_items if isinstance(raw_items, list) else []:
        if not isinstance(r, dict):
            continue
        try:
            qty = float(r.get("qty") or 1)
        except (TypeError, ValueError):
            qty = 1.0
        proposed.append(Item(str(r.get("query") or r.get("sku") or ""), qty, r.get("sku"), None))
    items, unmatched = _resolve(proposed, catalog)
    intent = data.get("intent") if data.get("intent") in INTENTS else "other"
    language = data.get("language") if data.get("language") in LANGS else nlp.detect_language(text)
    notes = []
    hallucinated = [
        p.sku for p in proposed if p.sku and p.sku.upper() not in {c.sku.upper() for c in catalog}
    ]
    if hallucinated:
        notes.append(
            f"Model suggested unknown SKUs {json.dumps(hallucinated)}; matched by name instead"
        )
    return Extraction(
        intent=str(intent),
        language=str(language),
        items=items,
        unmatched=unmatched,
        summary=str(data.get("summary") or "")[:300],
        provider=llm.provider,
        latency_ms=resp.latency_ms,
        input_tokens=resp.input_tokens,
        output_tokens=resp.output_tokens,
        notes=notes,
    )


def extract(llm: LLM | None, text: str, catalog: list[nlp.CatalogItem]) -> Extraction:
    """Use the model when configured; if it fails, fall back to rules rather than drop the message."""
    if llm is None:
        return heuristic(text, catalog)
    try:
        return with_llm(llm, text, catalog)
    except LLMError as e:
        ex = heuristic(text, catalog)
        ex.notes.append(f"Model call failed ({e}); used the rule-based reader")
        return ex
