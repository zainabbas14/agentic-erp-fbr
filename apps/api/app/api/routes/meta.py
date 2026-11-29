from fastapi import APIRouter, Depends

from app.core.deps import Context, get_context
from app.core.validators import PROVINCES, UOMS
from app.models import SaleType
from app.schemas.inventory import STANDARD_RATE

router = APIRouter(tags=["meta"])


@router.get("/meta")
def meta(_: Context = Depends(get_context)) -> dict[str, object]:
    """Reference lists for forms, so the web app never hard-codes them."""
    return {
        "uoms": list(UOMS),
        "provinces": list(PROVINCES),
        "sale_types": [s.value for s in SaleType],
        "standard_tax_rate": str(STANDARD_RATE),
    }
