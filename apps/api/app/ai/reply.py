"""Draft the WhatsApp reply, in the customer's language, from facts the ERP computed.

The grounding check: every number in a model-written reply must be one the ERP supplied
(quantities, prices, totals, stock). If the model invents or miscopies a figure, its draft
is discarded and a template reply built from the same facts is used instead. A person
still approves every reply before it is sent.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from app.ai import nlp
from app.ai.llm import LLM, LLMError, Msg


@dataclass
class Line:
    name: str
    qty: Decimal
    uom: str
    unit_price: Decimal  # excluding tax
    available: Decimal | None = None  # None = not stock-tracked


@dataclass
class Facts:
    customer: str | None
    language: str
    intent: str
    lines: list[Line] = field(default_factory=list)
    total_incl_tax: Decimal | None = None
    unmatched: list[str] = field(default_factory=list)
    business: str = ""

    def allowed_numbers(self) -> set[str]:
        nums: set[str] = set()
        for ln in self.lines:
            nums |= set(nlp.numbers_in(ln.name))  # "Rice 25kg" mentions 25
            for d in (ln.qty, ln.unit_price, ln.available):
                if d is not None:
                    nums.add(_norm(d))
        if self.total_incl_tax is not None:
            nums.add(_norm(self.total_incl_tax))
        nums |= {str(i) for i in range(0, 11)}  # "1 day", list numbering, 24/7 …
        return nums


def _norm(d: Decimal) -> str:
    s = f"{d:f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def _money(d: Decimal) -> str:
    return f"{d:,.2f}".replace(".00", "")


def _qty(d: Decimal) -> str:
    return _norm(d)


def short(ln: Line) -> bool:
    return ln.available is not None and ln.available < ln.qty


def template(f: Facts) -> str:
    """Deterministic reply: always grounded, used when no model is set or the model's
    draft fails the number check."""
    name = f.customer or ""
    if f.language == "ur":
        hi = f"السلام علیکم {name}،".replace(" ،", "،")
        lines = [
            f"• {ln.name}: {_qty(ln.qty)} {ln.uom} × Rs {_money(ln.unit_price)}" for ln in f.lines
        ]
        if f.intent == "order" and f.lines:
            body = "آپ کا آرڈر نوٹ کر لیا ہے:\n" + "\n".join(lines)
            if f.total_incl_tax is not None:
                body += f"\nکل رقم (ٹیکس سمیت): Rs {_money(f.total_incl_tax)}"
            body += "\nتصدیق کے بعد ڈسپیچ کر دیں گے۔"
        elif f.intent in ("price_inquiry", "stock_inquiry") and f.lines:
            body = "ریٹ (ٹیکس کے بغیر):\n" + "\n".join(lines)
        elif f.intent == "payment":
            body = "شکریہ، ادائیگی کی تصدیق کر کے اطلاع دیتے ہیں۔"
        elif f.intent == "complaint":
            body = "معذرت، ہم فوراً دیکھتے ہیں اور آپ سے رابطہ کرتے ہیں۔"
        else:
            body = "شکریہ، ہماری ٹیم جلد جواب دے گی۔"
        shortages = [
            f"{ln.name}: ابھی صرف {_qty(ln.available)} {ln.uom} دستیاب"
            for ln in f.lines
            if short(ln) and ln.available is not None
        ]
        unknown = "، ".join(f.unmatched)
        tail = ("\n" + "\n".join(shortages) if shortages else "") + (
            f"\nیہ آئٹم سمجھ نہیں آیا: {unknown}" if unknown else ""
        )
        return f"{hi}\n{body}{tail}"

    if f.language == "roman_ur":
        hi = f"Assalam o Alaikum {name},".replace(" ,", ",")
        lines = [
            f"• {ln.name}: {_qty(ln.qty)} {ln.uom} × Rs {_money(ln.unit_price)}" for ln in f.lines
        ]
        if f.intent == "order" and f.lines:
            body = "Aap ka order note kar liya hai:\n" + "\n".join(lines)
            if f.total_incl_tax is not None:
                body += f"\nTotal (tax samait): Rs {_money(f.total_incl_tax)}"
            body += "\nConfirm hote hi dispatch kar dein ge."
        elif f.intent in ("price_inquiry", "stock_inquiry") and f.lines:
            body = "Rates (tax ke baghair):\n" + "\n".join(lines)
        elif f.intent == "payment":
            body = "Shukriya, payment confirm kar ke batate hain."
        elif f.intent == "complaint":
            body = "Maazrat, hum foran check kar ke aap se rabta karte hain."
        else:
            body = "Shukriya, hamari team jald jawab degi."
        shortages = [
            f"{ln.name}: abhi sirf {_qty(ln.available)} {ln.uom} available hai"
            for ln in f.lines
            if short(ln) and ln.available is not None
        ]
        unknown = ", ".join(f.unmatched)
        tail = ("\n" + "\n".join(shortages) if shortages else "") + (
            f"\nYe item samajh nahi aaya: {unknown}" if unknown else ""
        )
        return f"{hi}\n{body}{tail}"

    hi = f"Hello {name},".replace(" ,", ",")
    lines = [f"• {ln.name}: {_qty(ln.qty)} {ln.uom} × Rs {_money(ln.unit_price)}" for ln in f.lines]
    if f.intent == "order" and f.lines:
        body = "We've noted your order:\n" + "\n".join(lines)
        if f.total_incl_tax is not None:
            body += f"\nTotal incl. tax: Rs {_money(f.total_incl_tax)}"
        body += "\nWe'll dispatch as soon as it's confirmed."
    elif f.intent in ("price_inquiry", "stock_inquiry") and f.lines:
        body = "Our rates (excl. tax):\n" + "\n".join(lines)
    elif f.intent == "payment":
        body = "Thank you. We'll confirm once the payment reflects."
    elif f.intent == "complaint":
        body = "Sorry about that. We're looking into it and will get back to you shortly."
    else:
        body = "Thanks for your message. Our team will reply shortly."
    shortages = [
        f"{ln.name}: only {_qty(ln.available)} {ln.uom} in stock right now"
        for ln in f.lines
        if short(ln) and ln.available is not None
    ]
    unknown = ", ".join(f.unmatched)
    tail = ("\n" + "\n".join(shortages) if shortages else "") + (
        f"\nWe couldn't identify: {unknown}" if unknown else ""
    )
    return f"{hi}\n{body}{tail}"


SYSTEM = """You write short, polite WhatsApp replies for a Pakistani wholesale business.
Write in the customer's language: English, Urdu script, or Roman Urdu, as given.
Use ONLY the facts provided. Do not add, change or round any number, price or quantity.
Do not promise delivery dates. Keep it under 80 words. Return only the message text."""


@dataclass
class Draft:
    text: str
    grounded: bool  # False = model draft rejected by the number check (template used)
    provider: str
    latency_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    note: str | None = None


def ungrounded_numbers(text: str, facts: Facts) -> list[str]:
    allowed = facts.allowed_numbers()
    return [n for n in nlp.numbers_in(text) if n not in allowed]


def draft(llm: LLM | None, facts: Facts) -> Draft:
    fallback = template(facts)
    if llm is None:
        return Draft(fallback, True, "heuristic")
    lines = "\n".join(
        f"- {ln.name}: qty {_qty(ln.qty)} {ln.uom}, unit price Rs {_money(ln.unit_price)} excl. tax"
        + ("" if ln.available is None else f", in stock {_qty(ln.available)}")
        for ln in facts.lines
    )
    prompt = (
        f"Language: {facts.language}\nCustomer: {facts.customer or 'unknown'}\nIntent: {facts.intent}\n"
        f"Lines:\n{lines or '(none)'}\n"
        f"Total incl. tax: {'Rs ' + _money(facts.total_incl_tax) if facts.total_incl_tax is not None else 'n/a'}\n"
        f"Couldn't identify: {', '.join(facts.unmatched) or 'nothing'}\n"
        f"Business: {facts.business}"
    )
    try:
        resp = llm.complete(SYSTEM, [Msg("user", prompt)], max_tokens=300)
    except LLMError as e:
        return Draft(
            fallback, True, "heuristic", note=f"Model call failed ({e}); used the template reply"
        )
    text = resp.text.strip()
    bad = ungrounded_numbers(text, facts)
    if not text or bad:
        return Draft(
            fallback,
            False,
            llm.provider,
            resp.latency_ms,
            resp.input_tokens,
            resp.output_tokens,
            note=f"Model reply used numbers the ERP didn't give it ({', '.join(bad) or 'empty reply'}); replaced with the template",
        )
    return Draft(text, True, llm.provider, resp.latency_ms, resp.input_tokens, resp.output_tokens)
