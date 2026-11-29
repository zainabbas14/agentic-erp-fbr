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
