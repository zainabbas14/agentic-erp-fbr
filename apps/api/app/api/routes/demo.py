from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_public_db
from app.core.ratelimit import limit
from app.models import Role
from app.schemas import TokenOut
from app.services import demo
from app.services.auth import issue_tokens

router = APIRouter(prefix="/demo", tags=["live demo"])


@router.get("")
def demo_info() -> dict[str, object]:
    s = get_settings()
    return {"enabled": s.demo_enabled, "ttl_hours": s.demo_ttl_hours}


@router.post(
    "/start",
    response_model=TokenOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(limit("demo", lambda: get_settings().demo_limit_per_hour, 3600))],
)
def start_demo(response: Response, db: Session = Depends(get_public_db)) -> TokenOut:
    """Create a private sandbox business filled with sample data and log the visitor in
    as its owner. It is deleted automatically after DEMO_TTL_HOURS."""
    try:
        user, tenant_id = demo.start(db)
    except demo.DemoUnavailable as e:
        db.rollback()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    db.commit()
    return issue_tokens(response, user, tenant_id, Role.owner)
