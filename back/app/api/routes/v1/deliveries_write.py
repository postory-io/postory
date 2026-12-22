"""``/api/v1/deliveries`` writes — move a queued delivery to another time,
cancel it, or remove a dead one.

Cancel is the MCP ``cancel_scheduled``. Re-timing on MCP is one action of
``bulk_deliveries``; a single re-time is the REST-only operation
``reschedule_delivery``, which runs the very same check and apply
(``mcp/reschedule_ops``) for one row and takes the same bucket (one WRITE,
free otherwise), so its refusals keep their own code and status.

Removing a cancelled, failed or skipped delivery for good is the REST-only
operation ``remove_delivery``: the calendar's own remove
(``services/publish/delivery_remove``), never an MCP tool — a permanent delete is
the user's own act, which the API may do and MCP may not;
MCP stops a delivery with ``cancel_scheduled``.

All are ``POST …/{scheduled_post_id}/<action>``: ``GET /deliveries/{task_id}``
already owns the bare id path, and an OpenAPI document may not hold two
templates that differ only by a parameter's name.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Annotated, Optional

import anyio.to_thread
from fastapi import Path, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import api_operation, invoke
from app.mcp import networks
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_datetime
from app.mcp.id_kinds import parse_id
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_PUBLISH, ToolClass
from app.mcp.user_time import zone_for

router = public_router("Deliveries")


def _targets(kwargs: dict, result) -> dict:
    from app.mcp.tools_publish import _schedule_targets

    return _schedule_targets(kwargs, result)

ScheduledPostId = Annotated[str, Path(max_length=36)]


def _reschedule(caller, scheduled_post_id, scheduled_at) -> dict:
    from app.database import SessionLocal
    from app.mcp import reschedule_ops
    from app.mcp.gates import require_publisher
    from app.mcp.user_time import localize

    db = SessionLocal()
    try:
        user = require_publisher(db, caller)
        item = {"scheduled_post_id": scheduled_post_id, "scheduled_at": scheduled_at}
        entry = reschedule_ops.check(db, caller, user, item, defaultdict(list), set(), {})
        # The check's reads end here, as in the batch: the apply takes its
        # locks in their declared order on a fresh transaction.
        db.rollback()
        try:
            return localize(reschedule_ops.apply(db, caller, user, entry), user)
        except Exception:
            db.rollback()
            raise
    finally:
        db.close()


@api_operation(
    scope=SCOPE_PUBLISH, tool_class=ToolClass.PUBLISH, rate_class=RateClass.WRITE,
    title="Re-time a scheduled post",
)
async def reschedule_delivery(scheduled_post_id: str, scheduled_at: str) -> dict:
    """Move one queued ``pending`` auto delivery in place — text, media and
    price kept, nothing charged (``bulk_deliveries`` action ``reschedule``)."""
    caller = resolve_caller()
    row_id = parse_id(scheduled_post_id, "scheduled_post_id")
    at = parse_datetime(scheduled_at, "scheduled_at", await zone_for(caller, scheduled_at))
    return await anyio.to_thread.run_sync(_reschedule, caller, row_id, at)


@api_operation(
    scope=SCOPE_PUBLISH, tool_class=ToolClass.PUBLISH, rate_class=RateClass.DELETE,
    title="Remove a dead delivery", destructive=True, extract_targets=_targets,
)
async def remove_delivery(scheduled_post_id: str) -> dict:
    """Delete one cancelled, failed or skipped delivery for good, as the
    calendar's remove does; never an MCP tool."""
    from app.mcp import published_post_ops

    caller = resolve_caller()
    row_id = parse_id(scheduled_post_id, "scheduled_post_id")
    return await anyio.to_thread.run_sync(published_post_ops.remove, caller, row_id)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class RescheduleBody(_Body):
    scheduled_at: Annotated[str, Field(max_length=40)] = Field(
        description="The new time: ISO 8601 (in your Postory time zone when it has no offset), 2 minutes to 30 days from now.",
    )


class CancelBody(_Body):
    return_to_draft: Optional[bool] = Field(
        None,
        description="Default `true`: the post becomes an editable draft again once it has no other queued or "
        "delivered delivery. `false` only cancels this delivery.",
    )


class RescheduledAnswer(Answer):
    scheduled_post_id: Optional[str] = None
    scheduled_at: Optional[str] = None
    #: The same instant at the user's own offset (``mcp/user_time.py``).
    scheduled_at_local: Optional[str] = None
    previous_scheduled_at: Optional[str] = None


class CancelledAnswer(Answer):
    status: Optional[str] = None
    scheduled_at: Optional[str] = None
    scheduled_at_local: Optional[str] = None


@router.post(
    "/deliveries/{scheduled_post_id}/reschedule", response_model=RescheduledAnswer,
    openapi_extra=op("reschedule_delivery", errors=(404, 409)),
)
@networks.doc
async def post_reschedule(
    caller: ApiCaller, scheduled_post_id: ScheduledPostId, body: RescheduleBody,
) -> Response:
    """Move a queued delivery to `scheduled_at` (2 minutes to 30 days away),
    keeping its text[$,| and$] media[$ and price. Free$]; the posting pace is checked. A {creator_confirmed}
    delivery was confirmed for its time, so a new one is `409 tiktok_consent_required` with a `preview_url`: the
    account's owner confirms it there; until then the old time stands."""
    return await invoke(
        "reschedule_delivery", caller, scheduled_post_id=scheduled_post_id,
        scheduled_at=body.scheduled_at,
    )


@router.post(
    "/deliveries/{scheduled_post_id}/cancel", response_model=CancelledAnswer,
    openapi_extra=op("cancel_scheduled", errors=(404, 409)),
)
async def post_cancel(
    caller: ApiCaller, scheduled_post_id: ScheduledPostId, body: Optional[CancelBody] = None,
) -> Response:
    """Cancel a queued delivery. With `return_to_draft` (the default) the post
    becomes an editable draft again once nothing else holds it, and that
    removes the delivery: its id is then `404` here and on `/remove`. Nothing
    is published or deleted from a network."""
    return await invoke(
        "cancel_scheduled", caller, scheduled_post_id=scheduled_post_id,
        **(body.model_dump(exclude_none=True) if body else {}),
    )


class RemovedDeliveryAnswer(Answer):
    removed: Optional[bool] = None
    scheduled_post_id: Optional[str] = None
    post_id: Optional[str] = None
    post_status: Optional[str] = Field(
        None, description="The post's status afterwards: `draft` when nothing else holds it scheduled or "
        "published, else `scheduled` or `archived`.",
    )


@router.post(
    "/deliveries/{scheduled_post_id}/remove", response_model=RemovedDeliveryAnswer,
    openapi_extra=op("remove_delivery", errors=(404, 409)),
)
async def post_remove(caller: ApiCaller, scheduled_post_id: ScheduledPostId) -> Response:
    """Remove a cancelled, failed or skipped delivery for good, as the
    calendar's remove does. A queued, in-flight or delivered one is refused
    (`409 delivery_not_removable`, its `delivery_status`), and so is a failed thread
    whose first parts are live (`409 thread_part_live`: cancel it to keep the
    record). A cancel that returned the post to draft has already removed
    its delivery: `404 not_found`. Nothing is published or deleted from a
    network."""
    return await invoke("remove_delivery", caller, scheduled_post_id=scheduled_post_id)
