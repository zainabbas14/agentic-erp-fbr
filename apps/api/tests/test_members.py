from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import auth, signup

PW = "correct-horse-battery"


def invite(client: TestClient, owner: dict[str, Any], email: str, role: str) -> dict[str, Any]:
    r = client.post("/members/invites", json={"email": email, "role": role}, headers=auth(owner))
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def test_invite_new_user_flow(client: TestClient) -> None:
    owner = signup(client, "owner@example.com")
    inv = invite(client, owner, "Sales@Example.com", "sales")
    assert inv["invite_url"].endswith(inv["token"])

    r = client.post(
        "/auth/accept-invite",
        json={"token": inv["token"], "full_name": "Sara Sales", "password": PW},
    )
    assert r.status_code == 200, r.text
    sales = r.json()
    assert sales["role"] == "sales" and sales["tenant_id"] == owner["tenant_id"]

    members = client.get("/members", headers=auth(owner)).json()
    assert {m["user"]["email"]: m["role"] for m in members} == {
        "owner@example.com": "owner",
        "sales@example.com": "sales",
    }
    # Single use.
    again = client.post("/auth/accept-invite", json={"token": inv["token"], "password": PW})
    assert again.status_code == 400


def test_invite_existing_user_needs_their_password(client: TestClient) -> None:
    owner = signup(client, "owner@example.com", "A Co")
    signup(client, "existing@example.com", "Their Own Co")
    inv = invite(client, owner, "existing@example.com", "accountant")

    bad = client.post(
        "/auth/accept-invite", json={"token": inv["token"], "password": "wrong-pass-123"}
    )
    assert bad.status_code == 401
    ok = client.post("/auth/accept-invite", json={"token": inv["token"], "password": PW})
    assert ok.status_code == 200
    me = client.get("/me", headers=auth(ok.json())).json()
    assert {x["tenant"]["name"] for x in me["tenants"]} == {"A Co", "Their Own Co"}


def test_tampered_or_revoked_invite(client: TestClient) -> None:
    owner = signup(client, "owner@example.com")
    inv = invite(client, owner, "x@example.com", "viewer")
    tampered = inv["token"][:-4] + "AAAA"
    r = client.post(
        "/auth/accept-invite", json={"token": tampered, "full_name": "X Y", "password": PW}
    )
    assert r.status_code == 400

    assert client.delete(f"/members/invites/{inv['id']}", headers=auth(owner)).status_code == 204
    r = client.post(
        "/auth/accept-invite", json={"token": inv["token"], "full_name": "X Y", "password": PW}
    )
    assert r.status_code == 400


def test_role_guards(client: TestClient) -> None:
    owner = signup(client, "owner@example.com")
    inv = invite(client, owner, "v@example.com", "viewer")
    viewer = client.post(
        "/auth/accept-invite", json={"token": inv["token"], "full_name": "Vee", "password": PW}
    ).json()

    assert client.get("/members", headers=auth(viewer)).status_code == 200
    r = client.post(
        "/members/invites", json={"email": "z@example.com", "role": "owner"}, headers=auth(viewer)
    )
    assert r.status_code == 403
    assert client.get("/audit-logs", headers=auth(viewer)).status_code == 403
    assert (
        client.patch("/tenants/current", json={"ntn": "1234567"}, headers=auth(viewer)).status_code
        == 403
    )


def test_demotion_applies_immediately(client: TestClient) -> None:
    owner = signup(client, "owner@example.com")
    inv = invite(client, owner, "o2@example.com", "owner")
    second = client.post(
        "/auth/accept-invite", json={"token": inv["token"], "full_name": "Two", "password": PW}
    ).json()
    members = client.get("/members", headers=auth(owner)).json()
    second_m = next(m for m in members if m["user"]["email"] == "o2@example.com")

    client.patch(f"/members/{second_m['id']}", json={"role": "viewer"}, headers=auth(owner))
    # Same token as before, but the role is read from the DB, so they lose owner rights now.
    r = client.get("/members/invites", headers=auth(second))
    assert r.status_code == 403

    client.patch(f"/members/{second_m['id']}", json={"is_active": False}, headers=auth(owner))
    assert client.get("/me", headers=auth(second)).status_code == 401


def test_last_owner_cannot_be_removed(client: TestClient) -> None:
    owner = signup(client, "owner@example.com")
    me_m = client.get("/members", headers=auth(owner)).json()[0]
    r = client.patch(f"/members/{me_m['id']}", json={"role": "viewer"}, headers=auth(owner))
    assert r.status_code == 409
    r = client.patch(f"/members/{me_m['id']}", json={"is_active": False}, headers=auth(owner))
    assert r.status_code == 409


def test_audit_trail_records_changes_and_redacts_secrets(client: TestClient) -> None:
    owner = signup(client, "owner@example.com")
    client.patch("/tenants/current", json={"ntn": "1234567-8"}, headers=auth(owner))
    logs = client.get("/audit-logs", headers=auth(owner)).json()["items"]

    actions = [(row["entity_type"], row["action"]) for row in logs]
    assert ("tenants", "update") in actions
    assert ("users", "create") in actions
    assert ("memberships", "create") in actions

    update = next(r for r in logs if r["entity_type"] == "tenants" and r["action"] == "update")
    assert update["changes"]["ntn"] == {"from": None, "to": "1234567-8"}
    assert update["actor_user_id"] is not None

    user_create = next(r for r in logs if r["entity_type"] == "users")
    assert user_create["changes"]["password_hash"] == "[redacted]"
