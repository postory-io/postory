"""Repeat a post on an interval — set, read, clear.

Login session only (``get_current_active_user`` refuses API keys and MCP
tokens): the web app's routes. MCP's ``set_repeat`` and ``PUT|DELETE
/api/v1/drafts/{post_id}/repeat`` run the same engine;
a write here takes over a series an AI app set. Thin handlers
over ``services/posts/repeat.py``; the copies are made by the beat
``spawn-repeat-posts``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.scheduled_post import storable_instant
from app.services.posts import repeat as service

router = APIRouter(prefix="/posts", tags=["Posts"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

RepeatInterval = Literal["1d", "3d", "1w", "2w", "1m"]


class SetRepeatRequest(BaseModel):
    """``1m`` is a calendar month; ``until`` (optional) is the last moment an occurrence may fall."""

    interval: RepeatInterval
    until: Optional[datetime] = None

    @field_validator("until")
    @classmethod
    def until_is_storable(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None:  # a naive end is read as UTC (``repeat._utc``)
            storable_instant(v if v.tzinfo else v.replace(tzinfo=timezone.utc), "until")
        return v


class RepeatWarningResponse(BaseModel):
    # x_duplicate_content: X refuses a post identical to a recent one of the
    # same account, so a copy there may be refused.
    code: Literal["x_duplicate_content"]
    connection_ids: list[UUID]


class RepeatResponse(BaseModel):
    post_id: UUID
    interval: Optional[RepeatInterval] = None
    until: Optional[datetime] = None
    # The next occurrence no copy exists for yet; null when the post does not
    # repeat, the series has ended, or it is paused (paused_by_post_id).
    next_occurrence_at: Optional[datetime] = None
    # Set when this post is one occurrence of a series: the series' original post.
    source_post_id: Optional[UUID] = None
    # The copy left as an unscheduled draft that the series waits on: no copy
    # is made until it is scheduled or deleted. Null: not paused.
    paused_by_post_id: Optional[UUID] = None
    warnings: list[RepeatWarningResponse] = []


def _response(state: service.RepeatState) -> RepeatResponse:
    return RepeatResponse(
        post_id=state.post_id,
        interval=state.interval,
        until=state.until,
        next_occurrence_at=state.next_occurrence_at,
        source_post_id=state.source_post_id,
        paused_by_post_id=state.paused_by_post_id,
        warnings=[
            RepeatWarningResponse(code=w.code, connection_ids=w.connection_ids)
            for w in state.warnings
        ],
    )


@router.get("/{post_id}/repeat", response_model=RepeatResponse)
def get_post_repeat(post_id: UUID, current_user: CurrentUser, db: DbSession) -> RepeatResponse:
    """The post's repeat: interval, end, next occurrence and warnings."""
    return _response(service.repeat_state(db, current_user, post_id))


@router.put("/{post_id}/repeat", response_model=RepeatResponse)
def set_post_repeat(
    post_id: UUID, body: SetRepeatRequest, current_user: CurrentUser, db: DbSession
) -> RepeatResponse:
    """Repeat a scheduled or published post: a new post for each occurrence, on the same accounts."""
    return _response(service.set_repeat(db, current_user, post_id, body.interval, body.until))


@router.delete("/{post_id}/repeat", response_model=RepeatResponse)
def clear_post_repeat(post_id: UUID, current_user: CurrentUser, db: DbSession) -> RepeatResponse:
    """Stop repeating: no new copies; the copies already made stay."""
    return _response(service.clear_repeat(db, current_user, post_id))
