# agentic-erp-fbr

[![CI](https://github.com/zainabbas14/agentic-erp-fbr/actions/workflows/ci.yml/badge.svg)](https://github.com/zainabbas14/agentic-erp-fbr/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A multi-tenant ERP for Pakistani SMEs with **FBR digital invoicing** built in and an
**agentic WhatsApp CRM** on top: customers message an order, an agent drafts the invoice,
a human approves it, and it is submitted to FBR.

> Status: **M0 (Foundations) complete.** See the [roadmap](#roadmap).

## Stack

| Layer | Choice |
|---|---|
| API | FastAPI, SQLAlchemy 2, Alembic, Pydantic v2 |
| Database | PostgreSQL 16 with **row-level security** for tenant isolation |
| Jobs | Redis (workers arrive in M3 for FBR retries) |
| Web | Next.js 15 (App Router), React 19, TypeScript, Tailwind v4 |
| Auth | JWT access token (memory) + refresh token (httpOnly cookie), Argon2id |
| Tooling | uv, ruff, mypy (strict), pytest, ESLint, GitHub Actions, Docker Compose |

## Quick start

```bash
cp .env.example .env      # change JWT_SECRET
make up                   # postgres, redis, api (runs migrations), web
```

- Web: http://localhost:3000 (create a business at `/signup`)
- API docs: http://localhost:8000/docs

Run the API tests (needs a Postgres superuser URL; the compose Postgres works):

```bash
cd apps/api
uv sync
TEST_ADMIN_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/postgres uv run pytest
```

## Architecture

```
Browser ──► Next.js (:3000) ──/api/* rewrite──► FastAPI (:8000) ──► Postgres (RLS)
             access token in memory               │ sets app.tenant_id / app.user_id
             refresh token = httpOnly cookie      │ per transaction
                                                  └─► Redis (queues, M3+)
```

### Multi-tenancy: enforced by the database, not just the code

- Every tenant-owned table has a `tenant_id` column and a Postgres RLS policy comparing it
  to `app_current_tenant()`, a transaction-local setting the API sets on every request.
- The API connects as `erp_app`, a role with **no `BYPASSRLS`**. Migrations run as
  `erp_owner`. So a forgotten `WHERE tenant_id = ...` returns nothing instead of leaking
  another business's data.
- Logins can't read the `users` table directly; they go through a narrow
  `SECURITY DEFINER` function that returns only what authentication needs.
- `tests/test_isolation.py` proves this below the API layer: with tenant B's context,
  reads of tenant A return zero rows, inserts into tenant A are rejected by Postgres, and
  updates affect zero rows.

### Roles

| Role | Can |
|---|---|
| owner | everything: invite/remove members, change roles, edit business (NTN/STRN) |
| accountant | read the audit log; invoicing and ledgers from M2 |
| sales | sales documents from M2; WhatsApp inbox from M4 |
| viewer | read only |

Roles are read from the database on every request, not trusted from the token, so a
demotion or deactivation takes effect immediately. A business can never lose its last owner.

### Audit trail

Models opt in with `__audited__ = True`. A SQLAlchemy `before_flush` hook writes a row to
`audit_logs` for every create, update (field-level `from → to` diff) and delete **in the same
transaction** as the change. Secrets such as `password_hash` are redacted. The app role has
only `INSERT`/`SELECT` on `audit_logs`, so entries can't be edited or deleted, even by a bug.

### Sessions

- Access token: 15 min, held in memory by the web app.
- Refresh token: 14 days, `httpOnly` + `SameSite=Lax` cookie, first-party via the Next.js proxy.
- `token_version` on the user: "Log out everywhere" increments it and invalidates every token.

## Repository layout

```
apps/
  api/
    app/
      core/        config, db + RLS context, security, auth dependencies, RLS migration helper
      models/      SQLAlchemy models
      services/    audit hooks, auth helpers
      api/routes/  auth, tenants, members, audit-logs
      schemas.py   request/response models
    alembic/       migrations (0001 = foundations + RLS policies)
    tests/         auth, roles, invites, audit, cross-tenant isolation
  web/
    src/app/       login, signup, accept-invite, dashboard (overview, team, audit, settings)
    src/lib/       API client with silent refresh, auth context
infra/postgres/    init.sql (roles + database)
.github/workflows/ CI: lint, type-check, migrations + tests on real Postgres, web build
```

## Adding a tenant-owned table (M1 onwards)

```python
# in a new Alembic migration
from app.core.rls import enable_tenant_rls

op.create_table("products", sa.Column("tenant_id", ...), ...)
enable_tenant_rls(op, "products")
```

Then add a test in `test_isolation.py` for the new table.

## Roadmap

| | Milestone | Status |
|---|---|---|
| M0 | Foundations: auth, roles, multi-tenancy (RLS), audit log, CI | ✅ |
| M1 | Masters & inventory: products (HS codes, tax rates), customers/suppliers (NTN/STRN), warehouses, stock movements | |
| M2 | Sales, purchases & ledgers: quotation → order → invoice, PO → GRN → bill, payments, output/input tax registers | |
| M3 | FBR digital invoicing: PRAL sandbox, pre-submission validation, retry queue, FBR invoice number + QR | |
| M4 | WhatsApp CRM + agents: order extraction (English/Urdu/Roman Urdu), human approval, follow-ups, mismatch-risk agent | |
| M5 | Production polish: dashboards, sales tax return prep, agent eval suite, observability, live demo | |

## Known gaps (planned)

- Invite emails: M0 returns a shareable link; email delivery comes in M5.
- Login rate limiting and lockout: M5.
- Password reset: M5.

## License

[MIT](LICENSE) © 2026 Zain Abbas
