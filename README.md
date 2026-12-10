# agentic-erp-fbr

[![CI](https://github.com/zainabbas14/agentic-erp-fbr/actions/workflows/ci.yml/badge.svg)](https://github.com/zainabbas14/agentic-erp-fbr/actions/workflows/ci.yml) [![Release images](https://github.com/zainabbas14/agentic-erp-fbr/actions/workflows/release.yml/badge.svg)](https://github.com/zainabbas14/agentic-erp-fbr/actions/workflows/release.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A multi-tenant ERP for Pakistani SMEs with **FBR digital invoicing** built in and an
**agentic WhatsApp CRM** on top: a customer messages an order in Roman Urdu, an agent
drafts the sales order and a reply from the ERP's own prices and stock, a person approves
it, and the invoice is submitted to FBR.

**▶ [Live demo](https://agentic-erp.duckdns.org)**: one click opens your own private
business with six weeks of sample data. No sign-up; it's deleted after 24 hours.

![Overview dashboard of the demo business](docs/screenshots/overview.png)

## What's in it

| | |
|---|---|
| **Accounting core** | Quotation → order → invoice → credit note; PO → goods receipt → bill; receipts and payments with allocation; party ledgers, aging, credit limits; sales tax incl. Third Schedule and further tax; tax registers |
| **FBR digital invoicing** | PRAL DI API payloads, pre-flight checks that quote FBR's error codes, transactional outbox, worker with backoff, encrypted tokens, FBR QR code on the printout |
| **AI agents** | WhatsApp order reader (English, Urdu, Roman Urdu) with human approval and grounded replies; "Ask your data" over read-only tools; risk checks before posting; eval suite with a held-out set |
| **Multi-tenancy & security** | Postgres row-level security under a non-bypass role, composite same-tenant foreign keys, append-only audit log/ledgers, role checks per request, rate limits |
| **Production** | Multi-arch images built by CI, one-command deploy behind Caddy HTTPS, request ids and JSON logs, nightly backups, self-cleaning demo sandboxes. Runs on a free Oracle Cloud VM ([guide](docs/deploy.md)) |

**Numbers worth checking:** 140 API tests against real Postgres, including concurrency tests
(20 parallel requests for the last 5 units sell exactly 5; parallel FBR workers never send
an invoice twice; invoice numbers stay gap-free under parallel posting). The rule-based
WhatsApp reader scores **62% exact match on a held-out set it was never tuned on** (100% on
the dev set it was built against; both are reported, see [Evaluation](#evaluation)).

| | |
|---|---|
| ![WhatsApp inbox with an agent suggestion](docs/screenshots/whatsapp-agent.png) | ![Sales invoices with FBR status](docs/screenshots/sales.png) |

> FBR calls go to a local mock of PRAL's API (no IRIS access yet), and WhatsApp runs
> through an in-app simulator using Meta's webhook format. Switching either to the real
> service is configuration, described below.

## Stack

| Layer | Choice |
|---|---|
| API | FastAPI, SQLAlchemy 2, Alembic, Pydantic v2 |
| Database | PostgreSQL 16 with **row-level security** for tenant isolation |
| Jobs | Postgres-leased worker (`FOR UPDATE SKIP LOCKED`); Redis for rate limits |
| Deploy | Docker (multi-stage, non-root), Caddy (automatic HTTPS), GitHub Actions → GHCR (amd64 + arm64) |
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
- Mock PRAL (FBR) API: http://localhost:8090/docs

Run the API tests (needs a Postgres superuser URL and Redis; the compose services work):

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
                                                  │
                         worker (python -m app.worker) ──► PRAL DI API
                         claims queued invoices,           (mock on :8090, or
                         retries with backoff              https://gw.fbr.gov.pk)
                         runs the WhatsApp agent ────────► LLM (Anthropic / OpenAI-
                                                           compatible / offline rules)
Meta WhatsApp ──signed webhook──► /webhooks/whatsapp (or the in-app simulator)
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

### Inventory: correct under concurrency, not just in the happy path

- **Ledger + balance.** Every stock change appends to `stock_movements` (append-only: the app
  role has no `UPDATE`/`DELETE` on it) and updates `stock_levels` in the same transaction.
- **No overselling, enforced by Postgres.** `stock_levels.qty` has a `CHECK (qty >= 0)` and
  outflows are a single atomic `UPDATE … RETURNING`, never a read-then-write in Python.
  `test_concurrent_issues_never_oversell` fires 20 parallel requests at the last 5 units:
  exactly 5 succeed.
- **All-or-nothing documents.** A multi-line posting either applies every line or none.
  Lines are locked in a stable order so two postings can't deadlock each other.
- **Same-tenant references.** Stock rows reference products and warehouses through composite
  foreign keys on `(tenant_id, id)`, so even a guessed UUID from another business is rejected
  by the database.
- **Valuation.** Weighted average cost per product per warehouse. Outflows are recorded at
  the current average, which becomes cost of goods sold in M2. Transfers carry cost across.

### One document engine for the whole trading cycle

```
quotation ─► sales order ─► sales invoice ─► credit note
purchase order ─► goods receipt ─► purchase bill
```

- Seven document types share one header/line model and one state machine
  (`draft → open/partial/closed` for quotations and orders, `draft → posted` for invoices,
  credit notes, goods receipts and bills). Posted documents are immutable; mistakes are
  corrected with a credit note, as an auditor would expect.
- **Partial fulfilment, enforced by Postgres.** Each source line tracks how much has been
  invoiced, received, billed or credited, with `CHECK (fulfilled_qty <= qty)`. An order can't
  be invoiced twice and an invoice can't be credited for more than it charged, even with two
  people clicking at once.
- **Gap-free numbering per fiscal year** (`INV-2627-000001`, July–June). The counter row is
  locked and rolls back with a failed posting, so numbers are never skipped or duplicated
  (`test_concurrent_posting_numbers_are_unique_and_gap_free`).
- **Posting does everything in one transaction:** number, stock movement, party ledger entry,
  source fulfilment, credit-limit check. If any step fails (say, not enough stock) nothing
  is written.
- Documents **snapshot** the buyer's NTN/STRN and each product's HS code and price at posting,
  so editing master data never rewrites an issued invoice.
- Credit notes put goods back **at the cost they left at**, and settle the invoice first.

### Sales tax

| Treatment | Sales tax | Further tax (unregistered buyer) |
|---|---|---|
| Standard / reduced | value × rate | value × further-tax rate |
| Third Schedule | printed retail price × qty × rate / (100 + rate) | none |
| Exempt / zero-rated | 0 | none |

Amounts are rounded half-up to the paisa per line. The further-tax rate (default 4%) is a
per-business setting, so a Finance Act change is a settings edit. Lines also carry FBR's
extra tax, FED, withholding and SRO fields, ready for M3. *These rules are implemented in
`app/services/tax.py` and tested in `tests/test_tax.py`; confirm the treatment of your own
items with a tax adviser.*

### Money in and out

- Customer **receipts** and supplier **payments**, allocated to open invoices/bills (oldest
  first in the UI) or kept on account and allocated later.
- An append-only **party ledger** drives statements with running balances, receivable and
  payable **aging** (not due, 1–30, 31–60, 61–90, 90+), and **credit limits** on invoicing
  (overridable by an owner or accountant).
- **Output and input sales tax registers** for any period, with CSV export.

### AI agents: WhatsApp orders, "Ask your data", risk checks

```
WhatsApp message ─► signed webhook ─► inbox (idempotent on message id)
   ─► agent: identify customer ─► read intent + items (LLM or rules)
   ─► ERP: catalogue check, prices, tax, stock ─► DRAFT sales order
   ─► reply draft in the customer's language ─► number grounding check
   ─► suggestion ─► a person approves / edits / dismisses ─► order issued, reply sent
```

**Design rules for the agents**

- **The model proposes, the ERP decides.** The model only suggests intent, SKUs and
  quantities. Every SKU is checked against the catalogue; prices, tax and totals always come
  from the ERP's own tax engine, never from the model. Unknown SKUs the model invents are
  dropped and listed as "not in catalogue" (`test_llm_extraction_is_checked_against_the_catalogue`).
- **Grounded replies.** Every number in a model-written reply must be one the ERP supplied.
  If the model invents or miscopies a figure, its draft is discarded for a template built
  from the same facts (`test_ungrounded_llm_reply_is_replaced_by_template`).
- **Human in the loop.** The agent can only create a *draft* order and an *unsent* reply.
  Issuing the order and sending the message happen when a person approves.
- **Degrades instead of failing.** If the model API is down or misconfigured, the agent
  falls back to the rule-based reader, so no message is dropped.
- **Ask your data without SQL.** Questions are answered by a tool-calling loop over five
  read-only, tenant-scoped tools (sales summary, receivables/payables aging, document search,
  stock levels, FBR status). The model never writes queries, and every answer comes with the
  trace of tool calls behind it.
- **Observable.** Every model call is logged (purpose, provider, model, latency, tokens,
  errors) in an append-only table, summarised in Business settings.
- **Provider-agnostic, no SDKs.** One small adapter over plain HTTP: Anthropic's Messages API
  and any OpenAI-compatible API (OpenAI, Groq, a local Ollama). `LLM_PROVIDER=heuristic`
  (the default) runs fully offline with rules, so the demo and CI need no key.

**Risk checks before posting** an invoice flag what's legal but usually a mistake: selling
below average cost, a tax rate changed from the product's, a discount over 20%, a price over
20% below list, or a quantity over 3× the customer's largest previous order.

**WhatsApp.** The webhook follows Meta's Cloud API format, verifies `X-Hub-Signature-256`,
answers Meta's `hub.challenge` subscription check, and ignores redeliveries by message id.
The in-app **simulator** builds the same payload, signs it the same way and posts it through
the same code. Going live means setting the phone number id and access token in Business
settings and pointing Meta at `/api/webhooks/whatsapp`. Without a token, approved replies are
recorded as "simulated" instead of sent.

#### Evaluation

`evals/` holds labelled WhatsApp messages in English, Urdu script and Roman Urdu, with the
expected intent, products and quantities. `make eval` scores the order reader; set
`LLM_PROVIDER` to score a model.

| Reader | Set | Messages | Intent | Item F1 | Exact match |
|---|---|---|---|---|---|
| Rules (offline) | dev | 36 | 100% | 100% | 100% |
| Rules (offline) | **holdout** | 16 | 81% | 80% | **62%** |
| LLM | holdout | 16 | *run `LLM_PROVIDER=anthropic make eval`* | | |

The **dev** set was written first and used while building the rules, so 100% there only
shows they don't regress (CI enforces ≥ 95%). The **holdout** set was written afterwards and
never tuned against: 62% exact is the honest number for the rules, and it's the gap a model
is there to close. Misses are mostly multi-item messages where the quantity sits far from
the product name ("Rice 5kg wali 12 bori") and complaints phrased without complaint words.

### FBR digital invoicing (PRAL DI API)

```
post invoice ──► same transaction: fbr_status = pending  (outbox)
                          │
worker ──► fbr_claim_due() ──► per-tenant RLS context ──► POST postinvoicedata[_sb]
                                  │
        accepted: FBR invoice number + QR on the printout
        rejected: FBR's error codes per line, no retry (fix = credit note + new invoice)
        timeout / 5xx: exponential backoff, 30 s → 1 h, gives up after 8 tries
        401: fails fast until the token is fixed, then "Retry now"
```

- **Pre-flight before posting.** A posted invoice can't be edited, so the checks FBR would
  certainly fail (missing HS code, buyer NTN, seller province, self-invoicing…) run while it
  is still a draft and quote FBR's error code. *Check with FBR* calls PRAL's validate
  endpoint on a draft without registering anything.
- **Transactional outbox.** Queuing happens in the same commit as the posting, so an invoice
  can never be saved without being queued, or queued without being saved.
- **Multi-tenant worker under RLS.** The worker connects as the restricted app role. A narrow
  `SECURITY DEFINER` function leases due jobs across businesses (`FOR UPDATE SKIP LOCKED`),
  then each job runs under its own tenant's RLS context. Parallel workers never send the same
  invoice twice (`test_parallel_workers_never_send_the_same_invoice_twice`).
- **Every call is logged**: request, response, HTTP status, outcome and duration, in an
  append-only table, viewable per invoice.
- **Tokens encrypted at rest** (Fernet, key from the environment); the API only ever returns
  the last 4 characters.
- **Printed invoice** shows the FBR invoice number and a QR code at FBR's specification
  (version 2, 25×25 modules, 1 × 1 inch).

**Local mock vs. the real thing.** `fbr_mock/` is a stand-in for PRAL's API built from PRAL's
*Technical Specification for DI API v1.12*: same paths, Bearer auth, `validationResponse`
envelope and error codes for the rules it checks (registration numbers, provinces, sale
types, HS codes, Third Schedule retail price, sales tax arithmetic…). It is not FBR. It can
also simulate outages (`POST /_mock/outage`) to show the retry path. To go live:

1. Get a PRAL token from IRIS (Digital Invoicing) for a sales-tax registered NTN.
2. Set `FBR_API_BASE=https://gw.fbr.gov.pk` in `.env` and remove the mock override in
   `docker-compose.yml`; set your own `FBR_TOKEN_KEY`.
3. In Business settings → FBR digital invoicing, paste the token, pick *Sandbox*, enable.
   Sandbox invoices carry a `scenarioId`; the mapping in `app/services/fbr/payload.py`
   follows PRAL's published scenarios, so check it against the ones PRAL assigns you.
4. FBR requires its Digital Invoicing logo on printed invoices: save the image from PRAL's
   spec as `apps/web/public/fbr-di-logo.png` and it appears next to the QR code.

Credit/debit notes aren't sent to FBR yet; only sales invoices are.

### Master data built for FBR

- Products carry an **HS/PCT code**, unit of measure and **sales tax treatment** (standard,
  reduced, Third Schedule with printed retail price, exempt, zero-rated). Rules such as
  "exempt goods must be 0%" and "Third Schedule needs an MRP" are validated on create *and*
  re-checked on every partial update.
- Customers and suppliers store **NTN / CNIC / STRN** (normalised from however they're typed),
  province and registration status. A registered buyer without an NTN or CNIC is rejected,
  because FBR would reject the invoice later.
- **CSV import** for products and parties: dry run first, per-row error report, nothing written
  unless every row is valid, re-importing updates by SKU/code.

### Roles

| Role | Can |
|---|---|
| owner | everything: invite/remove members, change roles, edit business (NTN/STRN) |
| accountant | everything except team management: purchases, payments, credit notes, reports |
| sales | quotations, sales orders and invoices; customers; party statements |
| viewer | read only |

Roles are read from the database on every request, not trusted from the token, so a
demotion or deactivation takes effect immediately. A business can never lose its last owner.

### Audit trail

Models opt in with `__audited__ = True`. A SQLAlchemy `before_flush` hook writes a row to
`audit_logs` for every create, update (field-level `from → to` diff) and delete **in the same
transaction** as the change. Secrets such as `password_hash` are redacted. The app role has
only `INSERT`/`SELECT` on `audit_logs`, so entries can't be edited or deleted, even by a bug.

### Live demo sandboxes

`POST /demo/start` creates a new business flagged `is_demo` with a throwaway owner and fills
it **through the same service functions the API uses**: opening stock, a purchase taken
from order to bill, twelve invoices over six weeks (queued to FBR like any other), two
payments, an open quotation and order, and two WhatsApp messages already read by the agent.
Row-level security keeps visitors apart. Actions that would reach outside the sandbox
(saving FBR or WhatsApp credentials, invites, new businesses) return 403 in a demo. The
worker deletes expired sandboxes through one `SECURITY DEFINER` function that can only touch
tenants flagged `is_demo` after they expire (`tests/test_demo.py`).

### Observability and hardening

- Every response carries `X-Request-ID`; every log line written while handling it includes
  the id. With `JSON_LOGS=true` (production) logs are one JSON object per line.
- `GET /health` checks the database and reports Redis.
- Per-IP rate limits on login, sign-up and demo creation (Redis fixed windows). They fail
  open: if Redis is down, login still works.
- With `ENVIRONMENT=production` the API refuses to start if any secret still has its
  development value.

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
      api/routes/  auth, tenants, members, audit-logs, products, parties, warehouses, stock,
                   documents, payments, reports
      services/    audit hooks, auth, stock posting, CSV import, tax maths, numbering,
                   document engine, payments, reports, risk checks, WhatsApp,
                   fbr/ (payload, pre-flight, client, submission)
      ai/          LLM adapter, order reader, grounded replies, ask-your-data tools, eval
      worker.py    background FBR sender and WhatsApp agent
      schemas/     request/response models
    fbr_mock/      local stand-in for PRAL's DI API
    evals/         labelled WhatsApp messages (dev + holdout) and the eval catalogue
    alembic/       migrations (0001 foundations + RLS, 0002 masters & inventory,
                   0003 documents & payments, 0004 FBR digital invoicing,
                   0005 WhatsApp + agents, 0006 demo sandboxes)
    tests/         auth, roles, invites, audit, isolation, masters, stock, tax, documents,
                   FBR, WhatsApp + agents (incl. LLM backends against a fake model server,
                   and concurrency tests for stock, numbering and the FBR worker)
  web/
    src/app/       login, signup, accept-invite, dashboard (sales, purchases, document
                   editor, payments, reports, products, stock, warehouses, customers &
                   suppliers, FBR submissions, WhatsApp inbox + simulator, ask your data,
                   team, audit, settings), printable invoice
                   with FBR number and QR
    src/lib/       API client with silent refresh, auth context
infra/postgres/    init.sql (roles + database) for development
deploy/            Caddyfile, server setup, deploy, restore, production Postgres init
docs/              deploy guide, screenshots, demo video script
docker-compose.prod.yml  production stack
.github/workflows/ CI: lint, type-check, tests on real Postgres + Redis, web build, image
                   build; release: multi-arch images to GHCR
```

## Adding a tenant-owned table (M1 onwards)

```python
# in a new Alembic migration
from app.core.rls import enable_tenant_rls

op.create_table("invoices", sa.Column("tenant_id", ...), ...)
enable_tenant_rls(op, "invoices")
```

Reference other tenant-owned rows with a composite foreign key on `(tenant_id, <fk>)`, as
`stock_movements` does, and add the table to the isolation tests.

## Roadmap

| | Milestone | Status |
|---|---|---|
| M0 | Foundations: auth, roles, multi-tenancy (RLS), audit log, CI | ✅ |
| M1 | Masters & inventory: products (HS codes, tax rates), customers/suppliers (NTN/STRN), warehouses, stock movements | ✅ |
| M2 | Sales, purchases & ledgers: quotation → order → invoice, PO → GRN → bill, payments, output/input tax registers | ✅ |
| M3 | FBR digital invoicing: PRAL integration (local mock), pre-submission validation, retry queue, FBR invoice number + QR | ✅ |
| M4 | WhatsApp CRM + agents: order reader (English/Urdu/Roman Urdu), grounded replies, human approval, ask your data, risk checks, evals | ✅ |
| M5 | Production: live demo sandboxes, dashboard, rate limits, request ids + JSON logs, multi-arch images, HTTPS deploy on a free VM, backups | ✅ |

## Known gaps (planned)

- Invite emails: invites return a shareable link; there is no email delivery yet.
- Password reset needs email delivery too, so it isn't there yet.
- Sales tax return (annexure) export: the tax registers have the data; the return format isn't built.
- Payments can't be voided yet; record a reversing entry by hand until then.
- WhatsApp: text messages only (images/voice notes are stored as placeholders); no
  automated follow-ups yet.
- FBR: credit/debit notes aren't submitted yet. PRAL has no idempotency key, so if FBR
  accepts an invoice but the reply is lost, a retry could register it twice; the attempt log
  keeps everything needed to reconcile.

## Deploying

See **[docs/deploy.md](docs/deploy.md)**: a free Oracle Cloud VM and a DuckDNS name, then
`deploy/setup-server.sh` once and `deploy/deploy.sh` for every update.

## License

[MIT](LICENSE) © 2026 Zain Abbas
