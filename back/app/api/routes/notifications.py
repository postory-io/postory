"""Notifications HTTP surface — bell counter, list, mark-read, delete."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.notification import (
    IdsRequest,
    NotificationResponse,
    PaginatedNotificationsResponse,
    UnreadCountResponse,
)
from app.services import notifications as svc


router = APIRouter(prefix="/v1/notifications", tags=["Notifications"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=PaginatedNotificationsResponse)
def list_notifications(
    current_user: CurrentUser,
    db: DbSession,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    unread_only: bool = Query(False),
) -> PaginatedNotificationsResponse:
    items, total, unread_count = svc.list_for_user(
        db,
        current_user.id,
        page=page,
        page_size=page_size,
        unread_only=unread_only,
    )
    return PaginatedNotificationsResponse(
        items=[NotificationResponse.model_validate(n) for n in items],
        total=total,
        unread_count=unread_count,
        page=page,
        page_size=page_size,
        has_more=page * page_size < total,
    )


@router.get("/recent", response_model=list[NotificationResponse])
def list_recent_notifications(
    current_user: CurrentUser,
    db: DbSession,
    limit: int = Query(5, ge=1, le=20),
) -> list[NotificationResponse]:
    items = svc.list_recent(db, current_user.id, limit=limit)
    return [NotificationResponse.model_validate(n) for n in items]


@router.get("/unread-count", response_model=UnreadCountResponse)
# Sync on purpose — same reason as GET /api/v1/calendar/timer/active: polled by
# every open tab every ~2.5s, and the body is a blocking DB call with nothing to
# await, so `async def` only put that call on the event loop.
def unread_count(
    current_user: CurrentUser, db: DbSession
) -> UnreadCountResponse:
    return UnreadCountResponse(count=svc.count_unread(db, current_user.id))


@router.post("/mark-read", response_model=UnreadCountResponse)
def mark_read(
    body: IdsRequest, current_user: CurrentUser, db: DbSession
) -> UnreadCountResponse:
    svc.mark_read(db, current_user.id, body.ids)
    return UnreadCountResponse(count=svc.count_unread(db, current_user.id))


@router.post("/delete", response_model=UnreadCountResponse)
def delete_notifications(
    body: IdsRequest, current_user: CurrentUser, db: DbSession
) -> UnreadCountResponse:
    svc.delete(db, current_user.id, body.ids)
    return UnreadCountResponse(count=svc.count_unread(db, current_user.id))
