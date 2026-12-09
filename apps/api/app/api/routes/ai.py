import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select

from app.ai import ask as ask_mod
from app.ai import llm as llm_mod
from app.core.deps import Context, get_context, require_role
from app.models import AiRun, Role
from app.services import documents as docs
from app.services import risk

router = APIRouter(tags=["AI"])


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=500)


class AskOut(BaseModel):
    answer: str
    steps: list[dict[str, Any]]
    provider: str
    latency_ms: int


class FindingOut(BaseModel):
    level: str
    code: str
    message: str


@router.post("/ai/ask", response_model=AskOut)
def ask(body: AskIn, ctx: Context = Depends(require_role(Role.owner, Role.accountant))) -> AskOut:
    """Ask a question about your data. The model can only call read-only, tenant-scoped
    tools; the steps it took are returned alongside the answer."""
    try:
        model = llm_mod.get_llm()
    except llm_mod.LLMError:
        model = None
    ans = ask_mod.ask(model, ctx.db, ctx.tenant, body.question)
    model_name = llm_mod.describe()[1] if model else "rules-v1"
    ctx.db.add(
        AiRun(
            tenant_id=ctx.tenant.id,
            purpose="ask",
            provider=ans.provider,
            model=model_name,
            ok=True,
            latency_ms=ans.latency_ms,
            input_tokens=ans.input_tokens or None,
            output_tokens=ans.output_tokens or None,
            ref_id=None,
        )
    )
    ctx.db.commit()
    return AskOut(
        answer=ans.answer, steps=ans.steps, provider=ans.provider, latency_ms=ans.latency_ms
    )


@router.get("/documents/{doc_id}/risk", response_model=list[FindingOut])
def document_risk(doc_id: uuid.UUID, ctx: Context = Depends(get_context)) -> list[FindingOut]:
    d = docs.get(ctx.db, ctx.tenant.id, doc_id)
    return [
        FindingOut(level=f.level, code=f.code, message=f.message) for f in risk.check(ctx.db, d)
    ]


@router.get("/ai/status")
def ai_status(ctx: Context = Depends(get_context)) -> dict[str, Any]:
    """Which model is in use, and how it has behaved over the last 24 hours."""
    provider, model = llm_mod.describe()
    since = datetime.now(UTC) - timedelta(hours=24)
    rows = ctx.db.execute(
        select(
            AiRun.purpose,
            func.count(),
            func.avg(AiRun.latency_ms),
            func.sum(case((AiRun.ok.is_(False), 1), else_=0)),
            func.sum(AiRun.input_tokens),
            func.sum(AiRun.output_tokens),
        )
        .where(AiRun.tenant_id == ctx.tenant.id, AiRun.created_at >= since)
        .group_by(AiRun.purpose)
    ).all()
    return {
        "provider": provider,
        "model": model,
        "last_24h": [
            {
                "purpose": p,
                "calls": n,
                "avg_latency_ms": int(avg or 0),
                "errors": int(err or 0),
                "input_tokens": int(ti or 0),
                "output_tokens": int(to or 0),
            }
            for p, n, avg, err, ti, to in rows
        ],
    }
