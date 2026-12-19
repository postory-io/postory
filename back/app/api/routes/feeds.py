"""Settings → Feeds (``/api/feeds``): RSS / Atom feeds that become Studio drafts.

Thin handlers over ``services/feeds/sources.py``, on the login session only
(owner's rows; another user's feed is 404). A refusal answers
``{"detail": {"code": …}}`` — the web words the code. Check now
polls in the request; the drafting it unlocks runs in the worker. The user's
own change: a feed they arm here is theirs, not an AI app's (``sources``). MCP
and ``/api/v1`` run the same service (``mcp/feed_ops.py``).
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.storable_text import StorableTextModel
from app.services.feeds import sources as service
from app.services.plan_limits import plan_features

router = APIRouter(prefix="/feeds", tags=["feeds"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

FeedMode = Literal["draft", "queue", "auto_publish"]
Url = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]

_STATUS = {"not_found": 404, "conflict": 409, "limit": 409, "invalid_argument": 422}


def _refuse(exc: service.FeedError) -> HTTPException:
    fields = {k: v for k, v in exc.fields.items() if v is not None}
    return HTTPException(status_code=_STATUS.get(exc.code, 422), detail={"code": exc.code, **fields})


class FeedResponse(BaseModel):
    id: str
    url: str
    title: Optional[str] = None
    site_url: Optional[str] = None
    connection_ids: list[str]
    mode: FeedMode
    is_active: bool
    #: ``active`` | ``off`` | ``paused_credits`` | ``paused_failing`` | ``paused_plan``.
    status: str
    paused_reason: Optional[str] = None
    #: A fetch or parse code (``timeout``, ``not_a_feed`` …) from the last poll.
    last_error: Optional[str] = None
    failure_count: int
    last_polled_at: Optional[str] = None
    next_poll_at: Optional[str] = None
    created_at: Optional[str] = None
    drafted_count: int
    #: Items waiting for or in their Studio turn.
    waiting_count: int
    #: Why the waiting items are not being written now (``drafts.WAIT_REASONS``):
    #: ``off`` | ``failing`` | ``credits`` | ``capped`` | ``in_line``; null when
    #: none waits or the next starts now.
    wait_reason: Optional[str] = None
    #: ``capped``: when the hourly cap lets the next item start.
    wait_until: Optional[str] = None


class FeedsResponse(BaseModel):
    feeds: list[FeedResponse]
    max_feeds: int
    max_accounts: int


class FeedPreviewEntry(BaseModel):
    title: Optional[str] = None
    url: Optional[str] = None
    published_at: Optional[str] = None


class FeedPreviewResponse(BaseModel):
    url: str
    title: Optional[str] = None
    site_url: Optional[str] = None
    entry_count: int
    entries: list[FeedPreviewEntry]


class PollResponse(BaseModel):
    #: ``ok`` | ``not_modified`` | ``failed``.
    status: str
    new_entries: int
    seeded: int
    error: Optional[str] = None


class FeedPollResponse(BaseModel):
    feed: FeedResponse
    poll: PollResponse


class FeedEntryResponse(BaseModel):
    id: str
    title: Optional[str] = None
    url: Optional[str] = None
    published_at: Optional[str] = None
    #: ``new`` | ``drafting`` | ``drafted`` | ``skipped`` | ``failed``.
    status: str
    #: ``seeded`` | ``stale`` | ``no_post`` | ``timeout`` | ``no_account`` |
    #: ``account_suspended`` | ``network_not_available`` | ``start_failed`` |
    #: ``save_refused`` | ``not_scheduled`` | ``slots_off``.
    error: Optional[str] = None
    post_id: Optional[str] = None
    session_id: Optional[str] = None
    created_at: Optional[str] = None
    #: A ``new`` item's reason to wait (as the feed's ``wait_reason``).
    wait_reason: Optional[str] = None
    wait_until: Optional[str] = None


class FeedEntriesResponse(BaseModel):
    feed_id: str
    entries: list[FeedEntryResponse]


class PreviewFeedRequest(StorableTextModel):
    url: Url


class CreateFeedRequest(StorableTextModel):
    url: Url
    connection_ids: list[str] = Field(min_length=1, max_length=service.MAX_ACCOUNTS)
    mode: FeedMode = "draft"


class UpdateFeedRequest(StorableTextModel):
    connection_ids: Optional[list[str]] = Field(default=None, min_length=1, max_length=service.MAX_ACCOUNTS)
    mode: Optional[FeedMode] = None
    title: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]] = None
    is_active: Optional[bool] = None


def _poll(result) -> PollResponse:
    return PollResponse(status=result.status, new_entries=result.new_entries, seeded=result.seeded, error=result.error)


@router.get("", response_model=FeedsResponse)
def list_feeds(current_user: CurrentUser, db: DbSession) -> FeedsResponse:
    """The user's feeds, newest first."""
    return FeedsResponse(
        feeds=[FeedResponse(**row) for row in service.list_sources(db, current_user.id)],
        max_feeds=plan_features.cap(current_user, "feeds"),
        max_accounts=service.MAX_ACCOUNTS,
    )


@router.post("/preview", response_model=FeedPreviewResponse)
@limiter.limit("30/hour")
def preview_feed(request: Request, body: PreviewFeedRequest, current_user: CurrentUser) -> FeedPreviewResponse:
    """Read a URL as a feed: its title and newest three items. Saves nothing."""
    try:
        return FeedPreviewResponse(**service.preview(body.url))
    except service.FeedError as exc:
        raise _refuse(exc) from None


@router.post("", response_model=FeedPollResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("20/hour")
def create_feed(request: Request, body: CreateFeedRequest, current_user: CurrentUser, db: DbSession) -> FeedPollResponse:
    """Add a feed. Its current items are recorded as seen; only later ones become drafts."""
    try:
        row, result = service.create_source(
            db, current_user.id, url=body.url, connection_ids=body.connection_ids, mode=body.mode,
        )
    except service.FeedError as exc:
        raise _refuse(exc) from None
    return FeedPollResponse(feed=FeedResponse(**row), poll=_poll(result))


@router.patch("/{feed_id}", response_model=FeedResponse)
def update_feed(feed_id: UUID, body: UpdateFeedRequest, current_user: CurrentUser, db: DbSession) -> FeedResponse:
    """Change the accounts, mode or name, or turn the feed on or off (on clears a pause)."""
    try:
        row = service.update_source(db, current_user.id, feed_id, body.model_dump(exclude_unset=True))
    except service.FeedError as exc:
        raise _refuse(exc) from None
    service.after_update(row, body.model_dump(exclude_unset=True))
    return FeedResponse(**row)


@router.get("/{feed_id}", response_model=FeedResponse)
@limiter.limit("1200/hour")
def get_feed(request: Request, feed_id: UUID, current_user: CurrentUser, db: DbSession) -> FeedResponse:
    """One feed's state — the web reads it while the drafting a check started runs."""
    try:
        return FeedResponse(**service.get_source(db, current_user.id, feed_id))
    except service.FeedError as exc:
        raise _refuse(exc) from None


@router.delete("/{feed_id}")
def delete_feed(feed_id: UUID, current_user: CurrentUser, db: DbSession) -> dict:
    """Remove a feed and its items list. Drafts it made stay."""
    try:
        service.delete_source(db, current_user.id, feed_id)
    except service.FeedError as exc:
        raise _refuse(exc) from None
    return {"deleted": True}


@router.post("/{feed_id}/check", response_model=FeedPollResponse)
@limiter.limit("30/hour")
def check_feed(request: Request, feed_id: UUID, current_user: CurrentUser, db: DbSession) -> FeedPollResponse:
    """Read the feed now; new items start drafting in the background."""
    try:
        row, result = service.check_now(db, current_user.id, feed_id)
    except service.FeedError as exc:
        raise _refuse(exc) from None
    service.after_check(row, result)
    return FeedPollResponse(feed=FeedResponse(**row), poll=_poll(result))


@router.get("/{feed_id}/entries", response_model=FeedEntriesResponse)
def list_feed_entries(
    feed_id: UUID, current_user: CurrentUser, db: DbSession,
    limit: Annotated[int, Query(ge=1, le=service.ENTRIES_PAGE)] = service.ENTRIES_PAGE,
) -> FeedEntriesResponse:
    """The feed's newest items and what became of each (a draft's id when drafted)."""
    try:
        rows = service.list_entries(db, current_user.id, feed_id, limit=limit)
    except service.FeedError as exc:
        raise _refuse(exc) from None
    return FeedEntriesResponse(feed_id=str(feed_id), entries=[FeedEntryResponse(**r) for r in rows])
