from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.routes import (
    audit,
    auth,
    members,
    meta,
    parties,
    products,
    stock,
    tenants,
    warehouses,
)
from app.core.config import get_settings
from app.core.db import engine
from app.services import audit as audit_hooks  # registers the audit flush hook

settings = get_settings()
_ = audit_hooks

app = FastAPI(
    title="agentic-erp-fbr API",
    version="0.2.0",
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
app.include_router(meta.router)


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok"}
