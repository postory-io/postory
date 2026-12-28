"""What every public ``/api/v1`` router shares: the route class that answers
refusals as problem+json, the documented error responses, and the base of the
thin response models.

A response model documents the operation's main keys only: the route returns
the operation's answer as is (``v1_invoke.invoke``), the same data the MCP tool
returns, so a key the model does not name still arrives.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from app.api.v1_invoke import ProblemRoute
from app.edition_text import SELLS, sold


class Problem(BaseModel):
    """RFC 9457 problem details; `code` is the stable contract."""

    model_config = ConfigDict(extra="allow")

    type: str
    title: str
    status: int
    code: str
    message: str
    acting_as: Optional[dict[str, Any]] = Field(
        default=None,
        description=f"The Postory user (`postory`{sold(', `plan`')}) and, once one is chosen, the social account "
        "the call acted for. Absent when no valid API key was read.",
    )


class Answer(BaseModel):
    """An operation's answer. ``acting_as`` names the Postory account and the
    social account the call acted on."""

    model_config = ConfigDict(extra="allow")

    acting_as: Optional[dict[str, Any]] = Field(default=None)


class CreditsOutlook(BaseModel):
    """Present only when the user's queued deliveries need more credits than
    the balance: unaffordable deliveries will be held unless the user buys credits."""

    credits_available: float
    queued_credits: float
    queued_deliveries: int
    covered: int = Field(description="How many queued deliveries, in time order, the balance pays for.")
    first_held_at: str = Field(description="When the first delivery the balance cannot pay for is due (UTC).")
    first_held_at_local: Optional[str] = None
    buy_url: str


#: ``credits_outlook`` on an answer that queues or lists deliveries.
CREDITS_OUTLOOK = Field(
    default=None,
    description="Only when the queue outruns the balance: `covered` counts affordable deliveries; cheaper later "
    "deliveries may still go out after `first_held_at`. Tell the user and offer `buy_url`.",
)


class PlanEnding(BaseModel):
    """Present only when nothing renews the account's plan or free month and posting stops with it: in its last
    14 days, or earlier when a queued post is due after it."""

    ends_at: str = Field(description="When it ends (UTC). Nothing is published after that.")
    ends_at_local: Optional[str] = None
    queued_after: int = Field(description="Queued deliveries due after the end, which will not go out.")
    buy_url: Optional[str] = None
    note: str


#: ``plan_ending`` on an answer that queues, lists or publishes a post.
PLAN_ENDING = Field(
    default=None,
    description="Only when the plan or free month ends with nothing renewing it and posting stops then. Tell the "
    "user.",
)


class HeldDelivery(BaseModel):
    """One held post on one account."""

    post_id: str
    connection_id: str
    republish: Optional[bool] = Field(
        default=None,
        description="`true`: already published on that account before the hold; schedule it with "
        "`allow_republish: true`.",
    )


class HeldForCredits(BaseModel):
    """Failed deliveries the publisher held because the account ran out of
    publish credits, with no later delivery of the same post to that account.
    Each listed row still held carries
    `held_for_credits: true`."""

    deliveries: list[HeldDelivery]
    count: int
    note: str
    hint_id: Optional[str] = None


#: ``held_for_credits`` on a delivery list or status.
HELD_FOR_CREDITS = Field(
    default=None,
    description="Only when listed deliveries are still held for credits: offer `buy_url`; once the user has "
    "credits, `POST /drafts/{post_id}/schedule` each of its `deliveries` again with its `connection_id` and a new "
    "`scheduled_at` (`allow_republish: true` where `republish`).",
)
#: ``buy_url`` beside ``held_for_credits``.
BUY_URL = Field(default=None, description="Where the user buys credits (with `held_for_credits`).")

# Only an edition that sells answers ``credits_outlook``, ``held_for_credits`` and ``buy_url``
# (``mcp/credit_outlook.py``, ``mcp/credit_holds.py``, ``mcp/links.buy_url``): elsewhere the
# fields and their models are left out of the document.
SoldOutlook = Optional[CreditsOutlook] if SELLS else SkipJsonSchema[Any]
SoldHeld = Optional[HeldForCredits] if SELLS else SkipJsonSchema[Any]
SoldPlanEnding = Optional[PlanEnding] if SELLS else SkipJsonSchema[Any]
SoldBuyUrl = Optional[str] if SELLS else SkipJsonSchema[Any]
#: ``balance_credits`` of a quote: spendable credits, none counted where nothing is sold (always null).
SoldBalance = Optional[float] if SELLS else SkipJsonSchema[Any]


_PROBLEM = {"model": Problem, "content": {"application/problem+json": {}}}

#: Refusals every public route can answer.
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {**_PROBLEM, "description": "No API key, or an invalid or revoked one"},
    403: {**_PROBLEM, "description": "The key lacks the scope, or access is paused"},
    422: {**_PROBLEM, "description": "A request parameter is not valid"},
    429: {**_PROBLEM, "description": "Rate limit spent; see Retry-After"},
}


def public_router(tag: str) -> APIRouter:
    """A public v1 router: problem+json refusals, the shared error responses."""
    return APIRouter(route_class=ProblemRoute, tags=[tag], responses=PROBLEM_RESPONSES)


#: Refusals only some routes answer: ``op(errors=…)`` names them per route.
ROUTE_ERRORS: dict[int, str] = {
    400: "The copy does not fit an account's network: `multipart_unsupported` (`network`, `connection_id`) is "
    "an account's own version of several parts for a network that posts one (LinkedIn), or a thread none of "
    "the draft's accounts takes; an account there with no own version gets part 1 of the thread",
    402: "Not enough credits; see `buy_url`",
    404: "Not found, or not this user's",
    409: "The state does not allow it now (already scheduled, changed, needs a choice…); branch on `code`",
    410: "Gone: the upload or link expired, or the file was not uploaded yet (`upload_not_found`)",
    413: f"The file is too large for the account{sold(' or the plan')}",
    415: "The file or the URL's answer is not an image, video or audio file this route takes "
    "(`unsupported_media_type`)",
    422: "A request parameter is not valid, or an account's network does not take what the post asks: "
    "`capability_unsupported` (`network`, `capability`, `capability_state`, `connection_id`), e.g. a first "
    "comment on a post only for LinkedIn. A shared first comment on a post for several networks is fine: "
    "only the accounts whose network takes one send it",
}

#: What a route that picks one social account by ``connection_id`` answers:
#: ``404`` for an id that is not this user's account, ``409
#: account_choice_required`` when it is left out with 2+ accounts and no
#: default (``accounts._one_account``).
ACCOUNT_ERRORS: tuple[int, ...] = (404, 409)

IDEMPOTENCY_PARAMETER: dict[str, Any] = {
    "name": "Idempotency-Key",
    "in": "header",
    "required": False,
    "description": (
        "Any unique string (1-255 characters). The first answer for this key is replayed for 24 hours "
        "(`Idempotent-Replayed: true`) without running anything again; the same key with a different "
        "request is `409 idempotency_conflict`."
    ),
    "schema": {"type": "string", "minLength": 1, "maxLength": 255},
}


def op(
    name: str, *, errors: tuple[int, ...] = (), idempotent: bool = False,
    responses: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """``openapi_extra`` naming the operation a route runs, the refusals it
    answers beyond :data:`PROBLEM_RESPONSES` (``errors``), whether it honours
    ``Idempotency-Key`` (``v1_invoke.idempotent``) and any other success
    status (``responses``). FastAPI merges it into the generated operation."""
    extra: dict[str, Any] = {"x-postory-operation": name}
    documented: dict[str, Any] = dict(responses or {})
    for status in errors:
        if status == 402 and not SELLS:  # nothing is sold here: no route runs out of credits
            continue
        documented[str(status)] = {
            "description": ROUTE_ERRORS[status],
            "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
        }
    if documented:
        extra["responses"] = documented
    if idempotent:
        extra["parameters"] = [IDEMPOTENCY_PARAMETER]
    return extra


# --------------------------------------------------------------------------- #
# Query parameters the list and search routes share (one wording each)
# --------------------------------------------------------------------------- #
def limit_query(cap: int, default: int, what: str = "items") -> Any:
    """``limit``: the operation clamps it (``mcp.common.clamp``) as on MCP —
    above ``cap`` reads as ``cap``, 0 or less as ``default`` — so it is
    documented, not refused."""
    return Query(
        description=f"At most this many {what}, 1-{cap} (default {default}). A larger value is read as {cap}, "
        f"0 or less as {default}.",
    )


def connection_query() -> Any:
    return Query(
        max_length=36,
        description="The account: a `connection_id` from `GET /accounts`. Omitted: the default account, else the "
        "only one (2+ accounts and no default: `409 account_choice_required`).",
    )


def cursor_query(max_length: int) -> Any:
    return Query(
        max_length=max_length,
        description="`next_cursor` from the previous page, while `has_more`; keep the other parameters unchanged.",
    )


def days_query() -> Any:
    return Query(
        description="Today and the `days`-1 days before it, from midnight in the user's timezone "
        "(1-365250). Give `days` or `since`, not both.",
    )


def since_query(note: str = "") -> Any:
    return Query(
        max_length=40,
        description="From this time (inclusive): ISO 8601 date or date-time, UTC when it has no offset." + note,
    )


def until_query(note: str = "") -> Any:
    return Query(
        max_length=40,
        description="Up to this time: ISO 8601 date or date-time, UTC when it has no offset." + note,
    )


def refresh_query() -> Any:
    return Query(
        description=f"Default `true`: data over an hour old is refreshed from the network first"
        f"{sold(', stated in `freshness`')}. `false` reads only what Postory already holds.",
    )


def replies_refresh_query() -> Any:
    """A read of the user's own replies: a refresh does not fetch them."""
    return Query(
        deprecated=True,
        description="Accepted and ignored: a refresh does not fetch the user's own replies, so this read never "
        "starts one and is free. Replies written outside Postory may be missing: `freshness.newest_saved_reply_at` dates "
        "the newest saved one (`null`: none).",
    )
