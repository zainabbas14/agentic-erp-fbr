"""Submitting posted invoices to FBR: the outbox, the worker step and retries.

Flow:
  1. Posting a sales invoice (FBR enabled) sets fbr_status = pending in the SAME
     transaction, so an invoice can never be committed without being queued.
  2. The worker claims due jobs across tenants with `fbr_claim_due()` (SKIP LOCKED + a
     lease), then processes each one under that tenant's RLS context.
  3. Accepted → FBR invoice number stored. Rejected → errors stored, no retry (the data
     must change, which for a posted invoice means credit note + new invoice).
     Timeouts/5xx → exponential backoff. Token refused (401) → failed until fixed.

Known limit: PRAL has no idempotency key. If FBR accepts an invoice but the response is
lost (network drop after FBR commits), a retry can register it twice. The attempt log
keeps every request and response so this can be reconciled with FBR.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.core.db import SessionLocal, set_context
from app.models import DocType, Document, FbrAttempt, FbrStatus, Tenant
from app.services.fbr import client, payload

LEASE_SECONDS = 120


def backoff(attempt: int) -> timedelta:
    """30s, 1m, 2m, 4m … capped at 1h."""
    return timedelta(seconds=min(30 * 2 ** max(attempt - 1, 0), 3600))


def applies(doc: Document, tenant: Tenant) -> bool:
    return tenant.fbr_enabled and doc.doc_type == DocType.sales_invoice


def enqueue(doc: Document) -> None:
    doc.fbr_status = FbrStatus.pending
    doc.fbr_next_attempt_at = datetime.now(UTC)
    doc.fbr_errors = None


def _log(db: Session, doc: Document, req: dict[str, Any], res: client.Result) -> None:
    db.add(
        FbrAttempt(
            tenant_id=doc.tenant_id,
            document_id=doc.id,
            endpoint=res.endpoint,
            http_status=res.http_status,
            outcome=res.outcome,
            request=req,
            response=res.response,
            error=res.error,
            duration_ms=res.duration_ms,
        )
    )


def process(db: Session, doc_id: uuid.UUID) -> FbrStatus | None:
    """Send one pending invoice. Caller has set the tenant context and commits."""
    doc = db.scalar(select(Document).where(Document.id == doc_id).with_for_update())
    if doc is None or doc.fbr_status != FbrStatus.pending:
        return None
    tenant = db.get(Tenant, doc.tenant_id)
    if tenant is None:  # pragma: no cover - FK guarantees it
        return None
    sandbox = tenant.fbr_environment != "production"
    req = payload.build(doc, tenant, sandbox=sandbox)
    if not tenant.fbr_token_encrypted:
        res = client.Result("auth", "-", None, None, "No PRAL token saved", 0)
    else:
        try:
            token = crypto.decrypt(tenant.fbr_token_encrypted)
        except ValueError as e:
            res = client.Result("auth", "-", None, None, str(e), 0)
        else:
            res = client.call("post", req, token, sandbox=sandbox)

    _log(db, doc, req, res)
    doc.fbr_attempts += 1
    now = datetime.now(UTC)
    if res.outcome == "accepted":
        doc.fbr_status, doc.fbr_invoice_number, doc.fbr_dated = (
            FbrStatus.accepted,
            res.invoice_number,
            res.dated,
        )
        doc.fbr_next_attempt_at, doc.fbr_errors = None, None
    elif res.outcome == "rejected":
        doc.fbr_status, doc.fbr_next_attempt_at, doc.fbr_errors = (
            FbrStatus.rejected,
            None,
            res.errors,
        )
    elif res.outcome == "auth" or doc.fbr_attempts >= get_settings().fbr_max_attempts:
        doc.fbr_status, doc.fbr_next_attempt_at = FbrStatus.failed, None
        doc.fbr_errors = [
            {"item": "", "code": str(res.http_status or ""), "message": res.error or "Failed"}
        ]
    else:  # retry / error: try again later
        doc.fbr_next_attempt_at = now + backoff(doc.fbr_attempts)
        doc.fbr_errors = [
            {"item": "", "code": str(res.http_status or ""), "message": res.error or "Will retry"}
        ]
    db.flush()
    return doc.fbr_status


def retry(doc: Document) -> None:
    if doc.fbr_status != FbrStatus.failed:
        raise ValueError("Only failed submissions can be retried")
    doc.fbr_status, doc.fbr_attempts = FbrStatus.pending, 0
    doc.fbr_next_attempt_at = datetime.now(UTC)


def validate(doc: Document, tenant: Tenant) -> client.Result:
    """Ask FBR whether this invoice would be accepted, without registering it."""
    if not tenant.fbr_token_encrypted:
        raise ValueError("Save a PRAL token first")
    sandbox = tenant.fbr_environment != "production"
    req = payload.build(doc, tenant, sandbox=sandbox)
    return client.call("validate", req, crypto.decrypt(tenant.fbr_token_encrypted), sandbox=sandbox)


def run_once(limit: int = 20) -> int:
    """One worker cycle: claim due jobs across tenants and process each under RLS."""
    with SessionLocal() as db:
        jobs = db.execute(
            text("SELECT tenant_id, document_id FROM fbr_claim_due(:n, :lease)"),
            {"n": limit, "lease": LEASE_SECONDS},
        ).all()
        db.commit()
    for tenant_id, doc_id in jobs:
        with SessionLocal() as db:
            set_context(db, tenant_id=tenant_id)
            process(db, doc_id)
            db.commit()
    return len(jobs)
