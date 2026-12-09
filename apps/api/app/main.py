from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.routes import (
    ai,
    audit,
    auth,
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
from app.services import audit as audit_hooks
from app.services.documents import DocError
from app.services.stock import StockError  # registers the audit flush hook

settings = get_settings()
_ = audit_hooks

app = FastAPI(
    title="agentic-erp-fbr API",
    version="0.5.0",
    description="Multi-tenant ERP with FBR digital invoicing and a WhatsApp CRM agent.",
)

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


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok"}


@app.exception_handler(DocError)
@app.exception_handler(StockError)
async def business_rule_error(_: Request, exc: Exception) -> JSONResponse:
    """Business-rule violations from the service layer become clean 4xx responses."""
    err = exc if isinstance(exc, DocError | StockError) else DocError(str(exc))
    return JSONResponse(status_code=err.status, content={"detail": err.message})
