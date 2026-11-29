"""End-to-end document chains through the API."""

import threading
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import auth, signup
from tests.test_masters import join_as

Tok = dict[str, Any]


class Shop:
    """A business with stock, a registered and an unregistered customer, and a supplier."""

    def __init__(self, client: TestClient) -> None:
        self.c = client
        self.o = signup(client, "o@example.com")
        h = auth(self.o)
        self.rice = client.post(
            "/products",
            json={
                "sku": "RICE",
                "name": "Rice 5kg",
                "hs_code": "1006.3010",
                "uom": "KG",
                "sale_price": "1000",
                "purchase_price": "800",
            },
            headers=h,
        ).json()["id"]
        self.juice = client.post(
            "/products",
            json={
                "sku": "JUICE",
                "name": "Juice 1L",
                "uom": "Liter",
                "sale_type": "third_schedule",
                "sale_price": "90",
                "retail_price": "118",
            },
            headers=h,
        ).json()["id"]
        self.reg = client.post(
            "/parties",
            json={
                "code": "C-REG",
                "name": "Registered Mart",
                "registration_type": "registered",
                "ntn": "1234567",
                "strn": "1234567890123",
                "payment_terms_days": 30,
            },
            headers=h,
        ).json()["id"]
        self.walkin = client.post(
            "/parties", json={"code": "C-WALK", "name": "Walk-in"}, headers=h
        ).json()["id"]
        self.supp = client.post(
            "/parties",
            json={
                "code": "S1",
                "name": "Rice Mill",
                "is_customer": False,
                "is_supplier": True,
                "registration_type": "registered",
                "ntn": "7654321",
            },
            headers=h,
        ).json()["id"]
        client.post(
            "/stock/movements",
            json={
                "kind": "opening",
                "lines": [
                    {"product_id": self.rice, "qty": "100", "unit_cost": "800"},
                    {"product_id": self.juice, "qty": "50", "unit_cost": "60"},
                ],
            },
            headers=h,
        )

    def h(self, tok: Tok | None = None) -> dict[str, str]:
        return auth(tok or self.o)

    def create(
        self, doc_type: str, party: str, lines: list[dict[str, Any]], tok: Tok | None = None
    ) -> Any:
        return self.c.post(
            "/documents",
            json={"doc_type": doc_type, "party_id": party, "lines": lines},
            headers=self.h(tok),
        )

    def act(self, doc_id: str, action: str, body: Any = None, tok: Tok | None = None) -> Any:
        return self.c.post(f"/documents/{doc_id}/{action}", json=body, headers=self.h(tok))

    def convert(self, doc_id: str, to: str) -> Any:
        r = self.act(doc_id, "convert", {"to": to})
        assert r.status_code == 201, r.text
        return r.json()

    def on_hand(self, pid: str) -> D:
        return D(self.c.get(f"/products/{pid}", headers=self.h()).json()["on_hand"])

    def balance(self, party: str) -> D:
        return D(
            self.c.get(f"/reports/statement/{party}", headers=self.h()).json()["closing_balance"]
        )


@pytest.fixture
def shop(client: TestClient) -> Shop:
    return Shop(client)


# ---------------------------------------------------------------- sales chain


def test_full_sales_chain(shop: Shop) -> None:
    qt = shop.create("quotation", shop.reg, [{"product_id": shop.rice, "qty": "10"}]).json()
    assert qt["status"] == "draft" and qt["number"] is None and qt["total"] == "11800.00"
    qt = shop.act(qt["id"], "issue").json()
    assert qt["status"] == "open" and qt["number"].startswith("QT-")

    so = shop.convert(qt["id"], "sales_order")
    so = shop.act(so["id"], "issue").json()
    assert so["status"] == "open"
    assert shop.c.get(f"/documents/{qt['id']}", headers=shop.h()).json()["status"] == "closed"

    # Invoice 6 of the 10 now…
    inv = shop.convert(so["id"], "sales_invoice")
    line = inv["lines"][0]
    shop.c.put(
        f"/documents/{inv['id']}",
        json={
            "party_id": shop.reg,
            "lines": [
                {"product_id": shop.rice, "qty": "6", "source_line_id": line["source_line_id"]}
            ],
        },
        headers=shop.h(),
    )
    inv = shop.act(inv["id"], "post").json()
    assert inv["status"] == "posted" and inv["number"].startswith("INV-")
    assert inv["total"] == "7080.00" and inv["party_ntn"] == "1234567"
    assert inv["due_date"] is not None  # 30-day terms applied
    assert shop.c.get(f"/documents/{so['id']}", headers=shop.h()).json()["status"] == "partial"
    assert shop.on_hand(shop.rice) == 94
    assert shop.balance(shop.reg) == D("7080.00")

    # …and the remaining 4 later: the order closes.
    inv2 = shop.convert(so["id"], "sales_invoice")
    assert D(inv2["lines"][0]["qty"]) == 4
    shop.act(inv2["id"], "post")
    so_now = shop.c.get(f"/documents/{so['id']}", headers=shop.h()).json()
    assert so_now["status"] == "closed" and len(so_now["children"]) == 2
    assert "convert:sales_invoice" not in so_now["allowed_actions"]


def test_cannot_invoice_more_than_ordered(shop: Shop) -> None:
    so = shop.create("sales_order", shop.reg, [{"product_id": shop.rice, "qty": "5"}]).json()
    shop.act(so["id"], "issue")
    a, b = shop.convert(so["id"], "sales_invoice"), shop.convert(so["id"], "sales_invoice")
    assert shop.act(a["id"], "post").status_code == 200
    r = shop.act(b["id"], "post")  # second draft for the same 5 units
    # The first invoice closed the order, so the second is refused outright.
    assert r.status_code == 409 and "closed" in r.json()["detail"]
    assert shop.on_hand(shop.rice) == 95  # the failed post moved nothing


def test_further_tax_for_unregistered_and_third_schedule(shop: Shop) -> None:
    inv = shop.create(
        "sales_invoice",
        shop.walkin,
        [{"product_id": shop.rice, "qty": "2"}, {"product_id": shop.juice, "qty": "10"}],
    ).json()
    rice, juice = inv["lines"]
    assert (rice["sales_tax"], rice["further_tax"]) == ("360.00", "80.00")  # 18% + 4%
    assert (juice["value_excl_tax"], juice["sales_tax"], juice["further_tax"]) == (
        "900.00",
        "180.00",
        "0.00",
    )
    assert inv["total"] == str(D("2000") + D("360") + D("80") + D("900") + D("180")) + ".00"


def test_further_tax_rate_is_a_setting(shop: Shop) -> None:
    shop.c.patch("/tenants/current", json={"further_tax_rate": "3"}, headers=shop.h())
    inv = shop.create("sales_invoice", shop.walkin, [{"product_id": shop.rice, "qty": "1"}]).json()
    assert inv["lines"][0]["further_tax"] == "30.00"


def test_invoice_insufficient_stock_rolls_back_everything(shop: Shop) -> None:
    inv = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1000"}]).json()
    r = shop.act(inv["id"], "post")
    assert r.status_code == 409 and "Not enough stock" in r.json()["detail"]
    after = shop.c.get(f"/documents/{inv['id']}", headers=shop.h()).json()
    assert after["status"] == "draft" and after["number"] is None
    assert shop.balance(shop.reg) == 0
    # The number wasn't burnt: the next invoice still gets 000001.
    ok = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()
    assert shop.act(ok["id"], "post").json()["number"].endswith("-000001")


def test_posted_documents_are_immutable(shop: Shop) -> None:
    inv = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()
    shop.act(inv["id"], "post")
    r = shop.c.put(
        f"/documents/{inv['id']}",
        json={"party_id": shop.reg, "lines": [{"product_id": shop.rice, "qty": "2"}]},
        headers=shop.h(),
    )
    assert r.status_code == 409
    assert shop.c.delete(f"/documents/{inv['id']}", headers=shop.h()).status_code == 409
    assert shop.act(inv["id"], "post").status_code == 409


def test_party_snapshot_survives_master_data_edits(shop: Shop) -> None:
    inv = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()
    shop.act(inv["id"], "post")
    shop.c.patch(
        f"/parties/{shop.reg}", json={"name": "Renamed Mart", "ntn": "9999999"}, headers=shop.h()
    )
    shop.c.patch(
        f"/products/{shop.rice}", json={"name": "Renamed rice", "sale_price": "5"}, headers=shop.h()
    )
    again = shop.c.get(f"/documents/{inv['id']}", headers=shop.h()).json()
    assert (again["party_name"], again["party_ntn"]) == ("Registered Mart", "1234567")
    assert (
        again["lines"][0]["description"] == "Rice 5kg"
        and again["lines"][0]["unit_price"] == "1000.0000"
    )


def test_credit_limit_blocks_then_override(shop: Shop) -> None:
    shop.c.patch(f"/parties/{shop.reg}", json={"credit_limit": "5000"}, headers=shop.h())
    inv = shop.create(
        "sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "5"}]
    ).json()  # 5900
    r = shop.act(inv["id"], "post")
    assert r.status_code == 409 and "credit limit" in r.json()["detail"]
    sales = join_as(shop.c, shop.o, "s@example.com", "sales")
    assert (
        shop.act(inv["id"], "post", {"override_credit_limit": True}, tok=sales).status_code == 403
    )
    assert shop.act(inv["id"], "post", {"override_credit_limit": True}).status_code == 200


def test_credit_note_returns_stock_at_original_cost_and_settles_invoice(shop: Shop) -> None:
    inv = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "10"}]).json()
    inv = shop.act(inv["id"], "post").json()
    cn = shop.convert(inv["id"], "credit_note")
    assert cn["reference"] == inv["number"]
    line = cn["lines"][0]
    # Price can't be changed on a credit note; only the quantity.
    shop.c.put(
        f"/documents/{cn['id']}",
        json={
            "party_id": shop.reg,
            "lines": [
                {
                    "product_id": shop.rice,
                    "qty": "3",
                    "unit_price": "1",
                    "source_line_id": line["source_line_id"],
                }
            ],
        },
        headers=shop.h(),
    )
    cn = shop.act(cn["id"], "post").json()
    assert cn["total"] == "3540.00" and cn["lines"][0]["unit_price"] == "1000.0000"
    assert shop.on_hand(shop.rice) == 93
    moves = shop.c.get("/stock/movements?limit=1", headers=shop.h()).json()["items"]
    assert moves[0]["kind"] == "receipt" and D(moves[0]["unit_cost"]) == 800

    inv_now = shop.c.get(f"/documents/{inv['id']}", headers=shop.h()).json()
    assert inv_now["outstanding"] == "8260.00"  # 11800 - 3540
    assert shop.balance(shop.reg) == D("8260.00")
    # Can't credit more than was invoiced.
    cn2 = shop.convert(inv["id"], "credit_note")
    assert D(cn2["lines"][0]["qty"]) == 7


def test_sales_role_cannot_issue_credit_notes(shop: Shop) -> None:
    sales = join_as(shop.c, shop.o, "s@example.com", "sales")
    inv = shop.create(
        "sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}], tok=sales
    ).json()
    assert shop.act(inv["id"], "post", tok=sales).status_code == 200
    r = shop.c.post(
        f"/documents/{inv['id']}/convert", json={"to": "credit_note"}, headers=auth(sales)
    )
    assert r.status_code == 403
    po = shop.create(
        "purchase_order", shop.supp, [{"product_id": shop.rice, "qty": "1"}], tok=sales
    )
    assert po.status_code == 403


def test_wrong_party_kind_rejected(shop: Shop) -> None:
    r = shop.create("sales_invoice", shop.supp, [{"product_id": shop.rice, "qty": "1"}])
    assert r.status_code == 400 and "customer" in r.json()["detail"]
    r = shop.create("purchase_order", shop.walkin, [{"product_id": shop.rice, "qty": "1"}])
    assert r.status_code == 400 and "supplier" in r.json()["detail"]


# ---------------------------------------------------------------- purchase chain


def test_full_purchase_chain(shop: Shop) -> None:
    po = shop.create(
        "purchase_order", shop.supp, [{"product_id": shop.rice, "qty": "50", "unit_price": "820"}]
    ).json()
    assert po["lines"][0]["further_tax"] == "0.00"
    po = shop.act(po["id"], "issue").json()

    grn = shop.convert(po["id"], "goods_receipt")
    shop.c.put(
        f"/documents/{grn['id']}",
        json={
            "party_id": shop.supp,
            "lines": [
                {
                    "product_id": shop.rice,
                    "qty": "30",
                    "source_line_id": grn["lines"][0]["source_line_id"],
                }
            ],
        },
        headers=shop.h(),
    )
    grn = shop.act(grn["id"], "post").json()
    assert shop.on_hand(shop.rice) == 130
    assert shop.c.get(f"/documents/{po['id']}", headers=shop.h()).json()["status"] == "partial"
    level = shop.c.get(f"/stock/levels?product_id={shop.rice}", headers=shop.h()).json()[0]
    assert D(level["avg_cost"]) == D("804.6154")  # (100*800 + 30*820) / 130

    bill = shop.convert(grn["id"], "purchase_bill")
    bill = shop.act(bill["id"], "post").json()
    assert bill["total"] == "29028.00"  # 30 * 820 * 1.18
    assert shop.on_hand(shop.rice) == 130  # bill from a GRN doesn't receive again
    assert shop.c.get(f"/documents/{grn['id']}", headers=shop.h()).json()["status"] == "closed"
    assert shop.balance(shop.supp) == D("-29028.00")  # we owe the supplier


def test_direct_bill_receives_stock(shop: Shop) -> None:
    bill = shop.create(
        "purchase_bill", shop.supp, [{"product_id": shop.rice, "qty": "10", "unit_price": "790"}]
    ).json()
    shop.act(bill["id"], "post")
    assert shop.on_hand(shop.rice) == 110


def test_cancel_open_order(shop: Shop) -> None:
    po = shop.act(
        shop.create("purchase_order", shop.supp, [{"product_id": shop.rice, "qty": "1"}]).json()[
            "id"
        ],
        "issue",
    ).json()
    assert shop.act(po["id"], "cancel").json()["status"] == "cancelled"
    r = shop.c.post(
        f"/documents/{po['id']}/convert", json={"to": "goods_receipt"}, headers=shop.h()
    )
    assert r.status_code == 409


# ---------------------------------------------------------------- payments & reports


def test_receipt_allocation_and_statement(shop: Shop) -> None:
    a = shop.act(
        shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()[
            "id"
        ],
        "post",
    ).json()
    b = shop.act(
        shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "2"}]).json()[
            "id"
        ],
        "post",
    ).json()
    out = shop.c.get(
        f"/documents/outstanding?party_id={shop.reg}&direction=in", headers=shop.h()
    ).json()
    assert [d["number"] for d in out] == [a["number"], b["number"]]

    r = shop.c.post(
        "/payments",
        json={
            "direction": "in",
            "party_id": shop.reg,
            "amount": "5000",
            "method": "cash",
            "allocations": [
                {"document_id": a["id"], "amount": "1180"},
                {"document_id": b["id"], "amount": "2000"},
            ],
        },
        headers=shop.h(),
    )
    assert r.status_code == 201, r.text
    pay = r.json()
    assert pay["number"].startswith("RCPT-") and pay["allocated"] == "3180.00"
    assert shop.c.get(f"/documents/{a['id']}", headers=shop.h()).json()["outstanding"] == "0.00"

    # Over-allocating is refused; the rest of the money can be applied later.
    over = shop.c.post(
        f"/payments/{pay['id']}/allocations",
        json={"allocations": [{"document_id": b["id"], "amount": "1000"}]},
        headers=shop.h(),
    )
    assert over.status_code == 409
    ok = shop.c.post(
        f"/payments/{pay['id']}/allocations",
        json={"allocations": [{"document_id": b["id"], "amount": "360"}]},
        headers=shop.h(),
    )
    assert ok.json()["allocated"] == "3540.00"

    st = shop.c.get(f"/reports/statement/{shop.reg}", headers=shop.h()).json()
    assert [e["kind"] for e in st["entries"]] == ["sales_invoice", "sales_invoice", "receipt"]
    assert st["closing_balance"] == "-1460.00"  # 3540 invoiced - 5000 received = in credit


def test_payment_allocation_rules(shop: Shop) -> None:
    inv = shop.act(
        shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()[
            "id"
        ],
        "post",
    ).json()
    # A supplier payment can't settle a sales invoice; another customer's receipt can't either.
    r = shop.c.post(
        "/payments",
        json={
            "direction": "out",
            "party_id": shop.supp,
            "amount": "100",
            "allocations": [{"document_id": inv["id"], "amount": "100"}],
        },
        headers=shop.h(),
    )
    assert r.status_code == 400
    r = shop.c.post(
        "/payments",
        json={
            "direction": "in",
            "party_id": shop.walkin,
            "amount": "100",
            "allocations": [{"document_id": inv["id"], "amount": "100"}],
        },
        headers=shop.h(),
    )
    assert r.status_code == 400
    assert shop.balance(shop.walkin) == 0  # the failed receipt left no ledger entry


def test_aging_buckets(shop: Shop) -> None:
    inv = shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()
    shop.c.put(
        f"/documents/{inv['id']}",
        json={
            "party_id": shop.reg,
            "doc_date": "2026-08-01",
            "due_date": "2026-08-31",
            "lines": [{"product_id": shop.rice, "qty": "1"}],
        },
        headers=shop.h(),
    )
    shop.act(inv["id"], "post")
    rows = shop.c.get("/reports/aging?kind=receivable&as_of=2026-11-29", headers=shop.h()).json()
    assert (
        rows[0]["code"] == "C-REG"
        and rows[0]["d61_90"] == "1180.00"
        and rows[0]["total"] == "1180.00"
    )


def test_tax_registers(shop: Shop) -> None:
    inv = shop.act(
        shop.create("sales_invoice", shop.walkin, [{"product_id": shop.rice, "qty": "1"}]).json()[
            "id"
        ],
        "post",
    ).json()
    cn = shop.convert(inv["id"], "credit_note")
    shop.act(cn["id"], "post")
    bill = shop.create(
        "purchase_bill", shop.supp, [{"product_id": shop.rice, "qty": "1", "unit_price": "800"}]
    ).json()
    shop.act(bill["id"], "post")
    today = inv["doc_date"]

    out = shop.c.get(
        f"/reports/tax-register?kind=output&from={today}&to={today}", headers=shop.h()
    ).json()
    assert [r["doc_type"] for r in out["rows"]] == ["sales_invoice", "credit_note"]
    assert (out["sales_tax"], out["further_tax"]) == ("0.00", "0.00")  # fully credited

    inp = shop.c.get(
        f"/reports/tax-register?kind=input&from={today}&to={today}", headers=shop.h()
    ).json()
    assert inp["sales_tax"] == "144.00"
    csv = shop.c.get(
        f"/reports/tax-register?kind=input&from={today}&to={today}&format=csv", headers=shop.h()
    )
    assert csv.headers["content-type"].startswith("text/csv") and "Rice Mill" in csv.text


def test_concurrent_posting_numbers_are_unique_and_gap_free(shop: Shop) -> None:
    from app.main import app

    drafts = [
        shop.create("sales_invoice", shop.reg, [{"product_id": shop.rice, "qty": "1"}]).json()["id"]
        for _ in range(8)
    ]
    numbers: list[str] = []
    lock = threading.Lock()

    def worker(doc_id: str) -> None:
        with TestClient(app) as c:
            r = c.post(f"/documents/{doc_id}/post", headers=shop.h())
        with lock:
            numbers.append(r.json()["number"])

    threads = [threading.Thread(target=worker, args=(d,)) for d in drafts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(n[-6:] for n in numbers) == [f"{i:06d}" for i in range(1, 9)]


def test_partial_over_fulfilment_refused(shop: Shop) -> None:
    so = shop.create("sales_order", shop.reg, [{"product_id": shop.rice, "qty": "5"}]).json()
    shop.act(so["id"], "issue")
    drafts = []
    for _ in range(2):
        d = shop.convert(so["id"], "sales_invoice")
        shop.c.put(
            f"/documents/{d['id']}",
            json={
                "party_id": shop.reg,
                "lines": [
                    {
                        "product_id": shop.rice,
                        "qty": "3",
                        "source_line_id": d["lines"][0]["source_line_id"],
                    }
                ],
            },
            headers=shop.h(),
        )
        drafts.append(d["id"])
    assert shop.act(drafts[0], "post").status_code == 200
    r = shop.act(drafts[1], "post")
    assert r.status_code == 409 and "only 2 of Rice 5kg is left" in r.json()["detail"]
