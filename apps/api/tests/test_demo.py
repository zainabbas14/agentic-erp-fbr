"""M5: live-demo sandboxes, their cleanup, the dashboard summary and rate limits."""

from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.config import Settings, get_settings
from app.core.db import SessionLocal
from app.services import demo
from tests.conftest import OWNER_URL, auth, signup


def start(client: TestClient) -> dict[str, Any]:
    r = client.post("/demo/start")
    assert r.status_code == 201, r.text
    return dict(r.json())


def owner_sql(sql: str, **params: Any) -> Any:
    eng = create_engine(OWNER_URL)
    with eng.begin() as c:
        res = c.execute(text(sql), params)
        out = res.all() if res.returns_rows else None
    eng.dispose()
    return out


def test_demo_creates_a_filled_private_business(client: TestClient) -> None:
    tok = start(client)
    h = auth(tok)
    me = client.get("/me", headers=h).json()
    assert me["role"] == "owner"
    assert me["tenant"]["is_demo"] is True
    assert me["tenant"]["demo_expires_at"]
    assert me["user"]["email"].endswith("@demo.invalid")

    s = client.get("/dashboard/summary", headers=h).json()
    assert len(s["trend"]) == 30
    assert sum(p["invoices"] for p in s["trend"]) == 10  # two of the 12 are older than 30 days
    assert D(s["receivables"]) > 0
    assert s["overdue_count"] >= 1
    assert D(s["payables"]) > 0
    assert s["open_orders"] == 1
    assert {r["sku"] for r in s["low_stock"]} == {"DAAL-MASOOR", "SOAP-BAR"}
    assert s["fbr"]["pending"] == 12  # queued for the worker, as for a real business
    assert s["whatsapp_open_suggestions"] >= 1
    assert s["top_customers"][0]["name"]

    # The order agent already drafted a sales order from the Roman-Urdu WhatsApp message.
    inbox = client.get("/whatsapp/conversations", headers=h).json()
    assert len(inbox) == 2


def test_two_visitors_never_see_each_other(client: TestClient) -> None:
    a, b = auth(start(client)), auth(start(client))
    a_docs = {d["id"] for d in client.get("/documents", headers=a).json()["items"]}
    b_docs = {d["id"] for d in client.get("/documents", headers=b).json()["items"]}
    assert a_docs and b_docs and not (a_docs & b_docs)
    some = next(iter(a_docs))
    assert client.get(f"/documents/{some}", headers=b).status_code == 404


def test_demo_blocks_actions_that_leave_the_sandbox(client: TestClient) -> None:
    h = auth(start(client))
    assert (
        client.put(
            "/fbr/settings", json={"enabled": True, "token": "real-token"}, headers=h
        ).status_code
        == 403
    )
    assert (
        client.put(
            "/whatsapp/settings", json={"token": "EAAG-real-token-123"}, headers=h
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/members/invites", json={"email": "x@example.com", "role": "sales"}, headers=h
        ).status_code
        == 403
    )
    assert client.post("/tenants", json={"name": "Escape Ltd"}, headers=h).status_code == 403
    # Everything inside the sandbox works.
    party = client.get("/parties", headers=h).json()["items"][0]["id"]
    prod = client.get("/products", headers=h).json()["items"][0]["id"]
    r = client.post(
        "/documents",
        json={
            "doc_type": "quotation",
            "party_id": party,
            "lines": [{"product_id": prod, "qty": "2"}],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text


def test_expired_demos_are_deleted_with_everything_in_them(client: TestClient) -> None:
    keep = auth(start(client))
    gone_tok = start(client)
    real = signup(client, "real@example.com")
    tid = gone_tok["tenant_id"]
    owner_sql(
        "UPDATE tenants SET demo_expires_at = now() - interval '1 minute' WHERE id = :t", t=tid
    )

    with SessionLocal() as db:
        assert demo.purge_expired(db) == 1
    assert owner_sql("SELECT count(*) FROM tenants WHERE id = :t", t=tid)[0][0] == 0
    for table in ("documents", "ledger_entries", "stock_movements", "audit_logs", "messages"):
        assert owner_sql(f"SELECT count(*) FROM {table} WHERE tenant_id = :t", t=tid)[0][0] == 0
    assert owner_sql("SELECT count(*) FROM users WHERE email LIKE 'demo-%'")[0][0] == 1
    # The other demo and real businesses are untouched; the expired visitor is logged out.
    assert client.get("/me", headers=keep).status_code == 200
    assert client.get("/me", headers=auth(real)).status_code == 200
    assert client.get("/me", headers=auth(gone_tok)).status_code == 401
    with SessionLocal() as db:
        assert demo.purge_expired(db) == 0


def test_the_purge_function_never_touches_real_businesses(client: TestClient) -> None:
    real = signup(client, "real@example.com")
    owner_sql(
        "UPDATE tenants SET demo_expires_at = now() - interval '1 day' WHERE id = :t",
        t=real["tenant_id"],
    )
    with SessionLocal() as db:
        assert demo.purge_expired(db) == 0
    assert client.get("/me", headers=auth(real)).status_code == 200


def test_demo_cap_and_switch(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    start(client)
    monkeypatch.setattr(s, "demo_max_live", 1)
    r = client.post("/demo/start")
    assert r.status_code == 503 and "busy" in r.json()["detail"]
    monkeypatch.setattr(s, "demo_enabled", False)
    assert client.get("/demo").json()["enabled"] is False
    assert client.post("/demo/start").status_code == 503


def test_demo_start_is_rate_limited(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "demo_limit_per_hour", 2)
    start(client)
    start(client)
    r = client.post("/demo/start")
    assert r.status_code == 429
    assert r.headers["retry-after"] == "3600"


def test_login_is_rate_limited_per_ip(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    signup(client, "o@example.com")
    monkeypatch.setattr(get_settings(), "login_limit_per_15min", 3)
    bad = {"email": "o@example.com", "password": "wrong-password-123"}
    codes = [client.post("/auth/login", json=bad).status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]


def test_rate_limit_fails_open_without_redis(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import ratelimit

    monkeypatch.setattr(ratelimit, "_client", None)
    monkeypatch.setattr(get_settings(), "redis_url", "redis://127.0.0.1:1/0")
    monkeypatch.setattr(get_settings(), "login_limit_per_15min", 1)
    signup(client, "o@example.com")
    bad = {"email": "o@example.com", "password": "wrong-password-123"}
    assert [client.post("/auth/login", json=bad).status_code for _ in range(3)] == [401] * 3
    assert client.get("/health").json()["redis"] == "down"
    monkeypatch.setattr(ratelimit, "_client", None)


def test_summary_for_an_empty_business(client: TestClient) -> None:
    s = client.get("/dashboard/summary", headers=auth(signup(client, "o@example.com"))).json()
    assert D(s["sales_this_month"]) == 0
    assert s["low_stock"] == [] and s["top_customers"] == []
    assert all(D(p["sales"]) == 0 for p in s["trend"])


def test_request_id_is_echoed_when_safe(client: TestClient) -> None:
    assert (
        client.get("/health", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"]
        == "abc-123"
    )
    evil = client.get("/health", headers={"X-Request-ID": "a b\tc<script>"})
    assert evil.headers["x-request-id"] != "a b\tc<script>"


def test_production_refuses_development_secrets() -> None:
    dev = Settings(environment="production", jwt_secret=Settings.model_fields["jwt_secret"].default)
    assert {"jwt_secret", "fbr_token_key", "web_base_url"} <= set(dev.production_problems())
    ok = Settings(
        environment="production",
        jwt_secret="x" * 48,
        fbr_token_key="k" * 44,
        whatsapp_verify_token="v-123",
        whatsapp_app_secret="s-123",
        web_base_url="https://erp.example.com",
    )
    assert ok.production_problems() == []
    assert Settings(environment="development").production_problems() == []
