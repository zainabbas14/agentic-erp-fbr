"""Tests run against a real Postgres (RLS can't be faked with SQLite).

A throwaway `erp_test` database is created with the same two-role setup as production:
migrations run as `erp_owner`, the app connects as `erp_app` (no BYPASSRLS).
Point TEST_ADMIN_DATABASE_URL at any superuser connection.
"""

import os
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ADMIN_URL = os.environ.get(
    "TEST_ADMIN_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/postgres"
)
DB = "erp_test"
_admin = make_url(ADMIN_URL)
OWNER_URL = _admin.set(username="erp_owner", password="erp_owner", database=DB)
APP_URL = _admin.set(username="erp_app", password="erp_app", database=DB)

# Must be set before the app (and its engine) is imported.
os.environ["DATABASE_URL"] = APP_URL.render_as_string(hide_password=False)
os.environ["DATABASE_URL_MIGRATIONS"] = OWNER_URL.render_as_string(hide_password=False)
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-0000"

from fastapi.testclient import TestClient  # noqa: E402

TABLES = (
    "ai_runs, agent_suggestions, messages, conversations, fbr_attempts, ledger_entries, payment_allocations, payments, document_sequences, document_lines, "
    "documents, stock_movements, stock_levels, products, parties, warehouses, "
    "audit_logs, invitations, memberships, users, tenants"
)


def _bootstrap() -> None:
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        for role, extra in (("erp_owner", ""), ("erp_app", " NOSUPERUSER NOBYPASSRLS")):
            exists = c.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role})
            if not exists:
                c.execute(text(f"CREATE ROLE {role} LOGIN PASSWORD '{role}'{extra}"))
        c.execute(text(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {DB} OWNER erp_owner"))
    admin.dispose()

    db_admin = create_engine(_admin.set(database=DB), isolation_level="AUTOCOMMIT")
    with db_admin.connect() as c:
        c.execute(text("ALTER SCHEMA public OWNER TO erp_owner"))
        c.execute(text("GRANT USAGE ON SCHEMA public TO erp_app"))
    db_admin.dispose()

    from alembic.config import Config

    from alembic import command

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    _bootstrap()
    yield


@pytest.fixture(autouse=True)
def clean_tables(database: None) -> Iterator[None]:
    yield
    owner = create_engine(OWNER_URL)
    with owner.begin() as c:
        c.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    owner.dispose()
    from app.core import ratelimit

    ratelimit.reset()


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def app_engine() -> Any:
    """Raw connection as the RLS-restricted app role, for poking at policies directly."""
    eng = create_engine(APP_URL)
    yield eng
    eng.dispose()


def signup(client: TestClient, email: str, business: str = "Acme Traders") -> dict[str, Any]:
    r = client.post(
        "/auth/signup",
        json={
            "business_name": business,
            "full_name": "Test Owner",
            "email": email,
            "password": "correct-horse-battery",
        },
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def auth(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}
