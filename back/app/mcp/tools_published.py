"""Deliveries Postory actually sent: the read-only history (``list_published``)
and the two changes a sent post takes over MCP (``published_post_ops``): its text on
the network (``edit_published_post``) and a comment under it
(``comment_on_published_post``). Deleting
it from the network is the user's own act, by hand or over /api/v1 only."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone as utc_timezone
from typing import Annotated, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import anyio.to_thread
from pydantic import Field

from app.mcp import published_ops, published_post_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import clamp, decode_cursor, invalid_argument, is_bare_date, parse_uuid
from app.mcp.draft_inputs import PartDelay
from app.mcp.registry import SCOPE_PUBLISH, SCOPE_READ, RateClass, ToolClass, mcp_tool
from app.mcp.tools_removal import post_target
from app.mcp.user_time import caller_zone

Instant = Annotated[Optional[str], Field(max_length=40)]
#: What ``list_published`` reads when a bound is left out (a real API script asked with neither).
DEFAULT_PERIOD = timedelta(days=30)
ConnectionId = Annotated[Optional[str], Field(max_length=36)]
Cursor = Annotated[Optional[str], Field(max_length=512)]
Timezone = Annotated[Optional[str], Field(max_length=64)]
PostId = Annotated[str, Field(max_length=36)]
DeliveryId = Annotated[Optional[str], Field(max_length=36)]
#: The web's own bound (``routes/platform_deletions.PlatformEditRequest``); the
#: network's limit is checked by the service.
EditText = Annotated[str, Field(min_length=1, max_length=70000)]


def _bound(value: str, name: str, zone: Optional[ZoneInfo], clock: Optional[ZoneInfo]) -> datetime:
    """``zone`` is the ``timezone`` passed. ``clock``, the user's saved one, reads
    a bare date only: a clock time with no offset is never guessed."""
    try:
        instant = datetime.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise invalid_argument(f"{name} must be an ISO 8601 date or datetime.")
    if zone is None and is_bare_date(value):
        zone = clock
    if instant.tzinfo is None:
        if zone is None:
            raise invalid_argument(
                f"{name} needs an ISO 8601 offset or the timezone parameter."
            )
        instant = instant.replace(tzinfo=zone)
    try:
        return instant.astimezone(utc_timezone.utc)
    except OverflowError:  # year 1 east of UTC, year 9999 west of it
        raise invalid_argument(f"{name} is outside the supported date range.")


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List published deliveries")
async def list_published(
    since: Instant = None,
    until: Instant = None,
    connection_id: ConnectionId = None,
    timezone: Timezone = None,
    limit: int = published_ops.LIST_DEFAULT,
    cursor: Cursor = None,
) -> dict:
    """What Postory delivered in a period.

    Publish-now and scheduled sends, posts deleted since too: delivery history,
    not a check that a post is still live. It does not include posts made directly on the platform. `since`
    is inclusive, `until` exclusive; without them, the last 30 days. A bare date is its
    midnight on the user's clock, or in the IANA `timezone` passed; a
    date-time needs that or an offset. Daylight saving handled. Filter by
    actual send time, not the scheduled slot. The named account, else the default; 2+ accounts and
    no default: every account (`accounts`), each item naming its `account`.

    Each item names `source` (`publish_now` or `scheduled`), `kind` (`post`,
    `reply`, or unknown after Postory draft deletion), `status`, a short copy,
    `delivered_at`, and any recorded permalink. `deleted_from_platform: true`:
    the user deleted it from the platform through Postory; it has no permalink.
    `id` is `edit_published_post`'s `delivery_id`; no tool deletes a post from
    its network (`note`).
    `partial` means some thread parts
    went out; `in_progress` may still send more. `coverage` names gaps. Page
    `next_cursor` while `has_more` with the same account and range. No [$credits or
    $]writes. The user sees a card: sum it up, never relist the posts.
    """
    try:
        zone = ZoneInfo(timezone) if timezone else None
    except (ZoneInfoNotFoundError, ValueError):
        raise invalid_argument("timezone must be a valid IANA timezone name.")
    caller = resolve_caller()
    if cursor and not (since and until):
        # A later page keeps the range its first page read, not a new "now".
        saved = decode_cursor(cursor)
        since = since or str(saved.get("f") or "") or None
        until = until or str(saved.get("t") or "") or None
    clock = None
    if zone is None and any(value and is_bare_date(value) for value in (since, until)):
        clock = await anyio.to_thread.run_sync(caller_zone, caller.user_id)
    end = _bound(until, "until", zone, clock) if until else datetime.now(utc_timezone.utc)
    try:
        start = _bound(since, "since", zone, clock) if since else end - DEFAULT_PERIOD
    except OverflowError:
        raise invalid_argument("until is outside the supported date range.")
    if start >= end:
        raise invalid_argument("since and until must be increasing ISO 8601 instants.")
    params = {
        "since": start, "until": end,
        "connection_id": parse_uuid(connection_id, "connection_id"),
        "limit": clamp(limit, published_ops.LIST_CAP, published_ops.LIST_DEFAULT),
        "cursor": cursor,
    }
    return await anyio.to_thread.run_sync(
        published_ops.run_list_published, caller, params
    )


@mcp_tool(
    title="Edit a published post on its network",
    scope=SCOPE_PUBLISH,
    tool_class=ToolClass.PUBLISH,
    rate_class=RateClass.WRITE,
    # The live public post changes at once and is not changed back from here.
    # No Postory confirmation: only an immediate publish asks.
    destructive=True, open_world=True,
    # Up to the network's 30 s answer, then Postory's copy (the class's 15 s is a dispatch's).
    timeout_s=45.0,
    extract_targets=post_target,
)
async def edit_published_post(post_id: PostId, text: EditText, delivery_id: DeliveryId = None) -> dict:
    """Replace part 1's text of a post that went out, on its network, then in
    Postory. The live public post changes at once: only when the user asks.
    Free. Networks: {networks_with:edit_published}, within their length limit.

    `post_id`, `delivery_id`: a `list_published` item's `post_id` and `id`.
    None named: the post's one delivery that takes an edit; several:
    `delivery_choice_required` lists them, ask the user which. `not_editable`:
    each delivery says why; give the user `post_url`.

    No tool deletes a sent post from its network: only the user, in Postory
    (`post_url`). `cancel_scheduled` stops a queued one.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        published_post_ops.edit, caller, parse_uuid(post_id, "post_id"),
        parse_uuid(delivery_id, "delivery_id"), text,
    )


@mcp_tool(
    title="Comment on a published post",
    scope=SCOPE_PUBLISH,
    tool_class=ToolClass.PUBLISH,
    rate_class=RateClass.WRITE,
    # A public comment, queued: `cancel_scheduled` and the app stop it until it goes.
    destructive=False, open_world=True,
    extract_targets=post_target,
)
async def comment_on_published_post(
    post_id: PostId, text: EditText, delay_seconds: PartDelay = None,
    delivery_ids: Annotated[Optional[list[str]], Field(max_length=50)] = None,
) -> dict:
    """Add the user's own comment (a link, say) under a post that went out: now, or
    `delay_seconds` from now (60-7200). Only when asked. Not out yet: `update_draft`
    `first_comment`.

    `post_id`, `delivery_ids`: `list_published` items' `post_id` and `id`s; none named:
    every account it is live on. Networks: {networks_with:first_comment}[$; on X it is
    one post of the plan$]. Tell the user when each goes out (`added`) and who takes none
    (`skipped`). `cancel_scheduled` with a `delivery_id` stops one that waits.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        published_post_ops.comment, caller, parse_uuid(post_id, "post_id"), text, delay_seconds,
        [parse_uuid(i, "delivery_ids") for i in delivery_ids or []], [],
    )
