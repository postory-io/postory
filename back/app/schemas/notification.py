"""Notification schemas — request/response shapes for the bell + /notifications page."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    title: str
    body: Optional[str] = None
    data: Optional[dict[str, Any]] = None
    read_at: Optional[datetime] = None
    created_at: datetime


class PaginatedNotificationsResponse(BaseModel):
    items: list[NotificationResponse]
    total: int
    unread_count: int
    page: int
    page_size: int
    has_more: bool


class UnreadCountResponse(BaseModel):
    count: int


class IdsRequest(BaseModel):
    """Body for mark-read / delete. Omit `ids` (or pass null) to apply to all."""

    ids: Optional[list[uuid.UUID]] = None
