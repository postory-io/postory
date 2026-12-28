"""``/api/v1/deliveries`` reads — scheduled and queued deliveries, published
posts, one delivery's status."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from fastapi import Path, Query, Response
from pydantic import Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import (
    ACCOUNT_ERRORS,
    BUY_URL,
    CREDITS_OUTLOOK,
    HELD_FOR_CREDITS,
    PLAN_ENDING,
    Answer,
    SoldBuyUrl,
    SoldHeld,
    SoldOutlook,
    SoldPlanEnding,
    cursor_query,
    limit_query,
    op,
    public_router,
)
from app.api.v1_invoke import invoke
from app.mcp import publish_ops, published_ops
from app.models.post_label import MAX_LABEL_NAME_CHARS

router = public_router("Deliveries")


class DeliveriesAnswer(Answer):
    account: Optional[dict[str, Any]] = None
    accounts: Optional[list[dict[str, Any]]] = None
    items: list[dict[str, Any]]
    has_more: Optional[bool] = None
    next_cursor: Optional[str] = None
    drafts: Optional[list[dict[str, Any]]] = None
    drafts_outside_range: Optional[bool] = Field(
        default=None, description="Only with `include=drafts` and a range: true when these accounts have more drafts "
        "on days outside it (`GET /drafts` lists them).")
    drafts_not_queued: Optional[bool] = Field(
        default=None, description="Only when `items` is empty and `include=drafts` was not asked: true when these "
        "accounts have drafts that are not scheduled (`GET /drafts` lists them).")
    published: Optional[list[dict[str, Any]]] = None
    publish_now_failed: Optional[list[dict[str, Any]]] = None
    next_post_at: Optional[str] = Field(
        default=None, description="Only when the asked range is empty and not over: when the next queued post "
        "of the listed accounts goes out (ISO 8601).")
    credits_outlook: SoldOutlook = CREDITS_OUTLOOK
    plan_ending: SoldPlanEnding = PLAN_ENDING
    held_for_credits: SoldHeld = HELD_FOR_CREDITS
    buy_url: SoldBuyUrl = BUY_URL


class PublishedAnswer(Answer):
    account: Optional[dict[str, Any]] = None
    accounts: Optional[list[dict[str, Any]]] = None
    period: Optional[dict[str, Any]] = None
    items: list[dict[str, Any]]
    has_more: Optional[bool] = None
    next_cursor: Optional[str] = None


class DeliveryStatusAnswer(Answer):
    status: Optional[str] = None
    held_for_credits: SoldHeld = HELD_FOR_CREDITS
    buy_url: SoldBuyUrl = BUY_URL


@router.get("/deliveries", response_model=DeliveriesAnswer, openapi_extra=op("list_scheduled", errors=(404,)))
async def get_deliveries(
    caller: ApiCaller,
    status: Annotated[Optional[Literal["active", "failed", "published", "all"]], Query(
        description="`active` (default: queued or in flight, soonest first), `failed`, `published` or `all` "
        "(those three newest first).",
    )] = None,
    connection_id: Annotated[Optional[str], Query(
        max_length=36,
        description="The account: a `connection_id` from `GET /accounts`. Omitted: the default account, else the "
        "only one; 2+ accounts and no default: every account in one list (`accounts` names them).",
    )] = None,
    since: Annotated[Optional[str], Query(
        max_length=40, description="Only deliveries scheduled from this time (ISO 8601, in your Postory time zone when no offset).",
    )] = None,
    until: Annotated[Optional[str], Query(
        max_length=40,
        description="Only deliveries scheduled up to this time (ISO 8601, in your Postory time zone when no offset); a bare date "
        "includes that whole day.",
    )] = None,
    limit: Annotated[Optional[int], limit_query(publish_ops.LIST_CAP, publish_ops.LIST_DEFAULT, "deliveries")] = None,
    cursor: Annotated[Optional[str], cursor_query(512)] = None,
    tag: Annotated[Optional[str], Query(
        max_length=MAX_LABEL_NAME_CHARS, description="Only posts with this label (its name).",
    )] = None,
    include: Annotated[Optional[list[Literal["drafts", "published"]]], Query(
        max_length=2,
        description="First page only: `drafts` adds `drafts` (the listed accounts' drafts dated in the range), "
        "`published` adds `published` (what went out in the range, publish-now too; no `since`: the 7 days "
        "before `until`).",
    )] = None,
) -> Response:
    """Scheduled and queued deliveries (default `active`), soonest first, of
    one account or, unnamed with 2+ and no default, of all of them.
    `tag`: only posts with that label. Each row names its account
    (`connection_id`, `platform`, `handle`), `media_count`, `media_url` and
    `url`; `include` adds the drafts and published posts of the same range. A
    failed row with `superseded: true` went out on that account later: history,
    not a failure to send again. `failed`'s first page adds `publish_now_failed`:
    failed Publish now deliveries still waiting (they have no scheduled row)."""
    return await invoke(
        "list_scheduled", caller, status=status, connection_id=connection_id,
        since=since, until=until, limit=limit, cursor=cursor, tag=tag, include=include,
    )


@router.get(
    "/deliveries/published", response_model=PublishedAnswer, openapi_extra=op("list_published", errors=ACCOUNT_ERRORS),
)
async def get_published(
    caller: ApiCaller,
    since: Annotated[Optional[str], Query(
        max_length=40,
        description="From this send time (inclusive): a date, its midnight in `timezone` or else in the user's, "
        "or an ISO 8601 date-time with an offset or read in `timezone`. Omitted: 30 days before `until`.",
    )] = None,
    until: Annotated[Optional[str], Query(
        max_length=40,
        description="Up to this send time (exclusive): a date, its midnight in `timezone` or else in the user's, "
        "or an ISO 8601 date-time with an offset or read in `timezone`. Omitted: now.",
    )] = None,
    connection_id: Annotated[Optional[str], Query(
        max_length=36,
        description="The account: a `connection_id` from `GET /accounts`. Omitted: the default account, else the "
        "only one; 2+ accounts and no default: every account (`accounts`), each item with its `account`.",
    )] = None,
    timezone: Annotated[Optional[str], Query(
        max_length=64,
        description="An IANA time zone (e.g. `Europe/Warsaw`) for a `since`/`until` without an offset, daylight "
        "saving included. Omitted: a date is in the user's timezone, a date-time needs an offset.",
    )] = None,
    limit: Annotated[Optional[int], limit_query(published_ops.LIST_CAP, published_ops.LIST_DEFAULT, "posts")] = None,
    cursor: Annotated[Optional[str], cursor_query(512)] = None,
) -> Response:
    """Posts published through Postory between `since` and `until` (without them, the last 30 days). One the user deleted from its platform
    through Postory has `deleted_from_platform: true` and no `permalink`."""
    return await invoke(
        "list_published", caller, since=since, until=until, connection_id=connection_id,
        timezone=timezone, limit=limit, cursor=cursor,
    )


@router.get(
    "/deliveries/{task_id}", response_model=DeliveryStatusAnswer,
    openapi_extra=op("get_publish_status", errors=(404,)),
)
async def get_delivery(caller: ApiCaller, task_id: Annotated[str, Path(max_length=36)]) -> Response:
    """Where one publish stands: queued, publishing, published or failed, per part. `superseded: true` on a
    failed one: the post went out on that account later (history, not a failure to send again)."""
    return await invoke("get_publish_status", caller, task_id=task_id)
