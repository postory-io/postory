"""``/api/v1/feeds`` — the user's RSS / Atom feeds, whose new articles Postory
drafts in Studio (Settings > Feeds): the MCP feed tools' operations
(``mcp/tools_feeds.py``) over
the web's ``services/feeds/sources.py``, run through the guard like every v1
route.

Reads need ``postory:read``; changes ``postory:drafts``. Whatever arms or runs
automatic publishing also needs ``postory:publish``: adding a feed in
``auto_publish`` mode, a change that leaves it ``auto_publish`` and sends its
mode, accounts or ``is_active: true``, and checking an ``auto_publish`` feed.
Such a feed is the key's: revoking the key turns it off.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from fastapi import Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import idempotent, invoke
from app.edition_text import sold
from app.mcp import tools_feeds  # noqa: F401 — registers the operations
from app.services.feeds.sources import MAX_ACCOUNTS, MAX_SOURCES

router = public_router("Feeds")

FeedId = Annotated[str, Path(max_length=36)]
FeedMode = Literal["draft", "queue", "auto_publish"]
AccountIds = Annotated[list[Annotated[str, Field(max_length=36)]], Field(min_length=1, max_length=MAX_ACCOUNTS)]

_MODE = (
    "What each new draft does. `draft`: saved to Drafts. `queue`: a draft placed in the account's next free "
    "posting slot, not scheduled (posting slots off: an undated draft). `auto_publish` (needs `postory:publish`): "
    f"scheduled into a free slot at least an hour ahead and published then unless cancelled; slots off{sold(',', ' or')} no free "
    f"slot{sold(' or too few credits')} leave a draft."
)
_ACCOUNTS = (
    f"The accounts each draft is written for, 1 to {MAX_ACCOUNTS} `connection_id`s from `GET /accounts`; the first "
    f"is the Studio session's account. An account {sold('the plan suspended, or ')}on a network not open to the user"
    f"{sold(',')} gets none."
)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class FeedsAnswer(Answer):
    #: Each feed: ``id``, ``url``, ``title``, ``connection_ids``, ``mode``,
    #: ``is_active``, ``status`` (``active`` | ``off`` | ``paused_credits`` |
    #: ``paused_failing`` | ``paused_plan``, past what the plan runs), ``last_error``, ``drafted_count``, ``waiting_count``,
    #: ``wait_reason`` / ``wait_until``.
    feeds: list[dict] = Field(default_factory=list)
    max_feeds: int = MAX_SOURCES
    max_accounts: int = MAX_ACCOUNTS


class FeedAnswer(Answer):
    feed: Optional[dict] = None
    #: ``GET``: the newest 20 items, each ``status`` (``new`` | ``drafting`` |
    #: ``drafted`` | ``skipped`` | ``failed``), ``error``, ``post_id`` (its draft),
    #: ``wait_reason`` / ``wait_until``.
    items: Optional[list[dict]] = None
    #: Adding or checking: ``status`` (``ok`` | ``not_modified`` | ``failed``),
    #: ``new_items``, ``seeded``, ``error``.
    poll: Optional[dict] = None
    message: Optional[str] = None


class PreviewAnswer(Answer):
    #: ``url``, ``title``, ``site_url``, ``entry_count`` and the newest three ``entries``.
    preview: Optional[dict] = None


class DeletedAnswer(Answer):
    deleted: bool = True
    feed_id: Optional[str] = None
    message: Optional[str] = None


class PreviewFeedBody(_Body):
    url: Annotated[str, Field(min_length=1, max_length=2000)] = Field(description="The feed's http(s) URL.")


class CreateFeedBody(_Body):
    url: Annotated[str, Field(min_length=1, max_length=2000)] = Field(description="The feed's http(s) URL.")
    connection_ids: AccountIds = Field(description=_ACCOUNTS)
    mode: FeedMode = Field("draft", description=_MODE)


class UpdateFeedBody(_Body):
    """Only what is sent changes."""

    connection_ids: Optional[AccountIds] = Field(None, description=_ACCOUNTS)
    mode: Optional[FeedMode] = Field(None, description=_MODE)
    title: Optional[Annotated[str, Field(min_length=1, max_length=300)]] = Field(None, description="The feed's name.")
    is_active: Optional[bool] = Field(
        None, description="`false` stops it; `true` turns it on, lifts a pause and reads it now.",
    )


@router.get("/feeds", response_model=FeedsAnswer, openapi_extra=op("list_feeds"))
async def list_feeds(caller: ApiCaller) -> Response:
    """The user's feeds, newest first."""
    return await invoke("list_feeds", caller)


@router.post(
    "/feeds/preview", response_model=PreviewAnswer, openapi_extra=op("preview_feed"),
)
async def preview_feed(caller: ApiCaller, body: PreviewFeedBody) -> Response:
    """Read a URL as an RSS or Atom feed: its title and newest three items. Saves
    nothing; 30 an hour. Not a readable feed: `422 feed_unreadable` with `reason`
    (`not_a_feed`, `timeout`, `http_status`, `private_address`, …)."""
    return await invoke("preview_feed", caller, url=body.url)


@router.post(
    "/feeds", response_model=FeedAnswer, status_code=201,
    openapi_extra=op("create_feed", errors=(409,), idempotent=True),
)
async def create_feed(request: Request, caller: ApiCaller, body: CreateFeedBody) -> Response:
    """Follow a feed. Its current items are marked seen; Postory checks it hourly
    and each newer article becomes one Studio draft[$, 17 credits each on Claude Sonnet, 14 on Gemini 4 Hydrogen
    (a post and its link read; by your default text model)$], at most 3 an hour per feed[$ (out of credits, it pauses)$]. 20 an hour.
    Already followed: `409 feed_exists` with the feed's `feed_id`; 10 feeds
    already: `409 feed_limit`; not a readable feed: `422 feed_unreadable`."""

    async def answer() -> Response:
        return await invoke("create_feed", caller, status_code=201, **body.model_dump())

    return await idempotent(request, caller, answer)


@router.get("/feeds/{feed_id}", response_model=FeedAnswer, openapi_extra=op("get_feed", errors=(404,)))
async def get_feed(caller: ApiCaller, feed_id: FeedId) -> Response:
    """One feed and its newest 20 items with what became of each (a draft's
    `post_id` once drafted; `GET /drafts/{post_id}` opens it)."""
    return await invoke("get_feed", caller, feed_id=feed_id)


@router.patch(
    "/feeds/{feed_id}", response_model=FeedAnswer, openapi_extra=op("update_feed", errors=(404,)),
)
async def update_feed(caller: ApiCaller, feed_id: FeedId, body: UpdateFeedBody) -> Response:
    """Change a feed's accounts, mode or name, or turn it off or on. Turning it on
    reads it now: new articles become drafts[$, 17 credits each on Claude Sonnet, 14 on Gemini 4 Hydrogen$]."""
    return await invoke("update_feed", caller, feed_id=feed_id, **body.model_dump(exclude_none=True))


@router.post(
    "/feeds/{feed_id}/check", response_model=FeedAnswer, openapi_extra=op("check_feed", errors=(404,)),
)
async def check_feed(caller: ApiCaller, feed_id: FeedId) -> Response:
    """Read the feed now. New articles start drafting in the background[$, 17
    credits each$] (an off feed only collects them). 30 an hour."""
    return await invoke("check_feed", caller, feed_id=feed_id)


@router.delete("/feeds/{feed_id}", response_model=DeletedAnswer, openapi_extra=op("delete_feed", errors=(404,)))
async def delete_feed(caller: ApiCaller, feed_id: FeedId) -> Response:
    """Stop following a feed and drop its items list. Its drafts and posts stay."""
    return await invoke("delete_feed", caller, feed_id=feed_id)
