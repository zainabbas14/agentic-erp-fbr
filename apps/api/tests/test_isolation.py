"""Cross-tenant isolation. These go below the API and talk to Postgres directly as the
app role, proving the database itself refuses to leak data even if app code forgets a
WHERE clause."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import auth, signup


def _as(conn: Any, tenant: str | None, user: str | None = None) -> None:
    conn.execute(
        text("SELECT set_config('app.tenant_id', :t, true), set_config('app.user_id', :u, true)"),
        {"t": tenant or "", "u": user or ""},
    )


@pytest.fixture
def two_tenants(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    a = signup(client, "a@example.com", "A Co")
    b = signup(client, "b@example.com", "B Co")
    client.patch("/tenants/current", json={"ntn": "1111111"}, headers=auth(a))
    return a, b


def test_no_context_sees_nothing(app_engine: Any, two_tenants: Any) -> None:
    with app_engine.begin() as c:
        for table in ("tenants", "users", "memberships", "invitations", "audit_logs"):
            assert c.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table


def test_tenant_b_cannot_read_tenant_a(app_engine: Any, two_tenants: Any) -> None:
    a, b = two_tenants
    with app_engine.begin() as c:
        _as(c, b["tenant_id"])
        assert c.scalar(text("SELECT count(*) FROM tenants")) == 1
        assert (
            c.scalar(text("SELECT count(*) FROM tenants WHERE id = :a"), {"a": a["tenant_id"]}) == 0
        )
        assert (
            c.scalar(
                text("SELECT count(*) FROM audit_logs WHERE tenant_id = :a"), {"a": a["tenant_id"]}
            )
            == 0
        )
        emails = c.scalars(text("SELECT email FROM users")).all()
        assert emails == ["b@example.com"]


def test_tenant_b_cannot_write_into_tenant_a(app_engine: Any, two_tenants: Any) -> None:
    a, b = two_tenants
    with pytest.raises(DBAPIError, match="row-level security"), app_engine.begin() as c:
        _as(c, b["tenant_id"])
        c.execute(
            text(
                "INSERT INTO invitations (id, tenant_id, email, role, token_hash, expires_at) "
                "VALUES (gen_random_uuid(), :a, 'x@x.com', 'owner', 'h', now() + interval '1 day')"
            ),
            {"a": a["tenant_id"]},
        )


def test_tenant_b_cannot_update_tenant_a(app_engine: Any, two_tenants: Any) -> None:
    a, b = two_tenants
    with app_engine.begin() as c:
        _as(c, b["tenant_id"])
        res = c.execute(
            text("UPDATE tenants SET name = 'pwned' WHERE id = :a"), {"a": a["tenant_id"]}
        )
        assert res.rowcount == 0


def test_audit_log_is_append_only(app_engine: Any, two_tenants: Any) -> None:
    a, _ = two_tenants
    with pytest.raises(DBAPIError, match="permission denied"), app_engine.begin() as c:
        _as(c, a["tenant_id"])
        c.execute(text("DELETE FROM audit_logs"))
    with pytest.raises(DBAPIError, match="permission denied"), app_engine.begin() as c:
        _as(c, a["tenant_id"])
        c.execute(text("UPDATE audit_logs SET action = 'tampered'"))


def test_app_role_has_no_rls_bypass(app_engine: Any) -> None:
    with app_engine.begin() as c:
        row = c.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
        assert tuple(row) == (False, False)


def test_api_lists_only_own_members_and_logs(client: TestClient, two_tenants: Any) -> None:
    _, b = two_tenants
    members_b = client.get("/members", headers=auth(b)).json()
    assert [m["user"]["email"] for m in members_b] == ["b@example.com"]
    logs_b = client.get("/audit-logs", headers=auth(b)).json()["items"]
    assert logs_b and all(r["changes"].get("ntn") is None for r in logs_b)


# ---------- M1 tables ----------

M1_TABLES = ("products", "parties", "warehouses", "stock_levels", "stock_movements")


def _seed_stock(client: TestClient, owner: dict[str, Any]) -> str:
    pid: str = client.post(
        "/products", json={"sku": "P1", "name": "P", "sale_price": "1"}, headers=auth(owner)
    ).json()["id"]
    client.post("/parties", json={"code": "C1", "name": "C"}, headers=auth(owner))
    client.post(
        "/stock/movements",
        json={"kind": "opening", "lines": [{"product_id": pid, "qty": "3", "unit_cost": "1"}]},
        headers=auth(owner),
    )
    return pid


def test_m1_tables_isolated(client: TestClient, app_engine: Any, two_tenants: Any) -> None:
    a, b = two_tenants
    _seed_stock(client, a)
    with app_engine.begin() as c:
        for table in M1_TABLES:
            assert c.scalar(text(f"SELECT count(*) FROM {table}")) == 0, (
                f"{table} leaks w/o context"
            )
        _as(c, b["tenant_id"])
        for table in M1_TABLES:
            n = c.scalar(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id = :a"), {"a": a["tenant_id"]}
            )
            assert n == 0, f"{table} leaks across tenants"
    # And through the API.
    assert client.get("/products", headers=auth(b)).json()["total"] == 0
    assert client.get("/stock/levels", headers=auth(b)).json() == []


def test_cannot_post_stock_against_another_tenants_product(
    client: TestClient, app_engine: Any, two_tenants: Any
) -> None:
    a, b = two_tenants
    pid_a = _seed_stock(client, a)
    # API: B can't even see A's product.
    r = client.post(
        "/stock/movements",
        json={"kind": "opening", "lines": [{"product_id": pid_a, "qty": "1", "unit_cost": "1"}]},
        headers=auth(b),
    )
    assert r.status_code == 404
    # DB: even with a guessed UUID, the composite FK (tenant_id, product_id) refuses it.
    wh_b = client.get("/warehouses", headers=auth(b)).json()[0]["id"]
    with pytest.raises(DBAPIError, match="fk_stock_levels_product"), app_engine.begin() as c:
        _as(c, b["tenant_id"])
        c.execute(
            text(
                "INSERT INTO stock_levels (tenant_id, product_id, warehouse_id, qty) "
                "VALUES (:b, :p, :w, 1)"
            ),
            {"b": b["tenant_id"], "p": pid_a, "w": wh_b},
        )


def test_stock_ledger_is_append_only(client: TestClient, app_engine: Any, two_tenants: Any) -> None:
    a, _ = two_tenants
    _seed_stock(client, a)
    with pytest.raises(DBAPIError, match="permission denied"), app_engine.begin() as c:
        _as(c, a["tenant_id"])
        c.execute(text("UPDATE stock_movements SET qty = 1000"))


def test_negative_stock_blocked_by_database(
    client: TestClient, app_engine: Any, two_tenants: Any
) -> None:
    a, _ = two_tenants
    _seed_stock(client, a)
    with pytest.raises(DBAPIError, match="non_negative"), app_engine.begin() as c:
        _as(c, a["tenant_id"])
        c.execute(text("UPDATE stock_levels SET qty = -1"))


# ---------- M2 tables ----------

M2_TABLES = (
    "documents",
    "document_lines",
    "document_sequences",
    "payments",
    "payment_allocations",
    "ledger_entries",
)


def test_m2_tables_isolated(client: TestClient, app_engine: Any, two_tenants: Any) -> None:
    from tests.test_documents import Shop

    a, b = two_tenants
    client.post("/auth/logout")
    shop = Shop.__new__(Shop)  # reuse helpers against tenant A
    shop.c, shop.o = client, a
    pid = _seed_stock(client, a)
    cust = client.get("/parties", headers=auth(a)).json()["items"][0]["id"]
    inv = shop.create("sales_invoice", cust, [{"product_id": pid, "qty": "1"}]).json()
    shop.act(inv["id"], "post")
    client.post(
        "/payments",
        json={
            "direction": "in",
            "party_id": cust,
            "amount": "1",
            "allocations": [{"document_id": inv["id"], "amount": "1"}],
        },
        headers=auth(a),
    )
    with app_engine.begin() as c:
        _as(c, b["tenant_id"])
        for table in M2_TABLES:
            n = c.scalar(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id = :a"), {"a": a["tenant_id"]}
            )
            assert n == 0, f"{table} leaks across tenants"
    assert client.get(f"/documents/{inv['id']}", headers=auth(b)).status_code == 404
    assert client.get("/documents", headers=auth(b)).json()["total"] == 0


def test_ledger_and_allocations_are_append_only(
    client: TestClient, app_engine: Any, two_tenants: Any
) -> None:
    a, _ = two_tenants
    for table in ("ledger_entries", "payment_allocations"):
        with pytest.raises(DBAPIError, match="permission denied"), app_engine.begin() as c:
            _as(c, a["tenant_id"])
            c.execute(text(f"DELETE FROM {table}"))
