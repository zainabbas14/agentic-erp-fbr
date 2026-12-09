"""WhatsApp CRM + agents: webhook, simulator, approval loop, LLM backends, ask, risk, evals."""

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import auth, signup
from tests.test_documents import Shop
from tests.test_masters import join_as

WA = "923001234567"


@pytest.fixture
def shop(client: TestClient) -> Shop:
    s = Shop(client)
    s.c.patch(f"/parties/{s.reg}", json={"whatsapp": "0300 1234567"}, headers=s.h())
    return s


def simulate(
    shop: Shop,
    body: str,
    wa_id: str = WA,
    name: str = "Ali",
    tok: dict[str, Any] | None = None,
    **kw: Any,
) -> Any:
    r = shop.c.post(
        "/whatsapp/simulate",
        json={"wa_id": wa_id, "name": name, "text": body, **kw},
        headers=shop.h(tok),
    )
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- webhook


def test_webhook_verification(client: TestClient) -> None:
    ok = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "dev-verify-token",
            "hub.challenge": "42",
        },
    )
    assert ok.status_code == 200 and ok.text == "42"
    bad = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"},
    )
    assert bad.status_code == 403


def test_webhook_rejects_bad_signature_and_ignores_unknown_numbers(client: TestClient) -> None:
    from app.services import whatsapp as wa

    raw = wa.encode(wa.simulated_payload("unknown-phone-id", WA, "X", "hello"))
    assert (
        client.post(
            "/webhooks/whatsapp", content=raw, headers={"x-hub-signature-256": "sha256=deadbeef"}
        ).status_code
        == 401
    )
    r = client.post(
        "/webhooks/whatsapp", content=raw, headers={"x-hub-signature-256": wa.sign(raw)}
    )
    assert r.json() == {"stored": 0}


def test_meta_redelivery_is_idempotent(shop: Shop) -> None:
    from app.services import whatsapp as wa

    simulate(shop, "hello")  # assigns the simulator phone id
    pid = shop.c.get("/whatsapp/settings", headers=shop.h()).json()["phone_number_id"]
    raw = wa.encode(wa.simulated_payload(pid, WA, "Ali", "10 cheeni bhej do"))
    for _ in range(3):
        shop.c.post(
            "/webhooks/whatsapp", content=raw, headers={"x-hub-signature-256": wa.sign(raw)}
        )
    conv = shop.c.get("/whatsapp/conversations", headers=shop.h()).json()[0]
    msgs = shop.c.get(f"/whatsapp/conversations/{conv['id']}", headers=shop.h()).json()["messages"]
    assert [m["body"] for m in msgs] == ["hello", "10 cheeni bhej do"]


# ---------------------------------------------------------------- the order agent


def test_roman_urdu_order_becomes_draft_order_and_grounded_reply(shop: Shop) -> None:
    t = simulate(shop, "Bhai 10 bori chawal aur 2 juice bhej do kal tak")
    assert t["conversation"]["party_name"] == "Registered Mart"  # matched by WhatsApp number
    s = t["suggestions"][0]
    assert (s["intent"], s["language"], s["status"]) == ("order", "roman_ur", "open")
    assert sorted((i["sku"], i["qty"]) for i in s["items"]) == [("JUICE", 2.0), ("RICE", 10.0)]
    assert s["document_status"] == "draft" and s["grounded"] is True

    doc = shop.c.get(f"/documents/{s['document_id']}", headers=shop.h()).json()
    assert doc["doc_type"] == "sales_order" and doc["total"] == s["quote_total"]
    # Prices come from the ERP: 10 x 1000 + 18% tax, plus Third Schedule juice.
    assert Decimal(doc["lines"][0]["unit_price"]) == 1000
    assert (
        "Rs " in s["reply_draft"]
        and f"{Decimal(doc['total']):,.2f}".replace(".00", "") in s["reply_draft"]
    )
    assert s["reply_draft"].startswith("Assalam o Alaikum Registered Mart")


def test_approve_issues_order_and_sends_edited_reply(shop: Shop) -> None:
    t = simulate(shop, "Please send 5 rice")
    sid, doc_id = t["suggestions"][0]["id"], t["suggestions"][0]["document_id"]
    after = shop.c.post(
        f"/whatsapp/suggestions/{sid}/approve",
        json={"reply_text": "Thanks! Confirmed."},
        headers=shop.h(),
    ).json()
    assert after["suggestions"][0]["status"] == "approved"
    assert after["messages"][-1] == {
        **after["messages"][-1],
        "direction": "out",
        "body": "Thanks! Confirmed.",
        "delivery": "simulated",
    }
    so = shop.c.get(f"/documents/{doc_id}", headers=shop.h()).json()
    assert so["status"] == "open" and so["number"].startswith("SO-")
    # Approving twice is refused.
    assert (
        shop.c.post(f"/whatsapp/suggestions/{sid}/approve", json={}, headers=shop.h()).status_code
        == 409
    )


def test_dismiss_removes_the_draft_order(shop: Shop) -> None:
    t = simulate(shop, "Please send 5 rice")
    s = t["suggestions"][0]
    shop.c.post(f"/whatsapp/suggestions/{s['id']}/dismiss", headers=shop.h())
    assert shop.c.get(f"/documents/{s['document_id']}", headers=shop.h()).status_code == 404


def test_urdu_script_price_question_has_no_order(shop: Shop) -> None:
    s = simulate(shop, "چاول کی قیمت کیا ہے؟")["suggestions"][0]
    assert (s["intent"], s["language"], s["document_id"]) == ("price_inquiry", "ur", None)
    assert "1,000" in s["reply_draft"] and "السلام علیکم" in s["reply_draft"]


def test_shortage_is_flagged(shop: Shop) -> None:
    s = simulate(shop, "send 500 rice")["suggestions"][0]
    assert any("Short on Rice 5kg" in n for n in s["notes"])
    assert "only 100 KG in stock" in s["reply_draft"]


def test_unknown_number_then_link_creates_customer_and_redrafts(shop: Shop) -> None:
    t = simulate(shop, "20 chawal bhej do", wa_id="923339998877", name="Bilal Kiryana")
    s = t["suggestions"][0]
    assert s["document_id"] is None and any("Unknown WhatsApp number" in n for n in s["notes"])
    linked = shop.c.post(
        f"/whatsapp/conversations/{t['conversation']['id']}/link", json={}, headers=shop.h()
    ).json()
    assert linked["conversation"]["party_name"] == "Bilal Kiryana"
    newest = linked["suggestions"][0]
    assert newest["status"] == "open" and newest["document_status"] == "draft"
    party = shop.c.get(f"/parties/{linked['conversation']['party_id']}", headers=shop.h()).json()
    assert party["whatsapp"] == "+923339998877" and party["code"].startswith("WA-")


def test_worker_processes_queued_messages(shop: Shop) -> None:
    from app.ai.agent import run_once

    t = simulate(shop, "Please send 3 rice", process_now=False)
    assert t["messages"][0]["agent_status"] == "pending" and t["suggestions"] == []
    assert run_once() == 1
    thread = shop.c.get(
        f"/whatsapp/conversations/{t['conversation']['id']}", headers=shop.h()
    ).json()
    assert thread["suggestions"][0]["intent"] == "order"


def test_viewer_cannot_simulate_or_approve(shop: Shop) -> None:
    viewer = join_as(shop.c, shop.o, "v@example.com", "viewer")
    r = shop.c.post("/whatsapp/simulate", json={"wa_id": WA, "text": "hi"}, headers=auth(viewer))
    assert r.status_code == 403
    assert shop.c.get("/whatsapp/conversations", headers=auth(viewer)).status_code == 200


# ---------------------------------------------------------------- real LLM backends (fake server)

script: list[dict[str, Any]] = []
seen: list[dict[str, Any]] = []
fake = FastAPI()


def _next() -> Any:
    from fastapi.responses import JSONResponse

    # An empty script behaves like a provider outage.
    return script.pop(0) if script else JSONResponse({"error": "overloaded"}, status_code=503)


@fake.post("/v1/chat/completions")
async def openai_like(request: Request) -> Any:
    seen.append(await request.json())
    return _next()


@fake.post("/v1/messages")
async def anthropic_like(request: Request) -> Any:
    seen.append(await request.json())
    return _next()


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from app.ai import llm as llm_mod
    from app.core.config import get_settings

    script.clear()
    seen.clear()
    llm_mod.set_http_factory(lambda base, timeout: TestClient(fake, base_url=base))
    s = get_settings()
    monkeypatch.setattr(s, "llm_provider", "openai")
    monkeypatch.setattr(s, "llm_model", "test-model")
    monkeypatch.setattr(s, "llm_base_url", "http://fake-llm/v1")
    yield
    llm_mod.set_http_factory(None)


def oa(content: str = "", tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": content, "tool_calls": tool_calls}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
    }


def test_llm_extraction_is_checked_against_the_catalogue(shop: Shop, llm: None) -> None:
    script.append(
        oa(
            json.dumps(
                {
                    "intent": "order",
                    "language": "roman_ur",
                    "summary": "Wants rice and something else",
                    "items": [
                        {"query": "chawal", "sku": "RICE", "qty": 4},
                        {"query": "chips", "sku": "CHIPS-XL", "qty": 9},
                    ],
                }
            )
        )
    )
    script.append(oa("Assalam o Alaikum! 4 bori chawal note kar liye. Total Rs 4,720 hai."))
    s = simulate(shop, "4 chawal aur chips bhejo")["suggestions"][0]
    assert s["provider"] == "openai"
    assert [(i["sku"], i["qty"]) for i in s["items"]] == [("RICE", 4.0)]
    assert s["unmatched"] == ["chips"]  # hallucinated SKU dropped, not ordered
    assert s["grounded"] is True and s["reply_draft"].startswith("Assalam o Alaikum!")
    assert (
        seen[0]["response_format"] == {"type": "json_object"}
        and "RICE | Rice 5kg" in seen[0]["messages"][0]["content"]
    )


def test_ungrounded_llm_reply_is_replaced_by_template(shop: Shop, llm: None) -> None:
    script.append(
        oa(
            json.dumps(
                {
                    "intent": "order",
                    "language": "en",
                    "items": [{"query": "rice", "sku": "RICE", "qty": 2}],
                }
            )
        )
    )
    script.append(
        oa("Sure! 2 bags of rice at a special price of Rs 900 each, total Rs 1,800.")
    )  # invented price
    s = simulate(shop, "send 2 rice")["suggestions"][0]
    assert s["grounded"] is False
    assert "900" not in s["reply_draft"] and "Rs 2,360" in s["reply_draft"]
    assert any("numbers the ERP didn't give it" in n for n in s["notes"])


def test_llm_outage_falls_back_to_rules(shop: Shop, llm: None) -> None:
    # Empty script: the fake server errors, the agent still produces a suggestion.
    s = simulate(shop, "Please send 3 rice")["suggestions"][0]
    assert s["provider"] == "heuristic" and s["document_id"] is not None
    assert any("used the rule-based reader" in n for n in s["notes"])


def test_ask_runs_tools_in_a_loop_and_stays_in_tenant(shop: Shop, llm: None) -> None:
    other = signup(shop.c, "other@example.com", "Other Co")
    inv = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "2"}]).json()
    shop.act(inv["id"], "post")
    script.append(
        oa(
            tool_calls=[
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "outstanding", "arguments": '{"kind": "receivable"}'},
                }
            ]
        )
    )
    script.append(oa("Registered Mart owes Rs 2,360.00."))
    r = shop.c.post("/ai/ask", json={"question": "Who owes us money?"}, headers=shop.h()).json()
    assert r["answer"] == "Registered Mart owes Rs 2,360.00."
    assert (
        r["steps"][0]["tool"] == "outstanding"
        and r["steps"][0]["result"]["parties"][0]["party"] == "Registered Mart"
    )
    assert seen[1]["messages"][-1]["role"] == "tool"  # tool result fed back to the model
    assert {t["function"]["name"] for t in seen[0]["tools"]} == {
        "sales_summary",
        "outstanding",
        "find_documents",
        "stock_levels",
        "fbr_status",
    }
    # The same question from another business sees none of it.
    script.append(
        oa(
            tool_calls=[
                {
                    "id": "c2",
                    "type": "function",
                    "function": {"name": "outstanding", "arguments": "{}"},
                }
            ]
        )
    )
    script.append(oa("Nobody owes you anything."))
    r2 = shop.c.post("/ai/ask", json={"question": "Who owes us money?"}, headers=auth(other)).json()
    assert r2["steps"][0]["result"]["parties"] == []


def test_anthropic_backend_tool_use_format(
    shop: Shop, llm: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ai import llm as llm_mod
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "llm_provider", "anthropic")
    monkeypatch.setattr(get_settings(), "llm_api_key", "test-key")
    llm_mod.set_http_factory(lambda base, timeout: TestClient(fake, base_url=base))
    script.append(
        {
            "content": [
                {
                    "type": "tool_use",
                    "id": "tu1",
                    "name": "stock_levels",
                    "input": {"low_only": False},
                }
            ],
            "usage": {"input_tokens": 50, "output_tokens": 10},
        }
    )
    script.append(
        {
            "content": [{"type": "text", "text": "Rice: 100 KG."}],
            "usage": {"input_tokens": 80, "output_tokens": 5},
        }
    )
    r = shop.c.post("/ai/ask", json={"question": "stock?"}, headers=shop.h()).json()
    assert r["answer"] == "Rice: 100 KG." and r["provider"] == "anthropic"
    tool_result = seen[1]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "tu1"
    assert seen[0]["tools"][0]["input_schema"]["type"] == "object"


# ---------------------------------------------------------------- ask (offline) & risk


def test_ask_offline_and_permissions(shop: Shop) -> None:
    inv = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()
    shop.act(inv["id"], "post")
    r = shop.c.post("/ai/ask", json={"question": "Who owes us money?"}, headers=shop.h()).json()
    assert r["provider"] == "heuristic" and "Registered Mart: Rs 1,180.00" in r["answer"]
    sales = join_as(shop.c, shop.o, "s@example.com", "sales")
    assert (
        shop.c.post("/ai/ask", json={"question": "sales?"}, headers=auth(sales)).status_code == 403
    )
    status_ = shop.c.get("/ai/status", headers=shop.h()).json()
    assert status_["provider"] == "heuristic" and any(
        x["purpose"] == "ask" for x in status_["last_24h"]
    )


def test_invoice_risk_checks(shop: Shop) -> None:
    d = shop.create(
        "sales_invoice",
        shop.reg,
        [{"product_id": shop.rice, "qty": "1", "unit_price": "700", "tax_rate": "5"}],
    ).json()
    codes = {f["code"] for f in shop.c.get(f"/documents/{d['id']}/risk", headers=shop.h()).json()}
    assert {"below_cost", "tax_rate_changed", "price_override"} <= codes


# ---------------------------------------------------------------- isolation & evals


def test_crm_tables_isolated_and_ai_log_append_only(shop: Shop, app_engine: Any) -> None:
    simulate(shop, "Please send 3 rice")
    other = signup(shop.c, "iso@example.com", "Iso Co")
    assert shop.c.get("/whatsapp/conversations", headers=auth(other)).json() == []
    with app_engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": other["tenant_id"]})
        for table in ("conversations", "messages", "agent_suggestions", "ai_runs"):
            assert c.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
    with pytest.raises(Exception, match="permission denied"), app_engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": shop.o["tenant_id"]})
        c.execute(text("DELETE FROM ai_runs"))


def test_eval_regression_floor() -> None:
    from app.ai.eval import run

    dev = run(None, which="dev")["overall"]
    holdout = run(None, which="holdout")["overall"]
    assert dev["exact_match"] >= 0.95  # regression check: the rules shouldn't get worse
    assert holdout["exact_match"] >= 0.55  # floor on unseen messages (not a target)
