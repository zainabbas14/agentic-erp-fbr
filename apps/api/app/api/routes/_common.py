from typing import Any

from fastapi import HTTPException, status
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Role

MASTER_WRITERS = (Role.owner, Role.accountant)
PARTY_WRITERS = (Role.owner, Role.accountant, Role.sales)
STOCK_WRITERS = (Role.owner, Role.accountant)


def merged[M: BaseModel](model: type[M], current: BaseModel, patch: BaseModel) -> M:
    """Apply a partial update on top of the stored record and re-run full validation, so
    cross-field rules (e.g. exempt goods must be 0%) hold after every PATCH."""
    data: dict[str, Any] = {**current.model_dump(), **patch.model_dump(exclude_unset=True)}
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            e.errors(include_url=False, include_context=False, include_input=False),
        ) from None


def commit_unique(db: Session, what: str) -> None:
    """Commit, turning unique-key clashes into a readable 409."""
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        if "uq_" in str(e.orig):
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"That {what} is already in use"
            ) from None
        raise
