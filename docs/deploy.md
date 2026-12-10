# Deploying the live demo for free

The production setup is plain Docker on one Ubuntu server: Caddy (HTTPS), the Next.js
app, FastAPI, the worker, Postgres, Redis, the mock PRAL server and a nightly backup job.
It needs about 1.5 GB of RAM at rest, so it fits Oracle Cloud's Always Free ARM VM with
plenty to spare, or any $4–6/month VPS with 2 GB.

```
             :443 ┌───────┐  /api/*  ┌─────────┐      ┌──────────┐
 visitor ───────► │ Caddy │ ───────► │ FastAPI │ ───► │ Postgres │ ◄── nightly pg_dump
                  │ HTTPS │          └─────────┘      │  (RLS)   │
                  │       │  /*      ┌─────────┐      └──────────┘
                  │       │ ───────► │ Next.js │           ▲
                  └───────┘          └─────────┘      ┌──────────┐     ┌──────────┐
                                                      │  worker  │ ──► │ mock PRAL│
                                                      └──────────┘     └──────────┘
```

Images are built for amd64 and arm64 by `.github/workflows/release.yml` after CI passes on
`main`, and published to GitHub Container Registry. The server only pulls them.

## 0. One-time: make the images public

After the first successful **Release images** run, open your GitHub profile → *Packages*,
open `agentic-erp-fbr-api` → *Package settings* → *Change visibility* → **Public**. Do the
same for `agentic-erp-fbr-web`. (Or skip this and build on the server with
`deploy/deploy.sh --build`; slower, but needs no registry.)

## 1. A free server (Oracle Cloud Always Free)

1. Sign up at cloud.oracle.com. Oracle asks for a card to verify identity; it isn't charged
   for Always Free resources. Prepaid and virtual cards are usually refused, and some
   Pakistani bank cards are declined; a regular debit/credit card with international
   payments enabled works most often.
2. *Compute → Instances → Create instance*:
   - Image: **Canonical Ubuntu 24.04**
   - Shape: **VM.Standard.A1.Flex** (Ampere, ARM), 2 OCPU and 12 GB is within Always Free.
     If A1 shows "out of capacity", try another availability domain or try again later.
   - Add your SSH public key. Keep the public IP.
3. *Networking → Virtual cloud networks → your VCN → Security lists → Default*: add
   ingress rules from `0.0.0.0/0` for **TCP 80**, **TCP 443** and **UDP 443**.
4. Optional but recommended: Oracle reclaims Always Free VMs that stay almost idle for a
   week. Upgrading the account to *Pay As You Go* stops that and still costs nothing while
   you stay within Always Free limits. Set a budget alert at $1 if you do.

Any other Ubuntu VPS works the same way; skip step 3 and open 80/443 in its firewall panel.

## 2. A free domain (DuckDNS)

1. Sign in at duckdns.org, create a subdomain, e.g. `agentic-erp` → `agentic-erp.duckdns.org`.
2. Put the server's public IP in its *current ip* box and press *update ip*.

Caddy gets and renews the HTTPS certificate on its own once the name points at the server.

## 3. Set up the server

```bash
ssh ubuntu@<server-ip>
sudo git clone https://github.com/zainabbas14/agentic-erp-fbr.git /opt/agentic-erp-fbr
cd /opt/agentic-erp-fbr
sudo deploy/setup-server.sh agentic-erp.duckdns.org you@example.com
exit            # log out and in again so your user can run docker
```

`setup-server.sh` installs Docker, opens 80/443 in Oracle's iptables rules (its Ubuntu image
rejects everything but SSH by default), adds 2 GB swap, turns on automatic security updates
and writes `.env` with random passwords and keys. It never overwrites an existing `.env`.

## 4. Deploy

```bash
ssh ubuntu@<server-ip>
cd /opt/agentic-erp-fbr
deploy/deploy.sh
```

It pulls the code and images, runs migrations once (the `migrate` service), starts
everything, and waits for the API health check. Open `https://agentic-erp.duckdns.org` and
press **Try the live demo**.

To update later: push to `main`, wait for CI and *Release images* to go green, then run
`deploy/deploy.sh` again.

## Operating it

| Task | Command (in `/opt/agentic-erp-fbr`) |
|---|---|
| Status | `docker compose -f docker-compose.prod.yml ps` |
| Logs (JSON, one line per request) | `docker compose -f docker-compose.prod.yml logs -f api worker` |
| Follow one request | `… logs api \| grep <X-Request-ID from the browser>` |
| Backups | `ls backups/` (one per night, 7 kept) |
| Restore a backup | `deploy/restore.sh backups/erp-YYYYMMDD-HHMM.sql.gz` |
| Copy a backup off the server | `scp ubuntu@<ip>:/opt/agentic-erp-fbr/backups/<file> .` |

**What protects the public demo**

- Each visitor gets a separate business, isolated by Postgres row-level security, deleted
  with everything in it after `DEMO_TTL_HOURS` (24) by the worker.
- At most `DEMO_MAX_LIVE` (300) sandboxes at once; 6 new demos per IP per hour; login
  limited to 20 tries per IP per 15 minutes; sign-up 10 per IP per hour.
- In a demo business, saving FBR or WhatsApp credentials, inviting people and creating
  more businesses are switched off, so nothing can reach outside the sandbox.
- Demo invoices go to the mock PRAL server, never to FBR.
- The API refuses to start in production with any development secret.
- Postgres and Redis have no published ports; only Caddy listens on the internet.

## Using a real AI model (optional)

The demo uses the offline rule-based reader. To try a model, edit `.env` on the server:

```
LLM_PROVIDER=anthropic          # or openai (any OpenAI-compatible API, e.g. Groq)
LLM_MODEL=claude-haiku-5-5
LLM_API_KEY=...
```

then `docker compose -f docker-compose.prod.yml up -d api worker`. On a public demo, set a
spending limit with the provider first: every visitor's messages would use your key.
