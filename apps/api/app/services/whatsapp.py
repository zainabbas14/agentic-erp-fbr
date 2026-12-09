"""WhatsApp Business Cloud API (Meta): webhook parsing, signature check, ingestion, sending.

Webhook format follows Meta's Cloud API: entry[].changes[].value with `metadata.phone_number_id`,
`contacts[]` and `messages[]`. Meta signs each POST with HMAC-SHA256 of the raw body using the
app secret (header `X-Hub-Signature-256: sha256=<hex>`), and retries deliveries, so ingestion
is idempotent on the WhatsApp message id.

The simulator builds the same payload, signs it the same way and sends it through the same
code path, so switching to a real number changes configuration, not code.
"""

import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.models import AgentStatus, Conversation, Message, MessageDirection, Tenant


@dataclass(frozen=True)
class Inbound:
    phone_number_id: str
    wa_id: str
    profile_name: str | None
    message_id: str
    text: str
    timestamp: datetime


def sign(raw: bytes, secret: str | None = None) -> str:
    key = (secret or get_settings().whatsapp_app_secret).encode()
    return "sha256=" + hmac.new(key, raw, hashlib.sha256).hexdigest()


def signature_ok(raw: bytes, header: str | None) -> bool:
    return bool(header) and hmac.compare_digest(sign(raw), header or "")


def parse(payload: dict[str, Any]) -> list[Inbound]:
    out: list[Inbound] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            v = change.get("value") or {}
            pid = str((v.get("metadata") or {}).get("phone_number_id") or "")
            names = {
                c.get("wa_id"): (c.get("profile") or {}).get("name")
                for c in v.get("contacts") or []
            }
            for m in v.get("messages") or []:
                kind = m.get("type")
                if kind == "text":
                    body = (m.get("text") or {}).get("body") or ""
                elif kind in ("image", "audio", "video", "document", "sticker", "location"):
                    body = f"[{kind} received: not readable by the agent yet]"
                else:
                    continue
                try:
                    ts = datetime.fromtimestamp(int(m.get("timestamp") or time.time()), UTC)
                except (TypeError, ValueError):
                    ts = datetime.now(UTC)
                out.append(
                    Inbound(
                        pid,
                        str(m.get("from") or ""),
                        names.get(m.get("from")),
                        str(m.get("id") or ""),
                        body,
                        ts,
                    )
                )
    return out


def ingest(db: Session, tenant_id: uuid.UUID, m: Inbound) -> Message | None:
    """Store an inbound message and queue it for the agent. Returns None for duplicates."""
    if not m.wa_id or not m.message_id:
        return None
    if db.scalar(
        select(Message.id).where(
            Message.tenant_id == tenant_id, Message.wa_message_id == m.message_id
        )
    ):
        return None  # Meta redelivery
    conv = db.scalar(
        select(Conversation).where(
            Conversation.tenant_id == tenant_id, Conversation.wa_id == m.wa_id
        )
    )
    if conv is None:
        conv = Conversation(tenant_id=tenant_id, wa_id=m.wa_id, profile_name=m.profile_name)
        db.add(conv)
        db.flush()
    elif m.profile_name:
        conv.profile_name = m.profile_name
    conv.unread += 1
    conv.last_message_at = m.timestamp
    conv.last_preview = m.text[:200]
    text = not m.text.startswith("[")
    msg = Message(
        tenant_id=tenant_id,
        conversation_id=conv.id,
        direction=MessageDirection.inbound,
        wa_message_id=m.message_id,
        body=m.text,
        agent_status=AgentStatus.pending if text else AgentStatus.skipped,
        agent_next_attempt_at=datetime.now(UTC) if text else None,
        # created_at = arrival time (microseconds), not Meta's whole-second timestamp, so
        # messages in the same second keep their order.
    )
    db.add(msg)
    db.flush()
    return msg


def simulated_payload(
    phone_number_id: str, wa_id: str, name: str | None, text: str
) -> dict[str, Any]:
    """Exactly the shape Meta posts for an inbound text message."""
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "SIMULATED-WABA",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "SIMULATOR",
                                "phone_number_id": phone_number_id,
                            },
                            "contacts": [{"profile": {"name": name or ""}, "wa_id": wa_id}],
                            "messages": [
                                {
                                    "from": wa_id,
                                    "id": f"wamid.SIM{uuid.uuid4().hex}",
                                    "timestamp": str(int(time.time())),
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def encode(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()


def send(
    db: Session, tenant: Tenant, conv: Conversation, text: str, user_id: uuid.UUID | None
) -> Message:
    """Send a reply. Without a token (simulator mode) the reply is recorded, not sent."""
    delivery, wa_id = "simulated", None
    if tenant.whatsapp_token_encrypted and tenant.whatsapp_phone_number_id:
        try:
            with httpx.Client(base_url=get_settings().whatsapp_graph_base, timeout=15) as c:
                r = c.post(
                    f"/{tenant.whatsapp_phone_number_id}/messages",
                    headers={
                        "Authorization": f"Bearer {crypto.decrypt(tenant.whatsapp_token_encrypted)}"
                    },
                    json={
                        "messaging_product": "whatsapp",
                        "to": conv.wa_id,
                        "type": "text",
                        "text": {"body": text},
                    },
                )
            if r.status_code == 200:
                delivery = "sent"
                wa_id = ((r.json().get("messages") or [{}])[0]).get("id")
            else:
                delivery = "failed"
        except (httpx.HTTPError, ValueError):
            delivery = "failed"
    msg = Message(
        tenant_id=tenant.id,
        conversation_id=conv.id,
        direction=MessageDirection.outbound,
        wa_message_id=wa_id,
        body=text,
        sent_by=user_id,
        delivery=delivery,
    )
    db.add(msg)
    conv.last_message_at = datetime.now(UTC)
    conv.last_preview = text[:200]
    db.flush()
    return msg
