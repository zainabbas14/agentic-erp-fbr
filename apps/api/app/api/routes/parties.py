import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select

from app.api.routes._common import PARTY_WRITERS, commit_unique, merged
from app.core.deps import Context, get_context, require_role
from app.models import Party
from app.schemas import ImportResult, Listing, PartyIn, PartyOut, PartyPatch
from app.services import csv_import

router = APIRouter(prefix="/parties", tags=["customers & suppliers"])
writer = require_role(*PARTY_WRITERS)

PARTY_BOOLS = {"is_customer", "is_supplier", "is_active"}


def _get(ctx: Context, party_id: uuid.UUID) -> Party:
    p = ctx.db.scalar(
        select(Party).where(
            Party.id == party_id, Party.tenant_id == ctx.tenant.id, Party.deleted_at.is_(None)
        )
    )
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer/supplier not found")
    return p


@router.get("", response_model=Listing[PartyOut])
def list_parties(
    ctx: Context = Depends(get_context),
    type: Literal["customer", "supplier"] | None = None,
    q: str | None = Query(
        default=None, max_length=100, description="Search code, name, NTN, phone"
    ),
    active: bool | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Listing[PartyOut]:
    base = select(Party).where(Party.tenant_id == ctx.tenant.id, Party.deleted_at.is_(None))
    if type == "customer":
        base = base.where(Party.is_customer.is_(True))
    elif type == "supplier":
        base = base.where(Party.is_supplier.is_(True))
    if q:
        like = f"%{q.strip()}%"
        base = base.where(
            or_(
                Party.code.ilike(like),
                Party.name.ilike(like),
                Party.ntn.ilike(like),
                Party.cnic.ilike(like),
                Party.phone.ilike(like),
                Party.whatsapp.ilike(like),
            )
        )
    if active is not None:
        base = base.where(Party.is_active.is_(active))
    total = ctx.db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = ctx.db.scalars(base.order_by(Party.name).limit(limit).offset(offset))
    return Listing[PartyOut](items=[PartyOut.model_validate(p) for p in rows], total=total)


@router.post("", response_model=PartyOut, status_code=status.HTTP_201_CREATED)
def create_party(body: PartyIn, ctx: Context = Depends(writer)) -> Party:
    p = Party(tenant_id=ctx.tenant.id, **body.model_dump())
    ctx.db.add(p)
    commit_unique(ctx.db, "code")
    ctx.db.refresh(p)
    return p


@router.get("/{party_id}", response_model=PartyOut)
def get_party(party_id: uuid.UUID, ctx: Context = Depends(get_context)) -> Party:
    return _get(ctx, party_id)


@router.patch("/{party_id}", response_model=PartyOut)
def update_party(party_id: uuid.UUID, body: PartyPatch, ctx: Context = Depends(writer)) -> Party:
    p = _get(ctx, party_id)
    new = merged(PartyIn, PartyIn.model_validate(p, from_attributes=True), body)
    for k, val in new.model_dump().items():
        setattr(p, k, val)
    commit_unique(ctx.db, "code")
    ctx.db.refresh(p)
    return p


@router.delete("/{party_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_party(party_id: uuid.UUID, ctx: Context = Depends(writer)) -> None:
    # M2 will block this once the party has invoices; for now it's a soft delete.
    p = _get(ctx, party_id)
    p.deleted_at = datetime.now(UTC)
    p.is_active = False
    ctx.db.commit()


@router.post("/import", response_model=ImportResult)
def import_parties(
    file: UploadFile = File(...),
    dry_run: bool = Query(default=True),
    ctx: Context = Depends(writer),
) -> ImportResult:
    """CSV columns: code, name, is_customer, is_supplier, registration_type, ntn, cnic, strn,
    province, address, phone, whatsapp, email, credit_limit, payment_terms_days."""
    try:
        rows = csv_import.parse(file.file.read())
    except csv_import.CsvError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    items, errors = csv_import.validate_rows(rows, PartyIn, key="code", bool_fields=PARTY_BOOLS)
    codes = [i.code for i in items]
    existing = {
        p.code: p
        for p in ctx.db.scalars(
            select(Party).where(Party.tenant_id == ctx.tenant.id, Party.code.in_(codes))
        )
    }
    if errors or dry_run:
        upd = sum(1 for c in codes if c in existing)
        return ImportResult(dry_run=True, created=len(items) - upd, updated=upd, errors=errors)

    created, updated = csv_import.apply(
        items,
        key="code",
        existing=existing,
        create=lambda i: ctx.db.add(Party(tenant_id=ctx.tenant.id, **i.model_dump())),
    )
    commit_unique(ctx.db, "code")
    return ImportResult(dry_run=False, created=created, updated=updated, errors=[])
