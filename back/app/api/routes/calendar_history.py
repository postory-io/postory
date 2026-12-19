"""The calendar's Published feed — /api/v1/calendar/history/publications.

The body lives in ``services/calendar_history.py``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.calendar import PublicationsPage
from app.services.calendar_history import (
    InvalidCursor,
    PUBLICATIONS_PAGE,
    PUBLICATIONS_PAGE_MAX,
    list_publications,
)
from app.services.calendar_scope import require_connection, validate_scope


router = APIRouter(tags=["Calendar"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/history/publications")
def publications(
    current_user: CurrentUser,
    db: DbSession,
    cursor: Optional[str] = Query(None, max_length=120),
    limit: int = Query(PUBLICATIONS_PAGE, ge=1, le=PUBLICATIONS_PAGE_MAX),
    social_connection_id: Optional[str] = Query(None),
    kind: Literal["all", "direct"] = Query(
        "all", description='"direct": only "Publish now" deliveries (the calendar grid\'s own read).'
    ),
    publishing: bool = Query(
        False, description='Also the "Publish now" deliveries still going out, at the moment they started.'
    ),
    date_from: Optional[datetime] = Query(None, description="Only deliveries that went out at or after this instant."),
    date_to: Optional[datetime] = Query(None, description="Only deliveries that went out at or before this instant."),
) -> PublicationsPage:
    """The Published feed: every delivery that went out — scheduled and
    "Publish now" alike — newest first by when it went out, one page after
    ``cursor`` (the previous page's ``next_cursor``). ``kind`` and the dates
    narrow it to one window's direct deliveries (the calendar grid)."""
    conn_uuid, is_all, is_none = validate_scope(social_connection_id)
    if not is_all and not is_none and conn_uuid is not None:
        require_connection(db, current_user.id, conn_uuid)
    try:
        return list_publications(
            db, current_user.id, cursor=cursor, limit=limit,
            social_connection_id=conn_uuid, no_account_only=is_none,
            direct_only=kind == "direct", publishing=publishing, delivered_from=date_from, delivered_to=date_to,
        )
    except InvalidCursor:
        raise HTTPException(status_code=422, detail="Invalid cursor")
