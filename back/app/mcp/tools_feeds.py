"""MCP tools: the user's RSS / Atom feeds, whose new articles Postory drafts in
Studio (Settings > Feeds). ``/api/v1/feeds``
runs the same operations; the work is ``feed_ops.py`` over the web's
``services/feeds/sources.py``.

Reads on ``postory:read``; writes on ``postory:drafts`` (``delete_feed`` the
DELETE class, destructive: the feed and its items list go, its drafts stay).
Whatever arms or runs automatic publishing also needs ``postory:publish``
(``feed_ops`` docstring). ``preview_feed``, ``create_feed`` and ``check_feed``
fetch an arbitrary URL: open-world, a timeout past the fetch's 20 s deadline,
and the web's hourly limits. No confirmation.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Literal, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import feed_ops
from app.mcp.auth import resolve_caller
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, ToolClass, mcp_tool
from app.services.feeds.sources import MAX_ACCOUNTS

FeedId = Annotated[str, Field(max_length=36)]
FeedUrl = Annotated[str, Field(min_length=1, max_length=2000)]
FeedMode = Literal["draft", "queue", "auto_publish"]
ConnectionIds = Annotated[list[Annotated[str, Field(max_length=36)]], Field(min_length=1, max_length=MAX_ACCOUNTS)]
Title = Annotated[str, Field(min_length=1, max_length=300)]

#: Past the fetch's whole deadline (``services/feeds/fetch.DEADLINE_S``, 20 s).
FETCH_TIMEOUT_S = 30.0


async def _run(fn, *args):
    return await anyio.to_thread.run_sync(partial(fn, resolve_caller(), *args))


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List RSS feeds")
async def list_feeds() -> dict:
    """The user's RSS/Atom feeds, newest first: accounts, `mode`, `status` (active, off, [$paused_credits, $]paused_failing[$, paused_plan$]), `last_error`, counts, `wait_reason`. Free."""
    return await _run(feed_ops.list_feeds)


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Get an RSS feed")
async def get_feed(feed_id: FeedId) -> dict:
    """A feed and its newest 20 `items`: `status` (new, drafting, drafted, skipped, failed), `error`, `post_id` (its draft), `wait_reason`. Free."""
    return await _run(feed_ops.get_feed, feed_id)


@mcp_tool(
    scope=SCOPE_READ, tool_class=ToolClass.READ, open_world=True, timeout_s=FETCH_TIMEOUT_S,
    title="Preview an RSS feed",
)
async def preview_feed(url: FeedUrl) -> dict:
    """Read a URL as an RSS/Atom feed: title, newest 3 items. Saves nothing. Free; 30/h. Refused `feed_unreadable` (`reason`)."""
    return await _run(feed_ops.preview_feed, url)


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, rate_class=RateClass.WRITE, open_world=True,
    timeout_s=FETCH_TIMEOUT_S, title="Add an RSS feed",
)
async def create_feed(url: FeedUrl, connection_ids: ConnectionIds, mode: FeedMode = "draft") -> dict:
    """Follow a feed: its current items are marked seen; Postory checks it hourly and each newer article becomes one Studio draft for `connection_ids`[$, 17 credits each on Claude Sonnet$] (3/h per feed[$; pauses when credits run out$]).

    `mode`: `draft`; `queue` (a draft in the account's next free posting slot, not scheduled; slots off: undated); `auto_publish` (publish permission: scheduled 1 h+ ahead into a free slot, then published; slots off[$,| or$] no slot[$ or too few credits$] leave a draft; revoking this app turns the feed off). Accounts [$the plan suspended or $]on a network not open to the user get none. 20/h, 10 feeds. Refused `feed_exists` (`feed_id`), `feed_limit`, `feed_unreadable` (`reason`)."""
    return await _run(feed_ops.create_feed, url, connection_ids, mode)


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, rate_class=RateClass.WRITE, destructive=True,
    open_world=True, title="Change an RSS feed",
)
async def update_feed(
    feed_id: FeedId,
    connection_ids: Optional[ConnectionIds] = None,
    mode: Optional[FeedMode] = None,
    title: Optional[Title] = None,
    is_active: Optional[bool] = None,
) -> dict:
    """Change a feed; only what is sent changes. `is_active` true turns it on, lifts a pause and reads it now: new articles become drafts[$, paid as in create_feed$]. Modes as create_feed; setting an `auto_publish` feed's mode, accounts or `is_active` true needs the publish permission."""
    changes = {"connection_ids": connection_ids, "mode": mode, "title": title, "is_active": is_active}
    return await _run(feed_ops.update_feed, feed_id, changes)


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, rate_class=RateClass.WRITE, open_world=True,
    timeout_s=FETCH_TIMEOUT_S, title="Check an RSS feed now",
)
async def check_feed(feed_id: FeedId) -> dict:
    """Read a feed now. New articles draft in the background[$, paid as in create_feed$] (an off feed only collects them); get_feed shows them. An `auto_publish` feed needs the publish permission. 30/h."""
    return await _run(feed_ops.check_feed, feed_id)


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, rate_class=RateClass.DELETE, destructive=True,
    title="Remove an RSS feed",
)
async def delete_feed(feed_id: FeedId) -> dict:
    """Stop following a feed; its items list goes, the drafts and posts it made stay. To pause: update_feed is_active false."""
    return await _run(feed_ops.delete_feed, feed_id)
