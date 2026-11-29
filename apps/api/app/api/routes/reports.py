import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response

from app.core.deps import Context, get_context, require_role
from app.models import Role
from app.schemas import AgingRow, StatementOut, TaxRegisterOut
from app.services import reports

router = APIRouter(prefix="/reports", tags=["reports"])
finance = require_role(Role.owner, Role.accountant)


@router.get("/statement/{party_id}", response_model=StatementOut)
def party_statement(
    party_id: uuid.UUID,
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    ctx: Context = Depends(get_context),
) -> StatementOut:
    """Running balance for one customer or supplier. Positive = they owe the business."""
    return reports.statement(ctx.db, ctx.tenant.id, party_id, date_from, date_to)


@router.get("/aging", response_model=list[AgingRow])
def aging(
    kind: Literal["receivable", "payable"] = "receivable",
    as_of: date | None = None,
    ctx: Context = Depends(finance),
) -> list[AgingRow]:
    return reports.aging(ctx.db, ctx.tenant.id, kind, as_of or date.today())


@router.get("/tax-register", response_model=TaxRegisterOut)
def tax_register(
    response: Response,
    kind: Literal["output", "input"] = "output",
    date_from: date = Query(alias="from"),
    date_to: date = Query(alias="to"),
    format: Literal["json", "csv"] = "json",
    ctx: Context = Depends(finance),
) -> TaxRegisterOut | Response:
    """Sales tax register for a period: output (sales, less credit notes) or input (bills)."""
    reg = reports.tax_register(ctx.db, ctx.tenant.id, kind, date_from, date_to)
    if format == "csv":
        name = f"{kind}-tax-{date_from}-{date_to}.csv"
        return Response(
            reports.tax_register_csv(reg),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )
    return reg
