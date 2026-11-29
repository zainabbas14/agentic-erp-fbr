from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import auth, signup

PW = "correct-horse-battery"


def join_as(client: TestClient, owner: dict[str, Any], email: str, role: str) -> dict[str, Any]:
    inv = client.post(
        "/members/invites", json={"email": email, "role": role}, headers=auth(owner)
    ).json()
    r = client.post(
        "/auth/accept-invite",
        json={"token": inv["token"], "full_name": role.title(), "password": PW},
    )
    body: dict[str, Any] = r.json()
    return body


RICE = {
    "sku": "rice-5kg",
    "name": "Basmati rice 5kg",
    "hs_code": "10063010",
    "uom": "kg",
    "sale_price": "1850.00",
    "purchase_price": "1500",
}


# ---------- products ----------


def test_product_create_normalises_and_defaults(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    r = client.post("/products", json=RICE, headers=auth(o))
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["sku"] == "RICE-5KG"
    assert p["hs_code"] == "1006.3010"
    assert p["uom"] == "KG"
    assert p["sale_type"] == "standard" and p["tax_rate"] == "18.00"
    assert p["on_hand"] == "0"


def test_duplicate_sku_is_409(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    client.post("/products", json=RICE, headers=auth(o))
    r = client.post("/products", json={**RICE, "sku": "Rice-5kg"}, headers=auth(o))
    assert r.status_code == 409


@pytest.mark.parametrize(
    ("patch", "msg"),
    [
        ({"hs_code": "123"}, "HS code"),
        ({"uom": "bucket"}, "Unit must be"),
        ({"sale_type": "exempt", "tax_rate": "5"}, "0% tax rate"),
        ({"sale_type": "third_schedule"}, "retail price"),
        ({"sale_type": "reduced"}, "explicit tax rate"),
        ({"sale_price": "-1"}, "greater than or equal"),
    ],
)
def test_product_validation(client: TestClient, patch: dict[str, Any], msg: str) -> None:
    o = signup(client, "o@example.com")
    r = client.post("/products", json={**RICE, **patch}, headers=auth(o))
    assert r.status_code == 422
    assert msg in r.text


def test_patch_revalidates_whole_product(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    pid = client.post("/products", json=RICE, headers=auth(o)).json()["id"]
    # Switching to Third Schedule without an MRP must fail even though the patch is "valid".
    r = client.patch(f"/products/{pid}", json={"sale_type": "third_schedule"}, headers=auth(o))
    assert r.status_code == 422
    r = client.patch(
        f"/products/{pid}",
        json={"sale_type": "third_schedule", "retail_price": "2000"},
        headers=auth(o),
    )
    assert r.status_code == 200 and r.json()["retail_price"] == "2000.00"


def test_product_search_and_soft_delete(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    client.post("/products", json=RICE, headers=auth(o))
    client.post(
        "/products",
        json={"sku": "OIL-1L", "name": "Cooking oil", "sale_price": "650"},
        headers=auth(o),
    )
    found = client.get("/products?q=basmati", headers=auth(o)).json()
    assert found["total"] == 1 and found["items"][0]["sku"] == "RICE-5KG"
    pid = found["items"][0]["id"]
    assert client.delete(f"/products/{pid}", headers=auth(o)).status_code == 204
    assert client.get("/products", headers=auth(o)).json()["total"] == 1
    assert client.get(f"/products/{pid}", headers=auth(o)).status_code == 404


def test_master_data_roles(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    sales = join_as(client, o, "s@example.com", "sales")
    viewer = join_as(client, o, "v@example.com", "viewer")
    assert client.post("/products", json=RICE, headers=auth(sales)).status_code == 403
    assert client.get("/products", headers=auth(viewer)).status_code == 200
    # Sales can add customers; viewers can't.
    cust = {"code": "C001", "name": "Ali Store"}
    assert client.post("/parties", json=cust, headers=auth(sales)).status_code == 201
    assert (
        client.post("/parties", json={**cust, "code": "C2"}, headers=auth(viewer)).status_code
        == 403
    )


# ---------- parties ----------


def test_party_identifiers_normalised(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    r = client.post(
        "/parties",
        json={
            "code": "c001",
            "name": "Ali Traders",
            "registration_type": "registered",
            "ntn": "1234567-8",
            "strn": "32-77-8765-432-10",
            "cnic": "",
            "province": "sindh",
            "whatsapp": "0300 1234567",
            "is_supplier": True,
        },
        headers=auth(o),
    )
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["code"], p["ntn"], p["strn"], p["cnic"]) == (
        "C001",
        "1234567-8",
        "3277876543210",
        None,
    )
    assert p["province"] == "Sindh" and p["whatsapp"] == "+923001234567"
    assert p["is_customer"] and p["is_supplier"]


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ({"registration_type": "registered"}, "NTN or CNIC"),
        ({"cnic": "12345"}, "CNIC must be 13 digits"),
        ({"is_customer": False}, "customer, a supplier"),
        ({"province": "Narnia"}, "Province must be"),
        ({"phone": "12"}, "Phone number"),
    ],
)
def test_party_validation(client: TestClient, body: dict[str, Any], msg: str) -> None:
    o = signup(client, "o@example.com")
    r = client.post("/parties", json={"code": "X1", "name": "X", **body}, headers=auth(o))
    assert r.status_code == 422 and msg in r.text


def test_party_filter_by_type(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    client.post("/parties", json={"code": "C1", "name": "Cust"}, headers=auth(o))
    client.post(
        "/parties",
        json={"code": "S1", "name": "Supp", "is_customer": False, "is_supplier": True},
        headers=auth(o),
    )
    assert [
        p["code"] for p in client.get("/parties?type=supplier", headers=auth(o)).json()["items"]
    ] == ["S1"]
    assert [
        p["code"] for p in client.get("/parties?type=customer", headers=auth(o)).json()["items"]
    ] == ["C1"]


# ---------- CSV import ----------

GOOD_CSV = b"""\xef\xbb\xbfsku,name,hs_code,uom,sale_price,sale_type,tax_rate,track_inventory
RICE-5KG,Basmati rice 5kg,1006.3010,KG,1850,standard,,yes
SUGAR-1KG,Sugar 1kg,1701.9910,KG,160,standard,18,yes
DELIVERY,Delivery charge,,Numbers,250,exempt,0,no
"""

BAD_CSV = b"""sku,name,uom,sale_price,hs_code
OK-1,Fine,KG,100,
BAD-1,Bad unit,bucket,100,
BAD-2,Bad price,KG,abc,
OK-1,Duplicate,KG,100,
"""


def _upload(client: TestClient, path: str, data: bytes, token: dict[str, Any], dry: bool) -> Any:
    return client.post(
        f"{path}?dry_run={str(dry).lower()}",
        files={"file": ("items.csv", data, "text/csv")},
        headers=auth(token),
    )


def test_product_import_dry_run_then_commit(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    dry = _upload(client, "/products/import", GOOD_CSV, o, dry=True).json()
    assert dry == {"dry_run": True, "created": 3, "updated": 0, "errors": []}
    assert client.get("/products", headers=auth(o)).json()["total"] == 0  # nothing written

    done = _upload(client, "/products/import", GOOD_CSV, o, dry=False).json()
    assert (done["created"], done["updated"]) == (3, 0)
    again = _upload(client, "/products/import", GOOD_CSV, o, dry=False).json()
    assert (again["created"], again["updated"]) == (0, 3)  # idempotent: matched by SKU

    items = {p["sku"]: p for p in client.get("/products", headers=auth(o)).json()["items"]}
    assert items["DELIVERY"]["track_inventory"] is False
    assert items["DELIVERY"]["uom"] == "Numbers, pieces, units"


def test_import_with_errors_writes_nothing(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    res = _upload(client, "/products/import", BAD_CSV, o, dry=False).json()
    assert res["dry_run"] is True  # forced: errors mean no write
    by_row = {e["row"]: e for e in res["errors"]}
    assert set(by_row) == {3, 4, 5}
    assert "Unit must be" in by_row[3]["errors"][0]
    assert "duplicate sku" in by_row[5]["errors"][0]
    assert client.get("/products", headers=auth(o)).json()["total"] == 0


def test_party_import(client: TestClient) -> None:
    o = signup(client, "o@example.com")
    csv = (
        b"code,name,registration_type,ntn,cnic,is_customer,is_supplier,whatsapp\n"
        b"C1,Ali Store,unregistered,,,yes,no,03001234567\n"
        b"S1,Mill Ltd,registered,7654321,,no,yes,\n"
    )
    res = _upload(client, "/parties/import", csv, o, dry=False).json()
    assert (res["created"], res["errors"]) == (2, [])
