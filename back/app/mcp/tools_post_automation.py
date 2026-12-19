"""MCP tools ``set_repeat`` and ``set_auto_plug``: a post's repeat (a new post per
occurrence) and its Auto-plug (a reply and/or repost once it gets likes), as the
composer sets them. ``PUT|DELETE
/api/v1/drafts/{post_id}/repeat`` and ``PUT …/auto-plug`` run the same
operations. The SURFACE; the work is ``post_automation_ops.py``.

Both need ``postory:publish`` (publish class, write bucket), as
``update_publish_settings``: each changes what goes out with no further
publish step — a series schedules its copies itself, a plug posts under the
user's post. No confirmation. ``get_draft`` reads both.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Literal, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import post_automation_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_PUBLISH, ToolClass, mcp_tool
from app.mcp.tools_drafts import PostId
from app.mcp.tools_removal import post_target
from app.mcp.user_time import caller_day_end
from app.schemas.auto_plug import MAX_PLUG_REPLY_CHARS
from app.services.plugs.config import MAX_LIKES

RepeatInterval = Literal["1d", "3d", "1w", "2w", "1m", "off"]
WindowMinutes = Literal[60, 360, 720, 1440, 4320, 10080]


@mcp_tool(
    scope=SCOPE_PUBLISH, tool_class=ToolClass.PUBLISH, rate_class=RateClass.WRITE,
    # The series publishes its copies with no further call (the indirect effect).
    destructive=True, open_world=True, idempotent=True,
    title="Repeat a post", extract_targets=post_target,
)
async def set_repeat(
    post_id: PostId,
    interval: RepeatInterval,
    until: Annotated[Optional[str], Field(max_length=40)] = None,
) -> dict:
    """Repeat a post from its scheduled delivery (queued or sent; no Publish-now one): each copy is a new post on the same accounts, made up to 24 h ahead[$ and charged when published$]. `interval` from its delivery time: `1d`, `3d`, `1w`, `2w`, `1m` (calendar month); `off` stops it (made copies stay). `until`: the last time a copy may fall (ISO 8601 at the user's offset; a bare date: their whole day); none: no end.

    A copy that cannot be scheduled stays a draft and pauses the series. Revoking this caller stops it and its queued copies. Refused (`conflict`, a `hint`): not scheduled (or what schedule_draft would refuse), a reply, a series copy (`source_post_id`); a network with none: `capability_unsupported`; `until` past or before the first copy (`repeat_until_before_first`, `first_occurrence_at`). Answers `repeat` with `next_occurrence_at` and `warnings` (X refuses a recent post's copy)."""
    caller = resolve_caller()
    target = parse_uuid(post_id, "post_id")
    last = await caller_day_end(caller, until, "until")
    return await anyio.to_thread.run_sync(partial(post_automation_ops.set_repeat, caller, target, interval, last))


@mcp_tool(
    scope=SCOPE_PUBLISH, tool_class=ToolClass.PUBLISH, rate_class=RateClass.WRITE,
    # The plug posts under the user's post once it fires (the indirect effect).
    destructive=True, open_world=True, idempotent=True,
    title="Set a post's Auto-plug", extract_targets=post_target,
)
async def set_auto_plug(
    post_id: PostId,
    min_likes: Annotated[Optional[int], Field(ge=0, le=MAX_LIKES)] = None,
    window_minutes: Optional[WindowMinutes] = None,
    reply: Annotated[Optional[str], Field(max_length=MAX_PLUG_REPLY_CHARS)] = None,
    repost: Optional[bool] = None,
) -> dict:
    """Set a post's Auto-plug as the composer does: once a delivery gets `min_likes` likes within `window_minutes` (default 1440) of going out, Postory sends `reply` under its part 1 and/or reposts it, once. Only what is sent changes; `min_likes` 0 removes it, `reply` `""` none. For a draft, a scheduled post, or a sent one while a delivery still watches (else `auto_plug_settled`). Free.

    Refused: no action (`auto_plug_no_action`), a reply over an account's limit (`auto_plug_reply_too_long`), no account's network takes it (`capability_unsupported`), no delivery would run it (`auto_plug_unavailable`, `reason`). Answers `auto_plug`: `accounts` (each `runs`, else `reason`) and each delivery's `runs`."""
    caller = resolve_caller()
    changes = {"min_likes": min_likes, "window_minutes": window_minutes, "reply": reply, "repost": repost}
    return await anyio.to_thread.run_sync(partial(
        post_automation_ops.set_auto_plug, caller, parse_uuid(post_id, "post_id"), changes,
    ))
