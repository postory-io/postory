"""``POST /api/v1/drafts/bulk`` and ``POST /api/v1/deliveries/bulk`` — up to
10 drafts or deliveries in one call: the MCP tools ``bulk_drafts`` and
``bulk_deliveries`` (``mcp/bulk_drafts_ops.py``,
``mcp/bulk_delivery_ops.py``). Each item is checked first and applied if it
passes, answered per item in ``results``; one refused item never stops the
rest. No confirmation.

Drafts' action ``delete`` is REST-only: it runs the operation
``bulk_delete_drafts`` — the same ``bulk_drafts_ops.run``, scope, bucket
(DELETE, taken once inside) and audit summary (``action``, ``items_count``,
``applied``/``refused``); ``archive`` runs the MCP tool ``bulk_drafts``.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import (
    CREDITS_OUTLOOK, PLAN_ENDING, Answer, SoldOutlook, SoldPlanEnding, op, public_router,
)
from app.api.v1_invoke import api_operation, invoke
from app.mcp import tools_bulk
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_DRAFTS, ToolClass
from app.mcp.tools_bulk import MAX_ITEMS, DeliveryItems, DraftItems
from app.mcp.tools_publish import ConnectionId

drafts_router = public_router("Drafts")
deliveries_router = public_router("Deliveries")

api_operation(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE,
    # The bucket is taken once for the whole list inside (DELETE).
    rate_class=RateClass.NONE, timeout_s=tools_bulk.BULK_TIMEOUT_S,
    title="Delete drafts permanently", destructive=True,
    summarize_args=tools_bulk.delete_summary, summarize_result=tools_bulk._result_summary,
)(tools_bulk.bulk_delete_drafts)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class BulkDraftsBody(_Body):
    action: Literal["archive", "delete"] = Field(
        description="`archive` (one that never went out can be restored) or `delete` (permanent, with the drafts' "
        "attachments).",
    )
    items: DraftItems = Field(description=f"1 to {MAX_ITEMS} drafts, each `{{post_id}}`, each at most once.")


class BulkDeliveriesBody(_Body):
    action: Literal["schedule", "reschedule", "cancel"] = Field(
        description="`schedule` queues drafts, `reschedule` re-times queued deliveries, `cancel` cancels them.",
    )
    items: DeliveryItems = Field(
        description=f'1 to {MAX_ITEMS} items. `schedule`: `{{post_id, scheduled_at}}` (`"next_slot"` = the account\'s '
        "next free slot; `409 slots_off`, nothing queued, when its posting slots are off); `reschedule`: `{scheduled_post_id, scheduled_at}`; `cancel`: "
        "`{scheduled_post_id, return_to_draft}`.",
    )
    connection_id: ConnectionId = Field(
        None, description="`schedule` only: queue only this account of a several-account draft.",
    )


class BulkAnswer(Answer):
    results: list[dict[str, Any]]
    applied: Optional[int] = None
    refused: Optional[int] = None
    #: An archive batch: the posts list's Archive tab (restore one never sent, or delete by hand).
    archive_url: Optional[str] = Field(
        None, description="An archive batch: the Postory Archive's link, where a post that never went out is "
        "restored, or deleted by hand.",
    )
    credits_outlook: SoldOutlook = CREDITS_OUTLOOK
    plan_ending: SoldPlanEnding = PLAN_ENDING


@drafts_router.post("/drafts/bulk", response_model=BulkAnswer, openapi_extra=op("bulk_drafts"))
async def post_drafts_bulk(caller: ApiCaller, body: BulkDraftsBody) -> Response:
    """Archive (restorable if never published) or delete (permanent) 1-10 drafts
    (`items: [{post_id}]`). A scheduled post is refused until its delivery is
    cancelled; a post that was ever published is never deleted."""
    fields = body.model_dump(exclude_none=True, exclude_unset=True)
    if fields.get("action") == "delete":
        fields.pop("action")
        return await invoke("bulk_delete_drafts", caller, **fields)
    return await invoke("bulk_drafts", caller, **fields)


@deliveries_router.post(
    "/deliveries/bulk", response_model=BulkAnswer, openapi_extra=op("bulk_deliveries", errors=(402,)),
)
async def post_deliveries_bulk(caller: ApiCaller, body: BulkDeliveriesBody) -> Response:
    """Schedule, re-time or cancel 1-10 deliveries (times 2 minutes to 30 days
    away; a several-account draft is one delivery per account).[$ A schedule
    batch the balance cannot cover queues nothing: `402 credit_limit` with
    `credits_needed` and `affordable`. A post that costs credits is charged
    when it publishes.$]"""
    return await invoke("bulk_deliveries", caller, **body.model_dump(exclude_none=True, exclude_unset=True))


router = APIRouter()
router.include_router(drafts_router)
router.include_router(deliveries_router)
