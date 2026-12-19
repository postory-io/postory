"""``GET /{id}/stats`` — one published delivery's numbers, for the calendar's
stats popover.

A bare ``APIRouter`` that ``routes/scheduled_posts.py`` includes before its
action router, so it takes that router's prefix and tag
(``/api/v1/scheduled-posts``). Thin over ``services/delivery_stats.py``. Login
session only; another user's delivery is a 404 like a missing one.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.scheduled_post import DeliveryStatsResponse
from app.services import delivery_stats as service

router = APIRouter()
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/{scheduled_post_id}/stats", response_model=DeliveryStatsResponse)
def get_delivery_stats(
    scheduled_post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    days: int = Query(service.DAYS_DEFAULT, ge=1, le=service.DAYS_MAX),
) -> DeliveryStatsResponse:
    """The delivery's latest counts and its daily history (saved data only)."""
    try:
        body = service.delivery_stats(db, current_user.id, scheduled_post_id, days)
    except service.DeliveryNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scheduled post not found")
    return DeliveryStatsResponse.model_validate(body)
