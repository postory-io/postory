"""``/api/v1/drafts/{post_id}/repeat`` and ``…/auto-plug`` — a post's repeat and its
Auto-plug, as the composer sets them: MCP's ``set_repeat`` and ``set_auto_plug``.
``GET /drafts/{post_id}`` reads
both (``draft.repeat``, ``draft.auto_plug``).

Both need the publish scope: a series schedules its own copies and a plug posts
under the user's post, with no further call.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from fastapi import Path, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import invoke
from app.mcp.tools_post_automation import WindowMinutes
from app.schemas.auto_plug import MAX_PLUG_REPLY_CHARS
from app.services.plugs.config import MAX_LIKES

router = public_router("Drafts")

PostId = Annotated[str, Path(max_length=36)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class RepeatAnswer(Answer):
    post_id: Optional[str] = None
    #: ``interval`` (null: no repeat), ``until`` (+ ``until_local``),
    #: ``next_occurrence_at`` (+ ``_local``; null when none is left or paused),
    #: ``source_post_id`` (a copy's original), ``paused_by_post_id`` (the unscheduled
    #: copy the series waits on; null: not paused) and ``warnings`` (``x_duplicate_content``).
    repeat: Optional[dict] = None
    message: Optional[str] = None


class SetRepeatBody(_Body):
    interval: Literal["1d", "3d", "1w", "2w", "1m"] = Field(
        description="From the post's delivery time: every day, 3 days, week, 2 weeks or calendar month.",
    )
    until: Optional[str] = Field(
        None, max_length=40,
        description="The last time a copy may fall (ISO 8601, in your Postory time zone when no offset; a bare date is that whole day "
        "in the user's timezone). Omitted: no end.",
    )


@router.put(
    "/drafts/{post_id}/repeat", response_model=RepeatAnswer,
    openapi_extra=op("set_repeat", errors=(404, 409, 422)),
)
async def put_repeat(caller: ApiCaller, post_id: PostId, body: SetRepeatBody) -> Response:
    """Repeat a post from its scheduled delivery (queued, or already sent by
    schedule): each occurrence is a new post on the same accounts, made up to
    24 h before it goes out. A post sent only by
    Publish now cannot repeat: duplicate it, schedule the copy, repeat that. A
    copy that cannot be scheduled stays a draft and pauses the series until it
    is scheduled or deleted (`paused_by_post_id`).
    Revoking this key stops the series and cancels its queued copies. Not
    scheduled, sent only by Publish now, a reply or a copy of a series: `409
    conflict`; a delivery on a network that takes no repeat: `422
    capability_unsupported`; an end before the first copy: `422
    repeat_until_before_first` (`first_occurrence_at`)."""
    return await invoke("set_repeat", caller, post_id=post_id, **body.model_dump(exclude_none=True))


@router.delete(
    "/drafts/{post_id}/repeat", response_model=RepeatAnswer, openapi_extra=op("set_repeat", errors=(404,)),
)
async def delete_repeat(caller: ApiCaller, post_id: PostId) -> Response:
    """Stop repeating: no new copies; copies already made stay."""
    return await invoke("set_repeat", caller, post_id=post_id, interval="off")


class AutoPlugAnswer(Answer):
    post_id: Optional[str] = None
    #: ``min_likes``, ``window_minutes``, ``reply``, ``repost``; ``accounts``
    #: (each ``runs``, else ``reason``) and each sent delivery's ``runs``
    #: (``status``, ``likes``, ``reply_url``, ``reason``). Null: no plug.
    auto_plug: Optional[dict] = None
    message: Optional[str] = None


class SetAutoPlugBody(_Body):
    """Only what is sent changes."""

    min_likes: Optional[int] = Field(
        None, ge=0, le=MAX_LIKES, description="Likes that fire it, 1-100,000; `0` removes the plug.",
    )
    window_minutes: Optional[WindowMinutes] = Field(
        None, description="Within this long after a delivery goes out; a new plug takes 1440 (24 h).",
    )
    reply: Optional[str] = Field(
        None, max_length=MAX_PLUG_REPLY_CHARS,
        description="Sent under the post's part 1, within each account's limit; `\"\"` sends none.",
    )
    repost: Optional[bool] = Field(None, description="Repost the post too.")


@router.put(
    "/drafts/{post_id}/auto-plug", response_model=AutoPlugAnswer,
    openapi_extra=op("set_auto_plug", errors=(404, 409, 422)),
)
async def put_auto_plug(caller: ApiCaller, post_id: PostId, body: SetAutoPlugBody) -> Response:
    """Set, change or remove a post's Auto-plug, as the composer does: once a
    delivery gets `min_likes` likes within `window_minutes`, Postory replies
    under its part 1 and/or reposts it, once. On a draft, a scheduled post, or a
    sent one while a delivery still watches (`409 auto_plug_settled` after).
    A plug no delivery would run: `409 auto_plug_unavailable` (`reason`)."""
    return await invoke("set_auto_plug", caller, post_id=post_id, **body.model_dump(exclude_none=True))
