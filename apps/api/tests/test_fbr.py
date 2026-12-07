"""FBR digital invoicing against the in-process mock PRAL server."""

import re
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from fbr_mock.main import app as mock_app
from tests.conftest import OWNER_URL, auth, signup
from tests.test_documents import Shop
from tests.test_masters import join_as

TOKEN = "mock-token-0001"


@pytest.fixture(autouse=True)
def mock_pral() -> Iterator[TestClient]:
    from app.services.fbr import client as fbr_client

    mock = TestClient(mock_app)
    mock.post("/_mock/reset")
    fbr_client.set_http_factory(lambda: TestClient(mock_app))
    yield mock
    fbr_client.set_http_factory(None)


def owner_sql(sql: str, **params: Any) -> Any:
    eng = create_engine(OWNER_URL)
    with eng.begin() as c:
        rows = c.execute(text(sql), params)
        out = rows.all() if rows.returns_rows else None
    eng.dispose()
    return out


def make_due() -> None:
    owner_sql("UPDATE documents SET fbr_next_attempt_at = now() WHERE fbr_status = 'pending'")


def run_worker() -> int:
    from app.services.fbr.submit import run_once

    return run_once()


def fbr_shop(client: TestClient, token: str = TOKEN, email: str = "o@example.com") -> Shop:
    shop = Shop.__new__(Shop)
    if email == "o@example.com":
        shop.__init__(client)  # type: ignore[misc]
    h = shop.h()
    shop.c.patch(
        "/tenants/current",
        json={
            "ntn": "8885801-2",
            "strn": "3277876543210",
            "province": "Sindh",
            "address": "SITE, Karachi",
        },
        headers=h,
    )
    shop.c.patch(f"/products/{shop.juice}", json={"hs_code": "2009.8990"}, headers=h)
    assert (
        shop.c.put("/fbr/settings", json={"token": token, "enabled": True}, headers=h).status_code
        == 200
    )
    return shop


def post_invoice(
    shop: Shop, party: str | None = None, lines: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    d = shop.create(
        "sales_invoice", party or shop.reg, lines or [{"product_id": shop.rice, "qty": "2"}]
    ).json()
    r = shop.act(d["id"], "post")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def doc(shop: Shop, doc_id: str) -> dict[str, Any]:
    body: dict[str, Any] = shop.c.get(f"/documents/{doc_id}", headers=shop.h()).json()
    return body


# ---------------------------------------------------------------- happy path & mapping


def test_posted_invoice_is_queued_then_accepted(client: TestClient, mock_pral: TestClient) -> None:
    shop = fbr_shop(client)
    inv = post_invoice(shop)
    assert inv["fbr_status"] == "pending" and inv["fbr_invoice_number"] is None

    assert run_worker() == 1
    done = doc(shop, inv["id"])
    assert done["fbr_status"] == "accepted"
    assert re.fullmatch(r"8885801DI\d+", done["fbr_invoice_number"])
    assert done["fbr_attempts"] == 1

    sent = mock_pral.get("/_mock/invoices").json()[0]["invoice"]
    assert sent["sellerNTNCNIC"] == "8885801"  # check digit stripped: PRAL wants 7 digits
    assert sent["buyerNTNCNIC"] == "1234567" and sent["buyerRegistrationType"] == "Registered"
    assert sent["invoiceRefNo"] == inv["number"] and sent["scenarioId"] == "SN001"
    item = sent["items"][0]
    assert (item["hsCode"], item["rate"], item["saleType"]) == (
        "1006.3010",
        "18%",
        "Goods at standard rate (default)",
    )
    assert (item["valueSalesExcludingST"], item["salesTaxApplicable"], item["totalValues"]) == (
        2000.0,
        360.0,
        2360.0,
    )

    log = shop.c.get(f"/documents/{inv['id']}/fbr/attempts", headers=shop.h()).json()
    assert [a["outcome"] for a in log] == ["accepted"] and log[0]["request"]["items"][0][
        "hsCode"
    ] == "1006.3010"
    assert run_worker() == 0  # nothing left


def test_unregistered_and_third_schedule_mapping(client: TestClient, mock_pral: TestClient) -> None:
    shop = fbr_shop(client)
    post_invoice(
        shop,
        shop.walkin,
        [{"product_id": shop.rice, "qty": "1"}, {"product_id": shop.juice, "qty": "10"}],
    )
    run_worker()
    sent = mock_pral.get("/_mock/invoices").json()[0]["invoice"]
    assert sent["buyerRegistrationType"] == "Unregistered" and sent["buyerNTNCNIC"] == ""
    assert sent["buyerProvince"] == "SINDH"  # walk-in buyer: seller's province
    assert sent["scenarioId"] == "SN002"
    rice, juice = sent["items"]
    assert rice["furtherTax"] == 40.0
    assert (
        juice["saleType"] == "3rd Schedule Goods"
        and juice["fixedNotifiedValueOrRetailPrice"] == 1180.0
    )


def test_production_mode_sends_no_scenario_and_uses_live_endpoint(
    client: TestClient, mock_pral: TestClient
) -> None:
    shop = fbr_shop(client)
    shop.c.put("/fbr/settings", json={"environment": "production"}, headers=shop.h())
    inv = post_invoice(shop)
    run_worker()
    log = shop.c.get(f"/documents/{inv['id']}/fbr/attempts", headers=shop.h()).json()
    assert log[0]["endpoint"] == "postinvoicedata" and "scenarioId" not in log[0]["request"]


def test_fbr_disabled_queues_nothing(client: TestClient) -> None:
    shop = Shop(client)
    d = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()
    assert shop.act(d["id"], "post").json()["fbr_status"] is None
    assert run_worker() == 0


# ---------------------------------------------------------------- pre-flight


def test_preflight_blocks_posting_what_fbr_would_reject(client: TestClient) -> None:
    shop = fbr_shop(client)
    shop.c.patch(f"/products/{shop.rice}", json={"hs_code": None}, headers=shop.h())
    d = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()
    r = shop.act(d["id"], "post")
    assert r.status_code == 422 and "HS code missing [0019]" in r.json()["detail"]
    assert doc(shop, d["id"])["status"] == "draft"  # nothing posted, no number used

    v = shop.c.post(f"/documents/{d['id']}/fbr/validate", headers=shop.h()).json()
    assert v["valid"] is False and v["outcome"] == "preflight"


def test_validate_draft_with_fbr(client: TestClient) -> None:
    shop = fbr_shop(client)
    d = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()
    v = shop.c.post(f"/documents/{d['id']}/fbr/validate", headers=shop.h()).json()
    assert v == {
        "valid": True,
        "outcome": "accepted",
        "errors": [],
        "message": "FBR would accept this invoice",
    }
    assert doc(shop, d["id"])["status"] == "draft"


# ---------------------------------------------------------------- failure modes


def test_outage_retries_with_backoff_then_succeeds(
    client: TestClient, mock_pral: TestClient
) -> None:
    shop = fbr_shop(client)
    inv = post_invoice(shop)
    mock_pral.post("/_mock/outage", json={"count": 2, "status": 503})

    run_worker()
    first = doc(shop, inv["id"])
    assert first["fbr_status"] == "pending" and first["fbr_attempts"] == 1
    assert "503" in first["fbr_errors"][0]["message"]
    assert run_worker() == 0  # backing off: not due yet

    make_due()
    run_worker()
    make_due()
    run_worker()
    final = doc(shop, inv["id"])
    assert final["fbr_status"] == "accepted" and final["fbr_attempts"] == 3
    outcomes = [
        a["outcome"]
        for a in shop.c.get(f"/documents/{inv['id']}/fbr/attempts", headers=shop.h()).json()
    ]
    assert outcomes == ["accepted", "retry", "retry"]


def test_gives_up_after_max_attempts_then_manual_retry(
    client: TestClient, mock_pral: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "fbr_max_attempts", 2)
    shop = fbr_shop(client)
    inv = post_invoice(shop)
    mock_pral.post("/_mock/outage", json={"count": 5, "status": 502})
    run_worker()
    make_due()
    run_worker()
    assert doc(shop, inv["id"])["fbr_status"] == "failed"

    mock_pral.post("/_mock/outage", json={"count": 0})
    sales = join_as(client, shop.o, "s@example.com", "sales")
    assert shop.c.post(f"/documents/{inv['id']}/fbr/retry", headers=auth(sales)).status_code == 403
    assert (
        shop.c.post(f"/documents/{inv['id']}/fbr/retry", headers=shop.h()).json()["fbr_status"]
        == "pending"
    )
    run_worker()
    assert doc(shop, inv["id"])["fbr_status"] == "accepted"


def test_refused_token_fails_fast_until_fixed(client: TestClient) -> None:
    shop = fbr_shop(client, token="not-a-valid-token")
    inv = post_invoice(shop)
    run_worker()
    d = doc(shop, inv["id"])
    assert d["fbr_status"] == "failed" and d["fbr_attempts"] == 1  # no pointless retries
    assert "401" in d["fbr_errors"][0]["message"]

    shop.c.put("/fbr/settings", json={"token": TOKEN}, headers=shop.h())
    shop.c.post(f"/documents/{inv['id']}/fbr/retry", headers=shop.h())
    run_worker()
    assert doc(shop, inv["id"])["fbr_status"] == "accepted"


def test_rejection_is_recorded_and_not_retried(client: TestClient) -> None:
    shop = fbr_shop(client)
    inv = post_invoice(shop)
    # Simulate a bug that corrupts the tax on a posted line: FBR's arithmetic check fails.
    owner_sql("UPDATE document_lines SET sales_tax = 1 WHERE document_id = :d", d=inv["id"])
    run_worker()
    d = doc(shop, inv["id"])
    assert d["fbr_status"] == "rejected"
    assert d["fbr_errors"][-1]["code"] == "0102" and d["fbr_errors"][-1]["item"] == "1"
    make_due()
    assert run_worker() == 0
    assert shop.c.post(f"/documents/{inv['id']}/fbr/retry", headers=shop.h()).status_code == 409


# ---------------------------------------------------------------- settings & security


def test_token_is_encrypted_and_never_returned(client: TestClient) -> None:
    shop = fbr_shop(client)
    s = shop.c.get("/fbr/settings", headers=shop.h()).json()
    assert s == {
        "enabled": True,
        "environment": "sandbox",
        "token_hint": "…0001",
        "api_base": s["api_base"],
        "using_mock": True,
    }
    stored = owner_sql("SELECT fbr_token_encrypted FROM tenants")[0][0]
    assert TOKEN not in stored

    from app.core.crypto import decrypt

    assert decrypt(stored) == TOKEN


def test_settings_rules(client: TestClient) -> None:
    o = signup(client, "x@example.com")
    r = client.put("/fbr/settings", json={"enabled": True}, headers=auth(o))
    assert r.status_code == 422  # can't enable without a token
    acct = join_as(client, o, "a@example.com", "accountant")
    assert client.put("/fbr/settings", json={"token": TOKEN}, headers=auth(acct)).status_code == 403


def test_attempt_log_is_append_only(client: TestClient, app_engine: Any) -> None:
    shop = fbr_shop(client)
    post_invoice(shop)
    run_worker()
    with pytest.raises(Exception, match="permission denied"), app_engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": shop.o["tenant_id"]})
        c.execute(text("DELETE FROM fbr_attempts"))


# ---------------------------------------------------------------- worker across tenants


def test_worker_serves_every_tenant_under_its_own_rls(
    client: TestClient, mock_pral: TestClient
) -> None:
    a = fbr_shop(client)
    b = Shop.__new__(Shop)
    b.c = client
    b.o = signup(client, "b@example.com", "B Traders")
    h = auth(b.o)
    b.rice = client.post(
        "/products",
        json={"sku": "R", "name": "R", "hs_code": "1006.3010", "sale_price": "10"},
        headers=h,
    ).json()["id"]
    b.reg = client.post(
        "/parties",
        json={"code": "C", "name": "C", "registration_type": "registered", "ntn": "5555555"},
        headers=h,
    ).json()["id"]
    client.post(
        "/stock/movements",
        json={"kind": "opening", "lines": [{"product_id": b.rice, "qty": "5", "unit_cost": "1"}]},
        headers=h,
    )
    client.patch(
        "/tenants/current",
        json={"ntn": "7777777", "province": "Punjab", "address": "Lahore"},
        headers=h,
    )
    client.put("/fbr/settings", json={"token": "mock-b-token", "enabled": True}, headers=h)

    ia, ib = post_invoice(a), post_invoice(b)
    assert run_worker() == 2
    assert doc(a, ia["id"])["fbr_invoice_number"].startswith("8885801DI")
    assert doc(b, ib["id"])["fbr_invoice_number"].startswith("7777777DI")
    # Each tenant sees only its own queue.
    assert [d["id"] for d in client.get("/fbr/submissions", headers=a.h()).json()["items"]] == [
        ia["id"]
    ]


def test_parallel_workers_never_send_the_same_invoice_twice(
    client: TestClient, mock_pral: TestClient
) -> None:
    shop = fbr_shop(client)
    for _ in range(6):
        post_invoice(shop, lines=[{"product_id": shop.rice, "qty": "1"}])
    threads = [threading.Thread(target=run_worker) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    sent = mock_pral.get("/_mock/invoices").json()
    assert len(sent) == 6 and len({s["invoice"]["invoiceRefNo"] for s in sent}) == 6
    assert client.get("/fbr/summary", headers=shop.h()).json() == {
        "pending": 0,
        "accepted": 6,
        "rejected": 0,
        "failed": 0,
    }


def test_attempt_log_isolated_between_tenants(client: TestClient, app_engine: Any) -> None:
    a = fbr_shop(client)
    post_invoice(a)
    run_worker()
    other = signup(client, "z@example.com", "Other Co")
    with app_engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": other["tenant_id"]})
        assert c.scalar(text("SELECT count(*) FROM fbr_attempts")) == 0
        # And the claim function hands out ids only: no tenant data leaks through it.
        assert c.execute(text("SELECT * FROM fbr_claim_due(10, 1)")).all() == []
