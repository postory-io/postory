"""MCP tools: changes to up to 10 posts at once, in one call.

| tool | scope | does |
|---|---|---|
| ``bulk_drafts`` | ``postory:drafts`` | archive |
| ``bulk_deliveries`` | ``postory:publish`` | schedule · reschedule · cancel |

**No preview and no confirmation**: each
call checks every item first and applies those that pass, answering per item;
one refused item never blocks the rest.
Only an immediate publish asks now (``tools_publish``). The old ``create`` /
``update`` actions were only a validator and went with the preview: drafts
are saved with ``create_draft`` / ``update_draft``, one call per item.

This module is the SURFACE (schema, docstrings, parsing); the operations are
``bulk_drafts_ops.py`` and ``bulk_delivery_ops.py``.

No permanent delete over MCP. ``bulk_drafts``
takes ``archive`` only since MCP 2.0.0; ``bulk_delete_drafts`` below is the
REST-only body ``POST /api/v1/drafts/bulk`` runs for action ``delete``
(registered by ``api/routes/v1/bulk.py``), the same ``bulk_drafts_ops.run``.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

import anyio.to_thread
from pydantic import Field, TypeAdapter, ValidationError

from app.mcp import audit, bulk_delivery_ops, bulk_drafts_ops, schedule_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import invalid_argument, parse_datetime, parse_uuid
from app.mcp.errors import McpFailure
from app.mcp.input_validation import InputModel, validation_issues
from app.mcp.registry import (
    SCOPE_DRAFTS,
    SCOPE_PUBLISH,
    RateClass,
    ToolClass,
    default_args_summary,
    mcp_tool,
)
from app.mcp.tools_publish import ConnectionId, IsoDateTime, PostId, ScheduledPostId
from app.mcp.user_time import zone_for

MAX_ITEMS = bulk_drafts_ops.MAX_ITEMS
#: A batch does up to ten preflights and writes; the per-class 15 s would cut
#: it in half.
BULK_TIMEOUT_S = 90.0


class BulkDraftItem(InputModel):
    # One draft in a batch (no docstring: it was served in the schema).

    post_id: PostId


class BulkDeliveryItem(InputModel):
    # One delivery in a batch; which fields apply depends on `action` (the
    # tool's docstring says it; no docstring, it was served in the schema).

    post_id: Optional[PostId] = None
    scheduled_at: IsoDateTime = None
    scheduled_post_id: Optional[ScheduledPostId] = None
    return_to_draft: bool = True


DraftItems = Annotated[list[BulkDraftItem], Field(min_length=1, max_length=MAX_ITEMS)]
#: One value is a JSON Schema ``const``; ``enum`` too, as every other choice
#: list reads, for clients that build a form from it (Make, n8n, Zapier).
ArchiveAction = Annotated[Literal["archive"], Field(json_schema_extra={"enum": ["archive"]})]
DeliveryItems = Annotated[list[BulkDeliveryItem], Field(min_length=1, max_length=MAX_ITEMS)]


def _field(value, name: str):
    """A field however it arrived — model over the wire, dict in-process."""
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def _rows(items, model) -> list:
    if not items:
        raise invalid_argument("items must hold at least one item.")
    if len(items) > MAX_ITEMS:
        raise invalid_argument(
            f"A batch holds at most {MAX_ITEMS} items. Split the list into "
            f"batches of {MAX_ITEMS}."
        )
    try:
        return TypeAdapter(list[model]).validate_python(items)
    except ValidationError as exc:
        raise McpFailure(
            "items are not shaped as expected.", code="invalid_argument",
            issues=validation_issues(exc, set(model.model_fields), "items"),
        ) from None


def _draft_ids(items) -> list:
    out, seen = [], set()
    for index, raw in enumerate(_rows(items, BulkDraftItem)):
        post_id = parse_uuid(_field(raw, "post_id"), f"items[{index}].post_id")
        if post_id is None:
            raise invalid_argument(f"items[{index}]: needs post_id.")
        if post_id in seen:
            raise invalid_argument(f"items[{index}]: that post is already in this batch.")
        seen.add(post_id)
        out.append(post_id)
    return out


_DELIVERY_FIELDS = {
    "schedule": {"post_id", "scheduled_at"},
    "reschedule": {"scheduled_post_id", "scheduled_at"},
    "cancel": {"scheduled_post_id", "return_to_draft"},
}


def _delivery_items(action: str, items, zone=None) -> list[dict]:
    out = []
    for index, raw in enumerate(_rows(items, BulkDeliveryItem)):
        where = f"items[{index}]"
        if raw.model_fields_set - _DELIVERY_FIELDS[action]:
            raise invalid_argument(f"{where}: fields are not supported for this action.")
        if action == "schedule":
            post_id = parse_uuid(_field(raw, "post_id"), f"{where}.post_id")
            at = schedule_ops.parse_when(_field(raw, "scheduled_at"), f"{where}.scheduled_at", zone)
            if post_id is None or at is None:
                raise invalid_argument(f"{where}: schedule takes post_id and scheduled_at.")
            out.append({"post_id": post_id, "scheduled_at": at})
        elif action == "reschedule":
            row_id = parse_uuid(_field(raw, "scheduled_post_id"), f"{where}.scheduled_post_id")
            at = parse_datetime(_field(raw, "scheduled_at"), f"{where}.scheduled_at", zone)
            if row_id is None or at is None:
                raise invalid_argument(
                    f"{where}: reschedule takes scheduled_post_id and scheduled_at."
                )
            out.append({"scheduled_post_id": row_id, "scheduled_at": at})
        else:
            row_id = parse_uuid(_field(raw, "scheduled_post_id"), f"{where}.scheduled_post_id")
            if row_id is None:
                raise invalid_argument(f"{where}: cancel takes scheduled_post_id.")
            flag = _field(raw, "return_to_draft")
            out.append({"scheduled_post_id": row_id, "return_to_draft": flag is not False})
    return out


def _summary(kwargs: dict) -> dict:
    """Action and item count — never the items' content."""
    ids = default_args_summary({"connection_id": kwargs.get("connection_id")})
    return audit.summarize(
        action=kwargs.get("action"),
        items_count=len(kwargs.get("items") or []) or None,
        **ids,
    )


def delete_summary(kwargs: dict) -> dict:
    """``bulk_delete_drafts``'s audit summary: action ``delete``, as the batch it was."""
    return _summary({**kwargs, "action": "delete"})


def _result_summary(result) -> dict:
    """Counts, and for a schedule batch what it queued, priced.

    ``credits`` mirrors ``schedule_draft``'s audit key: a NUMBER read off the
    answer, so the AI-apps activity log shows what a batch queued. Absent when
    the call priced nothing: a cancel, a reschedule, or an account publishing
    costs no credits on.
    """
    if not isinstance(result, dict):
        return {}
    out = audit.summarize(applied=result.get("applied"), refused=result.get("refused"))
    credits = result.get("credits")
    if isinstance(credits, (int, float)) and not isinstance(credits, bool):
        out["credits"] = credits
    return out


@mcp_tool(
    title="Archive drafts",
    scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE,
    # The bucket is taken once for the whole list inside.
    rate_class=RateClass.NONE,
    # Destructive like `archive_draft`: it removes up to 10 drafts from the
    # active set, even with restore. Not open-world: nothing leaves Postory.
    destructive=True,
    timeout_s=BULK_TIMEOUT_S, summarize_args=_summary, summarize_result=_result_summary,
)
async def bulk_drafts(action: ArchiveAction, items: DraftItems) -> dict:
    """Archive 1-10 drafts in one call (items `{post_id}`; more than 10: batches
    of 10). Done in this call.

    `archive` is what "remove" or "delete" means. One that never went
    out moves to Postory's Archive and `restore_draft` brings it back; no tool deletes for good: if the user asks to
    delete it permanently, only they can, by hand in the Postory Archive (the answer's
    `archive_url`). One that went out: `duplicate_draft` copies it.

    Each item follows `archive_draft` rules (a scheduled post: cancel its
    delivery first). `results` say per item whether it applied (`ok`) or why
    not (`error`); one refused item never stops the rest. A card shows the user the posts; the reply need not repeat them.
    """
    if action != "archive":
        # The SDK refuses another value by the schema; an in-process call too.
        raise McpFailure(
            "action must be archive.", code="invalid_argument",
            hint="No tool deletes for good: only the user can delete a post that never went out, by hand in the Postory Archive.",
        )
    caller = resolve_caller()
    params = {"action": "archive", "post_ids": _draft_ids(items)}
    return await anyio.to_thread.run_sync(bulk_drafts_ops.run, caller, params)


async def bulk_delete_drafts(items: DraftItems) -> dict:
    """Delete 1-10 drafts PERMANENTLY — REST only (``POST /api/v1/drafts/bulk``
    action ``delete``), never an MCP tool. Each item follows
    ``delete_draft``'s rules; the DELETE bucket is taken once inside."""
    caller = resolve_caller()
    params = {"action": "delete", "post_ids": _draft_ids(items)}
    return await anyio.to_thread.run_sync(bulk_drafts_ops.run, caller, params)


@mcp_tool(
    title="Schedule, re-time or cancel posts",
    scope=SCOPE_PUBLISH, tool_class=ToolClass.PUBLISH,
    # One WRITE per call; inside, PUBLISH per delivery queued, DELETE per
    # delivery cancelled.
    rate_class=RateClass.WRITE,
    # Covers scheduling's later public send, overwrites and cancellation.
    # No new Postory confirmation step (directory accuracy).
    destructive=True, open_world=True,
    timeout_s=BULK_TIMEOUT_S, summarize_args=_summary, summarize_result=_result_summary,
)
async def bulk_deliveries(
    action: Literal["schedule", "reschedule", "cancel"],
    items: DeliveryItems,
    connection_id: ConnectionId = None,
) -> dict:
    """Schedule, re-time or cancel 1-10 deliveries in one call (one is fine;
    more: batches of 10). Done in this call.

    Times: ISO 8601 (no offset = the user's clock), 2 minutes to 30 days away. Delivery ids come from `list_scheduled`; a cancel or
    reschedule batch is one account.

    - `schedule`: items `{post_id, scheduled_at}`. A draft with several accounts
      is one delivery per account (each counts in the 10) unless `connection_id`
      names one. Posts not saved yet: `create_draft` `posts` with
      `scheduled_at`, one call. Each is checked like
      `schedule_draft`, posting pace included, against existing posts AND the
      batch's earlier items (10+ minutes apart per account).[$ If the balance
      cannot cover every delivery that passes, nothing is queued: `credit_limit`
      with `credits_needed`, `affordable` and `buy_url`.$] `scheduled_at:
      "next_slot"` puts each in the account's next free posting slot
      (`slots_off`, nothing queued, when an account's slots are off).
    - `reschedule`: items `{scheduled_post_id, scheduled_at}`. Moves a queued
      `pending` auto delivery in place, keeping its text[$,| and$] media[$ and price; free$],
      so never cancel and re-schedule to change a time.
    - `cancel`: items `{scheduled_post_id, return_to_draft}` (default true: the
      post becomes an editable draft again).

    `results`: one line per delivery, in order: `ok`, or `error`
    (`next_allowed_at` for a pace refusal; {creator_confirmed}, scheduled or re-timed:
    `preview_url`, which the user opens to confirm it); one refused item never stops the
    rest. Postory publishes each queued post at its time and notifies
    the user[$; `credits`, `credits_outlook`: as on
    `schedule_draft`$]. A card shows the user the posts and their times; the reply need not repeat them.
    """
    caller = resolve_caller()
    params = {
        "action": action,
        "items": _delivery_items(
            action, items, await zone_for(caller, *(_field(raw, "scheduled_at") for raw in items or []))),
        "connection_id": parse_uuid(connection_id, "connection_id"),
    }
    return await anyio.to_thread.run_sync(bulk_delivery_ops.run, caller, params)
