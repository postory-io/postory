"""``POST /api/v1/posts`` — make a post in one call, and ``POST /api/v1/replies``
answer received replies (decisions 1-2).

``/posts`` runs the operations an agent would call in turn, each through its
own guard pass (its own scope, bucket and audit row, so the activity log shows
every step):

* ``mode: draft`` — ``create_draft``;
* ``mode: schedule`` — ``create_draft`` then ``schedule_draft`` at
  ``scheduled_at`` (every account of the draft, one delivery each). ``status``
  is ``scheduled`` only when every account was; ``partially_scheduled`` when
  some were refused; none is a refusal with the ``post_id``;
* ``mode: queue`` — ``create_draft`` then ``schedule_draft`` with
  ``scheduled_at: "next_slot"``: each account's next free posting slot, found
  by the operation itself (``services/publish/queue``), named in the answer's
  ``schedule``;
* ``mode: now`` — ``create_draft`` then ``preflight_publish``, whose token is
  spent in the same request (``publish_draft`` per account). ``"confirm": false``
  stops at the preview, price and token with ``needs_confirmation`` (publish with
  ``POST /drafts/{post_id}/publish``); that was the default until 2026-12-24, so a
  script that asked for ``now`` published nothing. No approval step: the key's publish
  permission is the consent. A thread with
  part delays answers once part 1 is live, with the remaining parts and their
  times (decision 2, the publish answer's own ``waiting`` shape). With several
  accounts, one account's refusal is its own ``deliveries`` line and the others
  go on; all of them refused is the refusal.

A step that refuses after the draft was saved answers its problem with the
``post_id``, so the client continues on ``/drafts/{post_id}`` instead of
creating a second draft. ``Idempotency-Key`` replays the first answer for 24
hours without running anything again; a retry after an unstored failure (429,
5xx) resumes on the draft the first attempt saved (``IdempotencyProgress``).
Without a key, a call that leaves its draft unfinished (a refused step, the
``now`` preview) is remembered for 24 hours by its
content: the same post sent again reuses that draft while it is untouched
(still a draft, nothing scheduled or delivered, not edited since), so a retry
or the publishing call after a preview saves no second draft (live QA
11-16: every refused or preview call had left its own draft).

``/replies`` is the MCP ``answer_replies``: the first call (no token) checks,
prices and previews, the second spends the ``confirmation_token``. A reply
made with a key is ``created_via`` ``api`` and goes through the reply
gate's lane like an AI app's (``services.posts.provenance``).
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

import anyio.to_thread
from fastapi import HTTPException, Request, Response
from pydantic import Field, model_validator

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.routes.v1.drafts_write import DraftFields, _Body, draft_id, with_preview
from app.api.v1_invoke import (
    IdempotencyProgress,
    ProblemResponse,
    idempotent,
    invoke,
    json_answer,
    problem_response,
    run_operation,
)
from app.edition_text import sold
from app.mcp import drafts_ops, networks, set_ops
from app.mcp.auth import McpCaller
from app.mcp.common import parse_datetime
from app.mcp.errors import McpFailure, error_body
from app.mcp.reply_publish_ops import MAX_ITEMS as MAX_REPLIES
from app.mcp.registry import SCOPE_PUBLISH, ToolClass, require_scope
from app.mcp.registry import _check_kill_switch as check_kill_switch
from app.mcp.user_time import zone_for
from app.services.publish.schedule import mcp_time
from app.services.publish.queue import NEXT_SLOT
from app.mcp.tools_reply import ReplyItem

router = public_router("Posts")
logger = logging.getLogger(__name__)

#: `/posts` also answers 202: a publish still in flight (poll `GET /deliveries/{task_id}`).
_ACCEPTED = {"202": {
    "description": "Accepted: a publish still in flight",
    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/PostAnswer"}}},
}}

#: One account of a several-account ``now`` whose call ended without an answer.
_UNKNOWN = "unknown"
#: Publish answers that are not yet an outcome: the client polls
#: ``GET /deliveries/{task_id}`` (``unknown``: reads the draft, :data:`_UNKNOWN_NOTE`).
_IN_FLIGHT = {"pending", "publishing", "queued", "waiting", _UNKNOWN}
_REFUSED_NOTE = (
    "This call did not publish to this account: see `error`. The other accounts are not affected. To publish it, "
    "POST /api/v1/drafts/{post_id}/preflight with this connection_id for a fresh confirmation_token, then "
    "POST /api/v1/drafts/{post_id}/publish with both."
)
_UNKNOWN_NOTE = (
    "Postory does not know yet whether the post went out on this account: it may be live or still on its way. "
    "Read `delivered_to` in GET /api/v1/drafts/{post_id} first; publish it again only once it is certain "
    "it did not go out there."
)


class PostBody(DraftFields):
    """A draft's fields plus what to do with it (`mode`)."""

    mode: Literal["draft", "schedule", "queue", "now"] = Field(
        "draft",
        description="`draft` (default) saves it; `schedule` also queues it for `scheduled_at` on every account; "
        "`queue` queues it in each account's next free posting slot (`409 slots_off` when an account's posting "
        "slots are off: use `schedule`); `now` publishes it in this call (`confirm: false`: only the preview).",
    )
    scheduled_at: Annotated[Optional[str], Field(max_length=40)] = Field(
        None,
        description="`mode: schedule` only, and required there: ISO 8601 (in your Postory time zone when it has no offset), 2 minutes "
        "to 30 days from now; a time up to 2 hours past goes out in 2 minutes.",
    )
    confirm: bool = Field(
        True,
        description="`mode: now`: `true` (default) publishes in this call. `false` publishes nothing and answers "
        f"the preview{sold(', the price')} and a `confirmation_token` (`needs_confirmation: true`).",
    )

    @model_validator(mode="after")
    def _text_or_set(self):
        if self.parts is None and self.set is None and not self.media_urls and not self.asset_ids:
            raise ValueError("parts is required unless set or media is sent")
        return self


class PostAnswer(Answer):
    mode: str
    status: str
    post_id: Optional[str] = None
    web_url: Optional[str] = None
    preview_url: Optional[str] = None
    draft: Optional[dict[str, Any]] = None
    schedule: Optional[dict[str, Any]] = None
    preflight: Optional[dict[str, Any]] = None
    publish: Optional[dict[str, Any]] = None
    deliveries: Optional[list[dict[str, Any]]] = Field(
        None,
        description="`mode: now` with several accounts: one line per account. A refused one is `ok: false`, `status: "
        "failed` with its `error`, and the others still go out (`status` is then `mixed`); `status: unknown` may be "
        "live. `note` says how to publish the rest: sending the whole request again would post twice where it went out.",
    )
    needs_confirmation: Optional[bool] = None
    connection_ids: Optional[list[str]] = None
    dropped_accounts: Optional[list[dict[str, Any]]] = None
    skipped: Optional[list[str]] = None


class RepliesBody(_Body):
    items: Annotated[Optional[list[ReplyItem]], Field(default=None, min_length=1, max_length=MAX_REPLIES)] = Field(
        None,
        description=f"The answers, 1 to {MAX_REPLIES}, each `{{reply_to, text}}`. Required on the first call; "
        "ignored with `confirmation_token` (the approved batch is sent).",
    )
    connection_id: Annotated[Optional[str], Field(default=None, max_length=36)] = Field(
        None,
        description="The account the replies were received on (a `connection_id`). Omitted: the one all the "
        "replies were received on; with several, the default account.",
    )
    confirmation_token: Annotated[Optional[str], Field(default=None, max_length=128)] = Field(
        None,
        description=f"Omitted: the batch is checked{sold(', priced', '')} and previewed, nothing is sent. Then the token that "
        "answer gave (single-use, 10 minutes): the batch is sent.",
    )
    idempotency_key: Annotated[Optional[str], Field(default=None, max_length=128)] = Field(
        None,
        description="A UUID or any text you choose, up to 128 characters: a retry of the sending call with the same key answers its first result "
        "instead of sending again.",
    )


class RepliesAnswer(Answer):
    items: Optional[list[dict[str, Any]]] = None
    confirmation_token: Optional[str] = None


def _problem(exc: BaseException, caller: McpCaller, **extra: Any) -> Response:
    """``exc`` as problem+json, with ``extra`` (the saved ``post_id``) added."""
    response = problem_response(exc, caller)
    if not extra:
        return response
    content = {**json.loads(bytes(response.body)), **extra}
    headers = {k: v for k, v in response.headers.items() if k.lower() == "retry-after"}
    return ProblemResponse(content, status_code=response.status_code, headers=headers or None)


def _refuse_before_draft(caller: McpCaller, body: PostBody, zone=None) -> Optional[Exception]:
    """A refusal the later step would give for sure, found before ``create_draft``
    so a knowable failure leaves no orphan draft: the publish scope (and the
    publishing kill switch) for every mode but ``draft``, and ``scheduled_at``'s
    format and window (``mcp_time``) for ``schedule``. The step still
    runs its own checks; this only moves the certain refusals first."""
    if body.mode == "draft":
        return None
    try:
        require_scope(caller, SCOPE_PUBLISH)
        check_kill_switch(ToolClass.PUBLISH)
        if body.mode == "schedule":
            when = parse_datetime(body.scheduled_at, "scheduled_at", zone)
            try:
                mcp_time(when)
            except ValueError as exc:
                raise McpFailure(
                    str(exc), code="invalid_argument",
                    issues=[{"field": "scheduled_at", "message": str(exc)}],
                ) from exc
    except McpFailure as exc:
        return exc
    return None


#: A ``/posts`` call that left its draft unfinished, by the user and the
#: draft's fields: ``{post_id, updated_at}`` for 24 hours (module docstring).
_UNFINISHED_PREFIX = "api:v1:posts:unfinished:"
_UNFINISHED_TTL_S = 24 * 3600
#: Answers that leave the draft waiting on the caller's next call.
_WAITING = {"needs_confirmation"}


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _unfinished_slot(caller: McpCaller, fields: dict) -> str:
    digest = hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()
    return f"{_UNFINISHED_PREFIX}{caller.user_id}:{digest}"


def _accounts(draft: dict) -> list[str]:
    """The ids of the accounts the draft is for, primary first."""
    ids = [draft.get("connection_id"), *(a.get("connection_id") for a in draft.get("accounts") or [])]
    return list(dict.fromkeys(str(one) for one in ids if one))


def _state(draft: dict) -> dict:
    """What says the draft was not edited since: its stamp, its text and its
    accounts (a disconnect leaves the stamp; a draft whose account is gone is
    never continued: it would go out on the default one)."""
    texts = json.dumps([part.get("text") for part in draft.get("parts") or []])
    return {"updated_at": draft.get("updated_at"), "text": hashlib.sha256(texts.encode()).hexdigest(),
            "accounts": _accounts(draft)}


def _untouched(draft: dict, record: dict) -> bool:
    return (
        draft.get("status") == "draft" and not draft.get("schedules")
        and not draft.get("delivered_to") and _state(draft) == record.get("state")
    )


def _account_gone(post_id: str) -> McpFailure:
    return McpFailure(
        "The account this draft was for is no longer connected. Nothing was sent.",
        code="account_gone", post_id=post_id,
    )


async def _unfinished_draft(caller: McpCaller, slot: str, *, confirming: bool = False) -> Optional[dict]:
    """The draft an earlier call with the same fields left unfinished, read
    fresh, while it is untouched; else ``None`` (a new draft is made).
    ``confirming`` a preview whose account is gone since is refused
    (``account_gone``): a new draft would go out, unseen, on another account."""

    def _read() -> Optional[dict]:
        raw = _redis().get(slot)
        if not raw:
            return None
        record = json.loads(raw)
        try:
            read = drafts_ops.get_one(caller, UUID(record["post_id"]))
        except Exception:  # noqa: BLE001 — deleted, archived or gone since
            return None
        draft = read.get("draft") or {}
        if confirming and (record.get("state") or {}).get("accounts") and not _accounts(draft):
            raise _account_gone(record["post_id"])
        return read if _untouched(draft, record) else None

    try:
        return await anyio.to_thread.run_sync(_read)
    except McpFailure:
        raise
    except Exception:  # noqa: BLE001 — no reuse; the call makes its own draft
        logger.warning("v1 posts unfinished-draft read failed", exc_info=True)
        return None


async def _note_unfinished(caller: McpCaller, slot: str, post_id: Optional[str], unfinished: bool) -> None:
    """Remember the draft a call left unfinished (as it is now, after the
    step), or forget the slot once a call finished its draft."""

    def _write() -> None:
        if not unfinished or not post_id:
            _redis().delete(slot)
            return
        read = drafts_ops.get_one(caller, UUID(post_id))
        record = {"post_id": post_id, "state": _state(read.get("draft") or {})}
        _redis().set(slot, json.dumps(record), ex=_UNFINISHED_TTL_S)

    try:
        await anyio.to_thread.run_sync(_write)
    except Exception:  # noqa: BLE001 — the answer stands; only the reuse is lost
        logger.warning("v1 posts unfinished-draft write failed", exc_info=True)


def _answer_status(response: Response) -> Optional[str]:
    try:
        return json.loads(bytes(response.body)).get("status")
    except (ValueError, AttributeError):
        return None


async def _fresh(caller: McpCaller, answer: dict) -> dict:
    """``answer`` with ``draft`` re-read after the mode's step (B5b qa: the
    ``create_draft`` snapshot said ``status: draft`` after a schedule). A read
    that fails drops the stale snapshot rather than the step's answer."""
    try:
        read = await anyio.to_thread.run_sync(drafts_ops.get_one, caller, UUID(answer["post_id"]))
    except Exception:  # noqa: BLE001 — the step already happened; GET /drafts/{post_id} reads it
        return {key: value for key, value in answer.items() if key != "draft"}
    return {**answer, "draft": read.get("draft")}


def _schedule_status(scheduled: Any) -> str:
    """``scheduled``, or ``partially_scheduled`` when some of a several-account
    draft's deliveries were refused (each line says why). None queued never gets
    here: ``schedule_draft`` refuses it (:func:`_saved_not_scheduled`)."""
    lines = scheduled.get("deliveries") if isinstance(scheduled, dict) else None
    if not isinstance(lines, list) or not lines:
        return "scheduled"
    queued = sum(1 for line in lines if line.get("ok"))
    if queued == len(lines):
        return "scheduled"
    return "partially_scheduled"


def _saved_not_scheduled(exc: McpFailure) -> McpFailure:
    """``schedule_draft``'s refusal of every account, as ``POST /posts`` tells
    it: the post is saved, and ``schedule`` holds each account's reason."""
    if "deliveries" not in exc.fields:
        return exc
    return McpFailure(
        "The post was saved as a draft but no account was scheduled: see `schedule`.",
        code=exc.code, schedule=exc.fields,
    )


def _own_account(created: dict) -> Optional[str]:
    """A one-account draft's account id (none for 2+: every account of the draft is its own)."""
    draft = created.get("draft") or {}
    return None if draft.get("accounts") else draft.get("connection_id")


def _publish_status(results: list[dict]) -> str:
    statuses = {str(r.get("status") or "") for r in results}
    return statuses.pop() if len(statuses) == 1 else "mixed"


async def _publish_each(caller: McpCaller, post_id: str, entries: list[dict]) -> list[dict]:
    """Publish to every account of a several-account draft, one line each: a
    refusal (or a lost answer) on one never hides those already live nor strands
    the rest. Every account refused raises the first refusal."""
    from app.services.plan_limits import LimitExceeded

    results: list[dict] = []
    refusals: list[Exception] = []
    for entry in entries:
        line = {"connection_id": entry.get("connection_id"), "label": entry.get("label"), "ok": False}
        try:
            results.append(await run_operation(
                "publish_draft", caller, post_id=post_id, connection_id=entry.get("connection_id"),
                confirmation_token=entry["confirmation_token"],
            ))
        except (McpFailure, HTTPException, LimitExceeded) as exc:
            refusals.append(exc)
            results.append({
                **line, "status": "failed", "error": error_body(exc),
                "note": _REFUSED_NOTE.format(post_id=post_id),
            })
        except Exception:  # noqa: BLE001 — a timeout or a crash, maybe after the dispatch; the guard logged it
            results.append({**line, "status": _UNKNOWN, "note": _UNKNOWN_NOTE.format(post_id=post_id)})
    if len(refusals) == len(entries):
        raise refusals[0]
    return results


async def _now(caller: McpCaller, body: PostBody, base: dict, account: Optional[str] = None) -> Response:
    """``account``: a Set's one account, named so that a disconnected one is refused."""
    post_id = base["post_id"]
    own = {"connection_id": account} if account else {}
    preflight = await run_operation("preflight_publish", caller, post_id=post_id, **own)
    deliveries = preflight.get("deliveries")
    ok = preflight.get("all_ok") if deliveries is not None else preflight.get("ok")
    if not ok:
        raise McpFailure(
            "The post was saved as a draft but cannot be published as it is: see `preflight`.",
            code="preflight_failed", preflight=preflight,
        )
    if not body.confirm:
        return json_answer({
            **base, "status": "needs_confirmation", "needs_confirmation": True,
            "preflight": preflight,
        }, 201)
    if deliveries is None:
        results = [await run_operation(
            "publish_draft", caller, post_id=post_id, connection_id=account,
            confirmation_token=preflight["confirmation_token"],
        )]
    else:
        results = await _publish_each(caller, post_id, deliveries)
    status = _publish_status(results)
    answer = {**base, "status": status}
    if deliveries is None:
        answer["publish"] = results[0]
    else:
        answer["deliveries"] = results
    in_flight = any(str(r.get("status")) in _IN_FLIGHT for r in results)
    return json_answer(await _fresh(caller, answer), 202 if in_flight else 201)


@router.post("/posts", status_code=201, response_model=PostAnswer, openapi_extra=op(
    "create_draft", errors=(400, 402, 404, 409, 422), idempotent=True, responses=_ACCEPTED,
))
@networks.doc
async def post_post(request: Request, caller: ApiCaller, body: PostBody) -> Response:
    """Create a post and, by `mode`, keep it as a draft, schedule it
    (`scheduled_at`), queue it in each account's next free posting slot
    (`queue`) or publish it now (`now`; `confirm: false`
    answers the preview and token instead). `now` with several accounts:
    one refused account does not stop the others (`status: mixed`, a line per
    account in `deliveries`). `Idempotency-Key` replays the
    first answer for 24 hours. A call that leaves its draft unfinished (a
    refused step, the preview) is remembered: the same post sent again
    within 24 hours continues on that draft (the same `post_id`) while it is
    untouched, instead of saving a second one."""

    async def answer(progress: IdempotencyProgress) -> Response:
        if body.mode == "schedule" and not body.scheduled_at:
            return _problem(McpFailure(
                "mode schedule needs scheduled_at (ISO 8601).", code="validation_failed",
                issues=[{"field": "scheduled_at", "message": "required for mode schedule"}],
            ), caller)
        if body.mode == "queue" and body.scheduled_at:
            return _problem(McpFailure(
                "mode queue takes the next free slot: leave scheduled_at out, or use mode schedule.",
                code="validation_failed",
                issues=[{"field": "scheduled_at", "message": "not allowed with mode queue"}],
            ), caller)
        refusal = _refuse_before_draft(caller, body, await zone_for(caller, body.scheduled_at))
        if refusal is not None:
            return _problem(refusal, caller)
        fields = body.model_dump(exclude_none=True, exclude={"mode", "scheduled_at", "confirm"})
        try:
            # A Set changed since the earlier call makes a new draft (its revision keys the reuse).
            revision = await anyio.to_thread.run_sync(set_ops.revision, caller, body.set) if body.set else None
        except Exception as exc:  # noqa: BLE001 — an unknown set: the guard's refusal
            return _problem(exc, caller)
        # The key's own: another key's draft may hold an Auto-plug this one could not set.
        from_set = {"set_revision": revision, "grant": caller.grant_id} if revision else {}
        slot = _unfinished_slot(caller, {**fields, **from_set})
        try:
            if progress.values.get("post_id"):
                # A retry of this Idempotency-Key whose first attempt saved the
                # draft and then failed unstored (429, 5xx): resume on that draft.
                created = await anyio.to_thread.run_sync(
                    drafts_ops.get_one, caller, UUID(progress.values["post_id"]),
                )
                if not _state(created["draft"])["accounts"]:
                    # Its account was disconnected since: never on to the default one.
                    raise _account_gone(draft_id(created))
            else:
                created = await _unfinished_draft(
                    caller, slot, confirming=body.mode == "now" and bool(body.confirm),
                )
                if created is None:
                    created = await run_operation("create_draft", caller, **fields)
        except Exception as exc:  # noqa: BLE001 — the guard audited it
            return _problem(exc, caller)
        post_id = draft_id(created)
        if body.mode != "draft":
            await progress.save(post_id=post_id)
        base = {
            "mode": body.mode, "status": "draft", "post_id": post_id,
            "connection_ids": _accounts(created.get("draft") or {}),
            "web_url": (created.get("draft") or {}).get("url"),
            **with_preview(created),
        }
        set_ops.carry(created, base)
        # A Set's one-account draft is scheduled on that account by name: an account
        # disconnected meanwhile is refused, never the default account.
        account = _own_account(created) if body.set else None
        unfinished = False
        try:
            if body.mode in ("schedule", "queue"):
                scheduled = await run_operation(
                    "schedule_draft", caller, post_id=post_id,
                    scheduled_at=body.scheduled_at if body.mode == "schedule" else NEXT_SLOT,
                    **({"connection_id": account} if account else {}),
                )
                status = _schedule_status(scheduled)
                response = json_answer(await _fresh(caller, {**base, "status": status, "schedule": scheduled}), 201)
            elif body.mode == "now":
                response = await _now(caller, body, base, account)
                unfinished = _answer_status(response) in _WAITING
            else:
                response = json_answer(base, 201)
        except Exception as exc:  # noqa: BLE001 — the guard audited it
            if isinstance(exc, McpFailure):
                exc = _saved_not_scheduled(exc)
            response = _problem(exc, caller, post_id=post_id)
            unfinished = True
        await _note_unfinished(caller, slot, post_id, unfinished)
        return response

    return await idempotent(request, caller, answer, resumable=True)


@router.post(
    "/replies", response_model=RepliesAnswer,
    openapi_extra=op("answer_replies", errors=(402, 404, 409), idempotent=True),
)
async def post_replies(request: Request, caller: ApiCaller, body: RepliesBody) -> Response:
    """Answer up to 10 received replies: first without `confirmation_token`
    (checked, [$priced, $]previewed; nothing sent), then with it to send."""

    async def answer() -> Response:
        return await invoke("answer_replies", caller, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)
