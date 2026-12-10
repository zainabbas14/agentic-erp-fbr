from fastapi.testclient import TestClient

from tests.conftest import auth, signup

PW = "correct-horse-battery"


def test_health(client: TestClient) -> None:
    r = client.get("/health")
    assert r.json() == {"status": "ok", "db": "ok", "redis": "ok"}
    assert len(r.headers["x-request-id"]) == 32


def test_signup_creates_owner_and_business(client: TestClient) -> None:
    t = signup(client, "Owner@Example.com", "Karachi Wholesale")
    assert t["role"] == "owner"
    me = client.get("/me", headers=auth(t)).json()
    assert me["user"]["email"] == "owner@example.com"  # normalised
    assert me["tenant"]["name"] == "Karachi Wholesale"
    assert [x["role"] for x in me["tenants"]] == ["owner"]


def test_duplicate_email_rejected(client: TestClient) -> None:
    signup(client, "a@example.com")
    r = client.post(
        "/auth/signup",
        json={"business_name": "X Co", "full_name": "Xy", "email": "A@example.com", "password": PW},
    )
    assert r.status_code == 409


def test_login_and_bad_password(client: TestClient) -> None:
    signup(client, "a@example.com")
    assert (
        client.post("/auth/login", json={"email": "a@example.com", "password": PW}).status_code
        == 200
    )
    bad = client.post("/auth/login", json={"email": "a@example.com", "password": "nope-nope-nope"})
    assert bad.status_code == 401
    ghost = client.post("/auth/login", json={"email": "ghost@example.com", "password": PW})
    assert ghost.status_code == 401
    assert bad.json() == ghost.json()  # no account enumeration


def test_requires_token(client: TestClient) -> None:
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_refresh_via_cookie_and_body(client: TestClient) -> None:
    t = signup(client, "a@example.com")
    # TestClient keeps the httpOnly cookie from signup.
    r = client.post("/auth/refresh")
    assert r.status_code == 200
    client.cookies.clear()
    r = client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r.status_code == 200
    # Access token can't be used as a refresh token.
    client.cookies.clear()
    r = client.post("/auth/refresh", json={"refresh_token": t["access_token"]})
    assert r.status_code == 401


def test_logout_all_revokes_every_token(client: TestClient) -> None:
    t = signup(client, "a@example.com")
    assert client.post("/auth/logout-all", headers=auth(t)).status_code == 204
    assert client.get("/me", headers=auth(t)).status_code == 401
    client.cookies.clear()
    r = client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r.status_code == 401


def test_create_and_switch_tenant(client: TestClient) -> None:
    t = signup(client, "a@example.com", "First Co")
    second = client.post("/tenants", json={"name": "Second Co"}, headers=auth(t)).json()
    me = client.get("/me", headers=auth(second)).json()
    assert me["tenant"]["name"] == "Second Co"
    assert {x["tenant"]["name"] for x in me["tenants"]} == {"First Co", "Second Co"}

    back = client.post(
        "/auth/switch-tenant", json={"tenant_id": t["tenant_id"]}, headers=auth(second)
    ).json()
    assert client.get("/me", headers=auth(back)).json()["tenant"]["name"] == "First Co"


def test_cannot_switch_into_foreign_tenant(client: TestClient) -> None:
    a = signup(client, "a@example.com", "A Co")
    b = signup(client, "b@example.com", "B Co")
    r = client.post("/auth/switch-tenant", json={"tenant_id": b["tenant_id"]}, headers=auth(a))
    assert r.status_code == 403
    r = client.post(
        "/auth/login", json={"email": "a@example.com", "password": PW, "tenant_id": b["tenant_id"]}
    )
    assert r.status_code == 403
