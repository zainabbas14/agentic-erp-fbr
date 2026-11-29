import threading
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import auth, signup


def setup_shop(client: TestClient) -> tuple[dict[str, Any], str, str, str]:
    """Owner, one stock product, the default warehouse and a second warehouse."""
    o = signup(client, "o@example.com")
    pid = client.post(
        "/products",
        json={
            "sku": "RICE",
            "name": "Rice",
            "uom": "KG",
            "sale_price": "300",
            "reorder_level": "20",
        },
        headers=auth(o),
    ).json()["id"]
    whs = client.get("/warehouses", headers=auth(o)).json()
    assert [w["code"] for w in whs] == ["MAIN"] and whs[0]["is_default"]
    shop = client.post("/warehouses", json={"code": "shop", "name": "Saddar shop"}, headers=auth(o))
    return o, pid, whs[0]["id"], shop.json()["id"]


def post(client: TestClient, o: dict[str, Any], **body: Any) -> Any:
    return client.post("/stock/movements", json=body, headers=auth(o))


def level(client: TestClient, o: dict[str, Any], pid: str, wid: str) -> dict[str, Any] | None:
    rows = client.get(
        f"/stock/levels?product_id={pid}&warehouse_id={wid}&include_zero=true", headers=auth(o)
    ).json()
    return rows[0] if rows else None


def test_receipts_use_weighted_average_cost(client: TestClient) -> None:
    o, pid, main, _ = setup_shop(client)
    r = post(
        client, o, kind="receipt", lines=[{"product_id": pid, "qty": "100", "unit_cost": "250"}]
    )
    assert r.status_code == 201, r.text
    post(client, o, kind="receipt", lines=[{"product_id": pid, "qty": "50", "unit_cost": "280"}])
    lv = level(client, o, pid, main)
    assert lv is not None
    # (100*250 + 50*280) / 150 = 260
    assert Decimal(lv["qty"]) == 150 and Decimal(lv["avg_cost"]) == Decimal("260")
    assert Decimal(lv["value"]) == Decimal("39000.00")
    # Product list shows total on hand.
    assert client.get(f"/products/{pid}", headers=auth(o)).json()["on_hand"] == "150.000"


def test_issue_records_cost_and_cannot_go_negative(client: TestClient) -> None:
    o, pid, main, _ = setup_shop(client)
    post(client, o, kind="opening", lines=[{"product_id": pid, "qty": "10", "unit_cost": "200"}])
    r = post(client, o, kind="issue", lines=[{"product_id": pid, "qty": "4"}])
    assert r.status_code == 201
    mv = r.json()[0]
    assert Decimal(mv["qty"]) == -4 and Decimal(mv["unit_cost"]) == 200  # valued at avg cost

    r = post(client, o, kind="issue", lines=[{"product_id": pid, "qty": "7"}])
    assert r.status_code == 409 and "Not enough stock of RICE in MAIN" in r.json()["detail"]
    lv = level(client, o, pid, main)
    assert lv is not None and Decimal(lv["qty"]) == 6  # unchanged


def test_failed_multi_line_posting_is_all_or_nothing(client: TestClient) -> None:
    o, pid, main, _ = setup_shop(client)
    oil = client.post(
        "/products", json={"sku": "OIL", "name": "Oil", "sale_price": "650"}, headers=auth(o)
    ).json()["id"]
    post(client, o, kind="opening", lines=[{"product_id": pid, "qty": "5", "unit_cost": "1"}])
    post(client, o, kind="opening", lines=[{"product_id": oil, "qty": "5", "unit_cost": "1"}])
    r = post(
        client,
        o,
        kind="issue",
        lines=[{"product_id": pid, "qty": "2"}, {"product_id": oil, "qty": "99"}],
    )
    assert r.status_code == 409
    lv = level(client, o, pid, main)
    assert lv is not None and Decimal(lv["qty"]) == 5  # the valid line was rolled back too
    ledger = client.get("/stock/movements", headers=auth(o)).json()["items"]
    assert [m["kind"] for m in ledger] == ["opening", "opening"]


def test_adjustment_needs_note_and_can_be_signed(client: TestClient) -> None:
    o, pid, main, _ = setup_shop(client)
    post(client, o, kind="opening", lines=[{"product_id": pid, "qty": "10", "unit_cost": "100"}])
    r = post(client, o, kind="adjustment", lines=[{"product_id": pid, "qty": "-3"}])
    assert r.status_code == 422 and "need a note" in r.text
    r = post(
        client,
        o,
        kind="adjustment",
        note="3 bags damaged",
        lines=[{"product_id": pid, "qty": "-3"}],
    )
    assert r.status_code == 201
    lv = level(client, o, pid, main)
    assert lv is not None and Decimal(lv["qty"]) == 7


def test_input_rules(client: TestClient) -> None:
    o, pid, _, _ = setup_shop(client)
    assert (
        post(client, o, kind="receipt", lines=[{"product_id": pid, "qty": "5"}]).status_code == 422
    )  # no cost
    assert (
        post(client, o, kind="issue", lines=[{"product_id": pid, "qty": "-5"}]).status_code == 422
    )
    svc = client.post(
        "/products",
        json={"sku": "SVC", "name": "Delivery", "sale_price": "100", "track_inventory": False},
        headers=auth(o),
    ).json()["id"]
    r = post(client, o, kind="receipt", lines=[{"product_id": svc, "qty": "1", "unit_cost": "1"}])
    assert r.status_code == 400 and "not stock-tracked" in r.text


def test_transfer_moves_stock_at_source_cost(client: TestClient) -> None:
    o, pid, main, shop = setup_shop(client)
    post(client, o, kind="receipt", lines=[{"product_id": pid, "qty": "100", "unit_cost": "250"}])
    r = client.post(
        "/stock/transfers",
        json={
            "from_warehouse_id": main,
            "to_warehouse_id": shop,
            "lines": [{"product_id": pid, "qty": "30"}],
        },
        headers=auth(o),
    )
    assert r.status_code == 201, r.text
    moves = r.json()
    assert {m["kind"] for m in moves} == {"transfer_out", "transfer_in"}
    assert len({m["batch_id"] for m in moves}) == 1
    a, b = level(client, o, pid, main), level(client, o, pid, shop)
    assert a is not None and b is not None
    assert (Decimal(a["qty"]), Decimal(b["qty"])) == (70, 30)
    assert Decimal(b["avg_cost"]) == 250

    too_much = client.post(
        "/stock/transfers",
        json={
            "from_warehouse_id": shop,
            "to_warehouse_id": main,
            "lines": [{"product_id": pid, "qty": "31"}],
        },
        headers=auth(o),
    )
    assert too_much.status_code == 409


def test_low_stock_report(client: TestClient) -> None:
    o, pid, _, _ = setup_shop(client)  # reorder level 20
    post(client, o, kind="opening", lines=[{"product_id": pid, "qty": "15", "unit_cost": "1"}])
    low = client.get("/stock/levels?low_only=true", headers=auth(o)).json()
    assert [x["sku"] for x in low] == ["RICE"] and low[0]["low"] is True


def test_cannot_delete_product_or_deactivate_warehouse_holding_stock(client: TestClient) -> None:
    o, pid, main, shop = setup_shop(client)
    post(
        client,
        o,
        kind="opening",
        warehouse_id=shop,
        lines=[{"product_id": pid, "qty": "1", "unit_cost": "1"}],
    )
    assert client.delete(f"/products/{pid}", headers=auth(o)).status_code == 409
    assert (
        client.patch(f"/warehouses/{shop}", json={"is_active": False}, headers=auth(o)).status_code
        == 409
    )
    assert (
        client.patch(f"/warehouses/{main}", json={"is_active": False}, headers=auth(o)).status_code
        == 409
    )


def test_switch_default_warehouse(client: TestClient) -> None:
    o, _, _, shop = setup_shop(client)
    r = client.patch(f"/warehouses/{shop}", json={"is_default": True}, headers=auth(o))
    assert r.status_code == 200
    whs = {w["code"]: w["is_default"] for w in client.get("/warehouses", headers=auth(o)).json()}
    assert whs == {"MAIN": False, "SHOP": True}


def test_concurrent_issues_never_oversell(client: TestClient) -> None:
    """20 parallel requests each try to take 1 of the last 5 units. Exactly 5 must win."""
    o, pid, main, _ = setup_shop(client)
    post(client, o, kind="opening", lines=[{"product_id": pid, "qty": "5", "unit_cost": "1"}])

    from app.main import app

    results: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        with TestClient(app) as c:
            r = c.post(
                "/stock/movements",
                json={"kind": "issue", "lines": [{"product_id": pid, "qty": "1"}]},
                headers=auth(o),
            )
        with lock:
            results.append(r.status_code)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count(201) == 5 and results.count(409) == 15
    lv = level(client, o, pid, main)
    assert lv is not None and Decimal(lv["qty"]) == 0


def test_stock_roles(client: TestClient) -> None:
    from tests.test_masters import join_as

    o, pid, _, _ = setup_shop(client)
    sales = join_as(client, o, "s@example.com", "sales")
    r = post(
        client, sales, kind="opening", lines=[{"product_id": pid, "qty": "1", "unit_cost": "1"}]
    )
    assert r.status_code == 403
    assert client.get("/stock/levels", headers=auth(sales)).status_code == 200
