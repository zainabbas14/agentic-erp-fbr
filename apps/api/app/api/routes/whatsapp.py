import json
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.ai import agent
from app.core import crypto
from app.core.config import get_settings
from app.core.db import set_context
from app.core.deps import Context, deny_in_demo, get_context, get_public_db, require_role
from app.models import (
    AgentStatus,
    Conversation,
    Message,
    MessageDirection,
    Party,
    RegistrationType,
    Role,
    Suggestion,
    SuggestionStatus,
)
from app.services import documents as docs
from app.services import whatsapp as wa

router = APIRouter(tags=["WhatsApp CRM"])
staff = require_role(Role.owner, Role.accountant, Role.sales)


# ---------------------------------------------------------------- schemas


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ConversationOut(_Out):
    id: uuid.UUID
    wa_id: str
    profile_name: str | None
    party_id: uuid.UUID | None
    party_name: str | None = None
    unread: int
    last_message_at: datetime | None
    last_preview: str | None
    open_suggestions: int = 0


class MessageOut(_Out):
    id: uuid.UUID
    direction: MessageDirection
    body: str
    delivery: str | None
    agent_status: AgentStatus | None
    created_at: datetime


class SuggestionOut(_Out):
    id: uuid.UUID
    message_id: uuid.UUID
    status: SuggestionStatus
    intent: str
    language: str
    summary: str | None
    items: list[dict[str, Any]]
    unmatched: list[str]
    notes: list[str]
    document_id: uuid.UUID | None
    document_number: str | None = None
    document_status: str | None = None
    quote_total: Decimal | None
    reply_draft: str
    grounded: bool
    provider: str
    created_at: datetime


class ThreadOut(BaseModel):
    conversation: ConversationOut
    messages: list[MessageOut]
    suggestions: list[SuggestionOut]


class SimulateIn(BaseModel):
    wa_id: str = Field(
        pattern=r"^\+?\d{10,15}$", description="Customer's number, e.g. 923001234567"
    )
    name: str | None = Field(default=None, max_length=100)
    text: str = Field(min_length=1, max_length=2000)
    process_now: bool = True


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4096)


class ApproveIn(BaseModel):
    reply_text: str | None = Field(default=None, max_length=4096)
    send_reply: bool = True
    issue_order: bool = True


class LinkIn(BaseModel):
    party_id: uuid.UUID | None = None
    create_name: str | None = Field(default=None, max_length=200)


class WhatsAppSettingsIn(BaseModel):
    phone_number_id: str | None = Field(default=None, max_length=40)
    token: str | None = Field(default=None, min_length=10, max_length=1000)


class WhatsAppSettingsOut(BaseModel):
    phone_number_id: str | None
    token_hint: str | None
    simulator: bool
    webhook_path: str = "/webhooks/whatsapp"


# ---------------------------------------------------------------- webhook (Meta → us)


@router.get("/webhooks/whatsapp", include_in_schema=True)
def verify_webhook(
    mode: str = Query(alias="hub.mode"),
    token: str = Query(alias="hub.verify_token"),
    challenge: str = Query(alias="hub.challenge"),
) -> Response:
    """Meta's one-time subscription check."""
    if mode == "subscribe" and token == get_settings().whatsapp_verify_token:
        return Response(challenge, media_type="text/plain")
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Verification failed")


def _deliver(db: Session, raw: bytes, signature: str | None) -> list[Message]:
    if not wa.signature_ok(raw, signature):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bad signature")
    try:
        payload = json.loads(raw)
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid JSON") from None
    stored: list[Message] = []
    for m in wa.parse(payload):
        tenant_id = db.execute(
            text("SELECT whatsapp_tenant_for(:p)"), {"p": m.phone_number_id}
        ).scalar()
        if tenant_id is None:
            continue  # a number we don't serve
        set_context(db, tenant_id=tenant_id)
        msg = wa.ingest(db, tenant_id, m)
        if msg is not None:
            stored.append(msg)
    db.commit()
    return stored


@router.post("/webhooks/whatsapp")
async def receive_webhook(request: Request, db: Session = Depends(get_public_db)) -> dict[str, int]:
    """Inbound messages from Meta. Always 200 once the signature checks out, so Meta
    doesn't retry what we've stored; duplicates are ignored by message id."""
    stored = _deliver(db, await request.body(), request.headers.get("x-hub-signature-256"))
    return {"stored": len(stored)}


# ---------------------------------------------------------------- simulator


def _ensure_phone_id(ctx: Context) -> str:
    if not ctx.tenant.whatsapp_phone_number_id:
        ctx.tenant.whatsapp_phone_number_id = f"sim-{ctx.tenant.id.hex[:16]}"
        ctx.db.commit()
    return ctx.tenant.whatsapp_phone_number_id


@router.post("/whatsapp/simulate", response_model=ThreadOut)
def simulate(body: SimulateIn, ctx: Context = Depends(staff)) -> ThreadOut:
    """Send a message as a customer. It goes through the real webhook path: same payload,
    signed with the app secret, same parsing and idempotency."""
    payload = wa.simulated_payload(
        _ensure_phone_id(ctx), body.wa_id.lstrip("+"), body.name, body.text
    )
    raw = wa.encode(payload)
    stored = _deliver(ctx.db, raw, wa.sign(raw))
    if not stored:
        raise HTTPException(status.HTTP_409_CONFLICT, "Message wasn't stored")
    msg = stored[0]
    if body.process_now:
        set_context(ctx.db, tenant_id=ctx.tenant.id, user_id=ctx.user.id)
        agent.process(ctx.db, msg.id)
        ctx.db.commit()
    return _thread(ctx, msg.conversation_id, mark_read=False)


# ---------------------------------------------------------------- inbox


def _conv(ctx: Context, conv_id: uuid.UUID) -> Conversation:
    c = ctx.db.scalar(
        select(Conversation).where(
            Conversation.id == conv_id, Conversation.tenant_id == ctx.tenant.id
        )
    )
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return c


def _sugg_out(ctx: Context, s: Suggestion) -> SuggestionOut:
    out = SuggestionOut.model_validate(s)
    if s.document_id:
        d = docs.get(ctx.db, ctx.tenant.id, s.document_id)
        out.document_number, out.document_status = d.number, d.status.value
    return out


def _thread(ctx: Context, conv_id: uuid.UUID, *, mark_read: bool = True) -> ThreadOut:
    ctx.db.expire_all()
    c = _conv(ctx, conv_id)
    if mark_read and c.unread:
        c.unread = 0
        ctx.db.commit()
    msgs = list(
        ctx.db.scalars(
            select(Message)
            .where(Message.conversation_id == c.id)
            .order_by(Message.created_at, Message.id)
        )
    )
    suggs = list(
        ctx.db.scalars(
            select(Suggestion)
            .where(Suggestion.conversation_id == c.id)
            .order_by(Suggestion.created_at.desc())
            .limit(20)
        )
    )
    co = ConversationOut.model_validate(c)
    if c.party_id:
        p = ctx.db.get(Party, c.party_id)
        co.party_name = p.name if p else None
    co.open_suggestions = sum(1 for s in suggs if s.status == SuggestionStatus.open)
    return ThreadOut(
        conversation=co,
        messages=[MessageOut.model_validate(m) for m in msgs],
        suggestions=[_sugg_out(ctx, s) for s in suggs],
    )


@router.get("/whatsapp/conversations", response_model=list[ConversationOut])
def conversations(ctx: Context = Depends(get_context)) -> list[ConversationOut]:
    rows = ctx.db.execute(
        select(Conversation, Party.name)
        .outerjoin(Party, Party.id == Conversation.party_id)
        .where(Conversation.tenant_id == ctx.tenant.id)
        .order_by(Conversation.last_message_at.desc().nulls_last())
        .limit(200)
    ).all()
    open_counts = dict(
        ctx.db.execute(
            select(Suggestion.conversation_id, func.count())
            .where(
                Suggestion.tenant_id == ctx.tenant.id, Suggestion.status == SuggestionStatus.open
            )
            .group_by(Suggestion.conversation_id)
        ).all()
    )
    out = []
    for c, party_name in rows:
        co = ConversationOut.model_validate(c)
        co.party_name, co.open_suggestions = party_name, open_counts.get(c.id, 0)
        out.append(co)
    return out


@router.get("/whatsapp/conversations/{conv_id}", response_model=ThreadOut)
def thread(conv_id: uuid.UUID, ctx: Context = Depends(get_context)) -> ThreadOut:
    return _thread(ctx, conv_id)


@router.post("/whatsapp/conversations/{conv_id}/reply", response_model=ThreadOut)
def reply(conv_id: uuid.UUID, body: ReplyIn, ctx: Context = Depends(staff)) -> ThreadOut:
    c = _conv(ctx, conv_id)
    wa.send(ctx.db, ctx.tenant, c, body.text, ctx.user.id)
    ctx.db.commit()
    return _thread(ctx, conv_id)


def _suggestion(ctx: Context, sid: uuid.UUID) -> Suggestion:
    s = ctx.db.scalar(
        select(Suggestion)
        .where(Suggestion.id == sid, Suggestion.tenant_id == ctx.tenant.id)
        .with_for_update()
    )
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Suggestion not found")
    if s.status != SuggestionStatus.open:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Already {s.status.value}")
    return s


@router.post("/whatsapp/suggestions/{sid}/approve", response_model=ThreadOut)
def approve(sid: uuid.UUID, body: ApproveIn, ctx: Context = Depends(staff)) -> ThreadOut:
    """The human-in-the-loop step: issue the drafted order and/or send the (edited) reply."""
    s = _suggestion(ctx, sid)
    c = _conv(ctx, s.conversation_id)
    if body.issue_order and s.document_id:
        d = docs.get(ctx.db, ctx.tenant.id, s.document_id)
        if d.status.value == "draft":
            docs.issue_or_post(ctx.db, docs.Actor(tenant=ctx.tenant, user_id=ctx.user.id), d.id)
    if body.send_reply:
        wa.send(ctx.db, ctx.tenant, c, (body.reply_text or s.reply_draft).strip(), ctx.user.id)
    s.status, s.decided_by = SuggestionStatus.approved, ctx.user.id
    ctx.db.commit()
    return _thread(ctx, c.id)


@router.post("/whatsapp/suggestions/{sid}/dismiss", response_model=ThreadOut)
def dismiss(sid: uuid.UUID, ctx: Context = Depends(staff)) -> ThreadOut:
    s = _suggestion(ctx, sid)
    if s.document_id:
        d = docs.get(ctx.db, ctx.tenant.id, s.document_id, lock=True)
        if d.status.value == "draft":
            docs.delete_draft(ctx.db, d)  # don't leave orphan drafts behind
            s.document_id = None
    s.status, s.decided_by = SuggestionStatus.dismissed, ctx.user.id
    ctx.db.commit()
    return _thread(ctx, s.conversation_id)


@router.post("/whatsapp/conversations/{conv_id}/link", response_model=ThreadOut)
def link_party(conv_id: uuid.UUID, body: LinkIn, ctx: Context = Depends(staff)) -> ThreadOut:
    """Attach the chat to a customer (existing, or a new one from the WhatsApp profile),
    then re-run the agent on the latest message so it can draft the order."""
    c = _conv(ctx, conv_id)
    if body.party_id:
        p = ctx.db.scalar(
            select(Party).where(Party.id == body.party_id, Party.tenant_id == ctx.tenant.id)
        )
        if p is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
    else:
        n = (
            ctx.db.scalar(
                select(func.count()).select_from(Party).where(Party.tenant_id == ctx.tenant.id)
            )
            or 0
        ) + 1
        p = Party(
            tenant_id=ctx.tenant.id,
            code=f"WA-{n:04d}",
            name=(body.create_name or c.profile_name or f"+{c.wa_id}")[:200],
            registration_type=RegistrationType.unregistered,
            whatsapp=f"+{c.wa_id}",
            phone=f"+{c.wa_id}",
        )
        ctx.db.add(p)
        ctx.db.flush()
    c.party_id = p.id
    last = ctx.db.scalar(
        select(Message)
        .where(Message.conversation_id == c.id, Message.direction == MessageDirection.inbound)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    if last is not None and last.body and not last.body.startswith("["):
        for old in ctx.db.scalars(
            select(Suggestion).where(
                Suggestion.message_id == last.id, Suggestion.status == SuggestionStatus.open
            )
        ):
            old.status = SuggestionStatus.dismissed
        last.agent_status, last.agent_attempts = AgentStatus.pending, 0
        ctx.db.flush()
        agent.process(ctx.db, last.id)
    ctx.db.commit()
    return _thread(ctx, c.id)


# ---------------------------------------------------------------- settings


def _settings_out(ctx: Context) -> WhatsAppSettingsOut:
    t = ctx.tenant
    return WhatsAppSettingsOut(
        phone_number_id=t.whatsapp_phone_number_id,
        token_hint=t.whatsapp_token_hint,
        simulator=not t.whatsapp_token_encrypted,
    )


@router.get("/whatsapp/settings", response_model=WhatsAppSettingsOut)
def get_settings_(ctx: Context = Depends(get_context)) -> WhatsAppSettingsOut:
    return _settings_out(ctx)


@router.put("/whatsapp/settings", response_model=WhatsAppSettingsOut)
def put_settings(
    body: WhatsAppSettingsIn, ctx: Context = Depends(require_role(Role.owner))
) -> WhatsAppSettingsOut:
    deny_in_demo(ctx, "Connecting a WhatsApp number")
    if body.phone_number_id is not None:
        ctx.tenant.whatsapp_phone_number_id = body.phone_number_id.strip() or None
    if body.token is not None:
        ctx.tenant.whatsapp_token_encrypted = crypto.encrypt(body.token.strip())
        ctx.tenant.whatsapp_token_hint = crypto.hint(body.token.strip())
    try:
        ctx.db.commit()
    except Exception:
        ctx.db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That phone number id is used by another business"
        ) from None
    return _settings_out(ctx)
