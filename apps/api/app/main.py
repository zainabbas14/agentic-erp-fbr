import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.routes import (
    ai,
    audit,
    auth,
    dashboard,
    demo,
    documents,
    fbr,
    members,
    meta,
    parties,
    payments,
    products,
    reports,
    stock,
    tenants,
    warehouses,
    whatsapp,
)
from app.core.config import get_settings
from app.core.db import engine
from app.core.observability import configure_logging, request_context
from app.core.ratelimit import redis_ok
from app.services import audit as audit_hooks
from app.services.documents import DocError
from app.services.stock import StockError  # registers the audit flush hook

settings = get_settings()
_ = audit_hooks
configure_logging(settings.json_logs)

if problems := settings.production_problems():
    # Refuse to start in production with development secrets.
    raise RuntimeError(
        "ENVIRONMENT=production but these settings still have development values: "
        + ", ".join(problems)
    )

app = FastAPI(
    title="agentic-erp-fbr API",
    version="1.0.0",
    description="Multi-tenant ERP with FBR digital invoicing and a WhatsApp CRM agent.",
    # Public demo server: keep the interactive docs, they're part of the showcase.
)
app.middleware("http")(request_context)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(tenants.router)
app.include_router(members.router)
app.include_router(audit.router)
app.include_router(products.router)
app.include_router(parties.router)
app.include_router(warehouses.router)
app.include_router(stock.router)
app.include_router(documents.router)
app.include_router(payments.router)
app.include_router(reports.router)
app.include_router(fbr.router)
app.include_router(whatsapp.router)
app.include_router(ai.router)
app.include_router(meta.router)
app.include_router(dashboard.router)
app.include_router(demo.router)


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    """Liveness and readiness: fails (500) if the database is unreachable. Redis only
    backs rate limits, which fail open, so it is reported but doesn't fail the check."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok", "redis": "ok" if redis_ok() else "down"}


@app.exception_handler(DocError)
@app.exception_handler(StockError)
async def business_rule_error(_: Request, exc: Exception) -> JSONResponse:
    """Business-rule violations from the service layer become clean 4xx responses."""
    err = exc if isinstance(exc, DocError | StockError) else DocError(str(exc))
    return JSONResponse(status_code=err.status, content={"detail": err.message})


logging.getLogger("app").info("API started (%s)", settings.environment)
