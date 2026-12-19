"""Reference data API routes."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.api.deps import get_session_user
from app.models.user import User
from app.services.llm.local_ai_access import permissions
from app.schemas.reference import AllReferencesResponse
from app.services.reference import references_with_default

router = APIRouter(prefix="/references", tags=["References"])


@router.get("", response_model=AllReferencesResponse, response_model_exclude_unset=True)
def get_references(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User | None, Depends(get_session_user)] = None,
) -> AllReferencesResponse:
    """
    Get all reference data for dropdowns.

    Returns all reference tables (models, modes, niches, etc.)
    with 24-hour server-side caching, and the chat's default model, read live.

    This endpoint does not require authentication.
    """
    with permissions(user.agent_preferences if user else None):
        data = references_with_default(db)
    return AllReferencesResponse(**data)
