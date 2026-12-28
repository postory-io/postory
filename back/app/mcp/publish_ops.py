"""What the publish tools actually DO — the DB half of ``mcp/tools_publish.py``.

Same split as ``tools_drafts.py`` / ``drafts_ops.py``, and for the same two
reasons: the surface (schema, docstrings, parsing) is what an agent sees and has
to be readable on its own, and everything here runs on a worker thread against
its own ``SessionLocal``.

The block the user is SHOWN (``_preview`` and friends) is ``publish_preview.py``,
imported back under the same names; a draft with several accounts is
``multi_publish.py``. Both split off at the 500-line cap.

Preflight and publish-now live here. The user's ask to publish, a scheduled
task's too, is the yes; a click in Postory is waited for
only where the user turned that setting on. Queueing one for later is
``schedule_ops.py``: it imports ``post_and_target`` from here and runs the same
preflight engine, with no token. What ``publish_draft`` answers after the
dispatch — the wait for the delivery's real outcome — is ``publish_outcome.py``.

The rules that are easy to get wrong:

* **a status check and an in-flight check are not substitutes.** A direct
  publish that is only ``pending`` leaves the post a ``draft``; a post that has
  been delivered has no active row at all. Both are PER ACCOUNT and live in
  ``publish_guards``: checked before a token is minted and again before it is
  consumed, then the in-flight and delivered-to ones once more under the same
  advisory lock the dispatch takes, so the answer cannot go stale between the
  check and the write;
* **the token binds what was checked, so it is verified in full.** Owner, grant,
  post, account and kind all have to match the payload, and then the preflight is re-run and the fingerprints compared —
  ``draft_changed`` if the copy moved, ``preflight_failed`` if a gate that
  passed at preview time now refuses;
* **the PUBLISH bucket is charged here, at dispatch** — separately from the registry
  wrapper's WRITE attempt bucket — so a full
  approved delivery costs one of the user's daily AI-app publishes, and a
  refused publish costs none;
* **the per-account pace is checked three times** (``pace_ops``): before a
  token is minted, before it is consumed, and decisively under
  ``account_pace_lock`` — always taken before the post's row lock and
  ``delivery_lock``. A Studio
  caller (``in_app``) is warned, never refused (``pace_ops.pace_for``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from app.mcp import confirm_store, draft_accounts, multi_publish, pace_ops, plan_end, publish_guards
# The "not approved yet" refusal is the token's state, so it lives with the
# store (moved at the 500-line cap); still spelled `publish_ops.<name>`.
from app.mcp.confirm_store import (  # noqa: F401  (re-exported)
    APPROVAL_PENDING_CODE,
    APPROVAL_PENDING_MESSAGE,
)
from app.mcp.common import publish_platforms, require_post_in_scope
from app.mcp.errors import McpFailure, public_issues, remedy_for_codes
from app.mcp.gates import require_publisher
from app.mcp.ratelimit import RateClass, take
# Re-exported under their own names: `reply_plan_ops` and anything reaching
# through this namespace resolve them here.
# `publish_preview` must never import this module back.
from app.mcp.publish_preview import (  # noqa: F401  (re-exported)
    _KEY_APPROVAL_NOTE,
    _PAGE_APPROVAL_NOTE,
    _RECORD_ONLY_COST,
    _credits,
    _display_cost,
    _preview,
    chat_approval_text,
    public_cost,
)
from app.mcp.reconnect import reconnect_for_codes
from app.services.publish.preflight import preflight
from app.services.publish import (
    KIND_PUBLISH,
    AlreadyPublishing,
    account_pace_lock,
    active_task_for,
    take_delivery_lock,
    dispatch_direct_publish,
    task_for_idempotency_key,
)

#: Which post statuses may be published, and per which account, is
#: ``publish_guards`` (``PUBLISHABLE_STATUSES`` lives there).
HIDDEN_STATUS = "session_shadow"

#: ``list_scheduled`` paging. Read by ``tools_publish`` (the surface clamps the
#: argument) and by ``delivery_ops`` (which does the paging).
LIST_CAP = 100
LIST_DEFAULT = 20

def _session():
    from app.database import SessionLocal

    return SessionLocal()


def post_and_target(db, caller, user, post_id: UUID, connection_id: Optional[UUID]):
    """The post (the caller's) and the ONE account (X, Threads, Bluesky or LinkedIn) this
    call targets."""
    from app.services import posts as posts_service

    post, _connection = posts_service.get_post(db, user, post_id)
    require_post_in_scope(post, write=True)
    if post.status == HIDDEN_STATUS:
        raise McpFailure("Draft not found.", code="not_found")
    return post, draft_accounts.send_target(db, caller, post, connection_id)


def run_preflight(caller, params: dict) -> dict:
    db = _session()
    try:
        user = require_publisher(db, caller)
        post, target = post_and_target(
            db, caller, user, params["post_id"], params["connection_id"]
        )
        if params["connection_id"] is None and draft_accounts.is_multi(post):
            # One answer per account of the draft (`multi_publish`).
            body = multi_publish.preflight_all(db, caller, user, post)
            if body is not None:
                return body
        return preflight_body(db, caller, user, post, target)
    finally:
        db.close()


def preflight_body(db, caller, user, post, target) -> dict:
    """One account's publish-now preflight answer — the whole body a
    one-account draft gets — minting its token when it is ok. Raises a
    per-account refusal."""
    # The per-account refusals BEFORE anything is priced or minted: a token
    # for a delivery `publish_draft` can only refuse sends the user to
    # approve nothing.
    guard_warnings = publish_guards.preflight_publish_warnings(db, post, target)
    pf = preflight(
        db, user, post, target, scheduled_at=None, allowed_platforms=publish_platforms(),
    )
    # The account's pace, before anything is minted: a post X could punish
    # the account for is refused here, with the next free slot — for an AI
    # app; the user's own Studio click is warned instead (`pace_ops.pace_for`).
    try:
        verdict, pace_warning = pace_ops.pace_for(
            caller, db, target, datetime.now(timezone.utc),
            post=post, texts=pace_ops.pf_texts(pf), exclude_post_id=post.id,
        )
    except McpFailure as exc:
        # The pace refusal wins; the copy issues ride on it, or the caller moves
        # the time and meets text_too_long on its next call (a key user).
        if pf.issues and "issues" not in exc.fields:
            exc.fields["issues"] = public_issues(pf.issues)
        raise
    cost = {**_display_cost(pf.cost), **pace_ops.cost_fields(verdict)}
    body = {
        "ok": pf.ok,
        "issues": public_issues(pf.issues),
        "warnings": [*pf.warnings, *guard_warnings],
        "preview": _preview(db, post, target, pf),
        # A pace refusal never reaches this body (`require_pace_for` raises
        # it, carrying its own next_allowed_at), so the slot here always
        # belongs to a FURTHER post after this one — ok or not. Shown beside
        # an ok draft it made Claude say this publish must wait;
        # beside a content issue (link_in_first_part) ChatGPT read it the
        # same way. Never shown here.
        "cost": {
            key: value for key, value in public_cost(cost).items()
            if key != "next_allowed_at"
        },
    }
    # Every refusal here is an ISSUE rather than a raised exception, so the
    # remedy `errors.remedy_for` puts on the exception — the buy link
    # out of credits, the Accounts link and words for a suspended account —
    # has to be merged onto the body instead. Reconnect goes LAST: a dead X
    # token has its own `hint`, and it is the one that wins when a body
    # somehow carries both refusals.
    if pace_warning:
        body["pace_warning"] = pace_warning
    issue_codes = [issue.code for issue in pf.issues]
    body.update(remedy_for_codes(issue_codes))
    body.update(reconnect_for_codes(issue_codes))
    if pf.ok:
        record = {
            "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "post_id": str(post.id),
            "connection_id": str(target.id),
            "kind": KIND_PUBLISH,
            "fingerprint": pf.fingerprint,
            "grant_token_version": user.token_version or 0,
            "preview": body["preview"],
            # The FULL cost, credits included — `reconfirm`,
            # `approved_credits` and the approval page all read it here.
            "cost": cost,
        }
        in_app = bool(getattr(caller, "in_app", False))
        if in_app:
            # The user in Postory itself (a Studio chat): their click on its own
            # confirmation card is the approval, so no approval page is minted and
            # only an in-app caller may spend it (`verify_token`).
            record["in_app"] = True
        if confirm_store.by_api_key(caller):
            # The key's publish permission is the consent: no page, no yes to wait for.
            body["confirmation_token"] = confirm_store.mint_chat_approved(
                record, via=confirm_store.APPROVED_VIA_API_KEY)
            body["approval_required"] = False
            body["approval_status"] = confirm_store.NOT_REQUIRED
            body["note"] = _KEY_APPROVAL_NOTE
            body["hint_id"] = "publish_api_key"
        elif user.mcp_require_browser_approval and not in_app:
            token, proposal_id = confirm_store.mint_proposal(record)
            from app.config import settings
            from app.services.publish.approval_notify import notify_approval_pending
            # The bell and Telegram say something is waiting — the agent's
            # link is not the only way the user can find out. Never raises.
            notify_approval_pending(db, proposal_id=proposal_id, record=record)
            body["confirmation_token"] = token
            body["approval_required"] = True
            body["approval_url"] = f"{settings.frontend_url.rstrip('/')}/ai-apps/approve?proposal={proposal_id}"
            body["approval_status"] = "pending"
            body["note"] = _PAGE_APPROVAL_NOTE
        else:
            # No approval page: the user's ask to publish is the approval;
            # the note says when to show it first.
            body["confirmation_token"] = confirm_store.mint_chat_approved(record)
            body["approval_required"] = False
            body["approval_status"] = confirm_store.NOT_REQUIRED
            body["note"] = chat_approval_text(cost)
            body["hint_id"] = "publish_chat_approval"
        body["expires_in"] = confirm_store.CONFIRM_TTL_SECONDS
    return body


def _binding(caller, user, post, target, kind: str) -> dict:
    """What a confirmation of ``post`` to ``target`` by this caller holds."""
    return {
        "user_id": str(user.id),
        "grant_id": str(caller.grant_id) if caller.grant_id else None,
        "post_id": str(post.id),
        "connection_id": str(target.id),
        "kind": kind,
        "grant_token_version": user.token_version or 0,
    }


def _refuse_if_pending(db, caller, user, post, target, *, token: str, kind: str) -> None:
    """Refuse a token still waiting on the browser; a decided one passes.

    ``approval_pending``: the user can still approve what they were shown. When
    the draft moved since, they cannot (the approval page offers no Allow for
    it), so the answer is ``reconfirm``'s, a fresh preview, and the token stays
    unspent. Read-only; a record bound to anything but this very delivery says
    ``approval_pending`` alone.
    """
    record = confirm_store.peek(token)
    if record is None or record.get("state") != "pending":
        return
    expected = _binding(caller, user, post, target, kind)
    if all(record.get(key) == value for key, value in expected.items()):
        reconfirm(db, user, post, target, record)
    raise McpFailure(APPROVAL_PENDING_MESSAGE, code=APPROVAL_PENDING_CODE)


def verify_token(caller, user, post, target, *, token: str, kind: str) -> dict:
    """Burn the token and check it is the one for THIS delivery.

    Every mismatch is one code (``confirmation_mismatch``): the agent's fix is
    the same in each case — call ``preflight_publish`` for the thing it actually
    wants — and a code per field would only tell an attacker which part of a
    guessed payload was right.
    """
    # A token of another kind (import, reply, a paid check) is refused
    # WITHOUT being spent: it is the user's approval for a
    # different tool and is still good there. Only a match is consumed.
    peeked = confirm_store.peek(token)
    if peeked is not None and peeked.get("kind") != kind:
        raise McpFailure(
            "That confirmation was issued for a different publish. Call "
            "preflight_publish for this one.",
            code="confirmation_mismatch", message_id="publish_token_mismatch",
        )
    payload = confirm_store.consume(token)
    if payload is None:
        raise McpFailure(
            "This confirmation is expired, already used, or not approved yet. "
            "If preflight_publish returned an approval_url, the user must "
            "approve there first; otherwise call preflight_publish again.",
            code="confirmation_expired", message_id="publish_token_expired",
        )
    # Fail closed on a mode switch: a token approved in chat was minted while
    # browser approval was off. If the user has since turned it on, that chat
    # yes is not the approval they now require. The token is already burnt,
    # which is right — the only way forward is a fresh, browser-approved one.
    in_app = bool(getattr(caller, "in_app", False))
    if bool(payload.get("in_app")) != in_app:
        # A Studio confirmation is spent only by the Studio click, an AI app's only by it.
        raise McpFailure(
            "That confirmation was issued for a different publish. Call "
            "preflight_publish for this one.",
            code="confirmation_mismatch", message_id="publish_token_mismatch",
        )
    if (payload.get("approved_via") == confirm_store.APPROVED_VIA_CHAT
            and user.mcp_require_browser_approval and not in_app):
        raise McpFailure(
            "This account now requires approval in Postory for every publish, "
            "so a chat confirmation no longer counts. Call "
            "preflight_publish again and give the user its approval_url.",
            code="browser_approval_required", message_id="publish_browser_required",
        )
    expected = _binding(caller, user, post, target, kind)
    if any(payload.get(key) != value for key, value in expected.items()):
        raise McpFailure(
            "That confirmation was issued for a different publish. Call "
            "preflight_publish for this one.",
            code="confirmation_mismatch", message_id="publish_token_mismatch",
        )
    return payload


def reconfirm(db, user, post, target, payload: dict):
    """Re-run the preflight and hold the confirmed content to account."""
    pf = preflight(
        db, user, post, target, scheduled_at=None, allowed_platforms=publish_platforms(),
    )
    if not pf.ok:
        issue_codes = [issue.code for issue in pf.issues]
        # Merged, not two splats: both halves can carry a `hint`, and a
        # duplicate keyword would be a TypeError instead of a refusal.
        remedy = {**remedy_for_codes(issue_codes), **reconnect_for_codes(issue_codes)}
        raise McpFailure(
            "This post can no longer be published as previewed.",
            code="preflight_failed",
            issues=public_issues(pf.issues),
            **remedy,
        )
    approved = payload.get("cost") or {}
    # The most they approved: a price that fell since is charged as it is now.
    most = _credits(approved.get("max_credits_per_delivery", approved.get("credits_per_delivery")))
    if (pf.fingerprint != payload.get("fingerprint") or most is None
            or (_credits(pf.cost.get("credits_per_delivery")) or 0) > most):
        raise McpFailure(
            "The draft changed after the preview, so it was not published. "
            "Call preflight_publish again and show the new preview.",
            code="draft_changed", message_id="publish_draft_changed",
        )
    if "max_credits_per_delivery" in pf.confirmed_settings:
        pf.confirmed_settings["max_credits_per_delivery"] = min(
            most, pf.confirmed_settings["max_credits_per_delivery"])
    return pf


def run_publish(caller, params: dict) -> dict:
    db = _session()
    try:
        user = require_publisher(db, caller)
        # No connection_id: the token's own account (`multi_publish`).
        post, target = post_and_target(db, caller, user, params["post_id"], multi_publish.token_account(
            db, user, params, replay=task_for_idempotency_key))
        dispatched = dispatch_confirmed(
            db, caller, user, post, target,
            token=params["confirmation_token"],
            idempotency_key=params["idempotency_key"],
            allow_republish=bool(params["allow_republish"]),
        )
        return plan_end.add(db, user, dispatched)
    finally:
        db.close()


def dispatch_confirmed(db, caller, user, post, target, *, token: str, idempotency_key,
                       allow_republish: bool = False) -> dict:
    """Spend the confirmation ``token`` and dispatch the publish of ``post`` to
    ``target`` — every check of the module docstring, in order. The caller has
    already passed its own gates (``require_publisher`` for an AI app; a Studio
    chat is the user in their own app, ``services/studio_publish``)."""
    # (2) A replayed idempotency key answers with the delivery it already
    # created, before the token is touched — a retry of a call whose
    # response was lost must not be told its confirmation is spent.
    replayed = task_for_idempotency_key(db, user.id, idempotency_key)
    if replayed is not None:
        if (replayed.post_id != post.id or replayed.social_connection_id != target.id
            or replayed.mcp_grant_id != caller.grant_id):
            raise McpFailure("That idempotency key belongs to another delivery.", code="conflict")
        return _dispatch_body(replayed, replayed_call=True)

    # (3) Every per-account refusal BEFORE the token is consumed: the token is the user's
    # approval, and burning it on a delivery that can only be refused sent
    # them back to approve the same post twice. Nothing about the checks
    # needs the token first — they read only what `get_draft` shows.
    publish_guards.require_publishable(
        db, post, target, allow_republish=allow_republish
    )
    pace_ops.pace_for(
        caller, db, target, datetime.now(timezone.utc), post=post,
        texts=pace_ops.draft_texts(post, target), exclude_post_id=post.id,
    )
    # Pending first, so "not approved YET" does not read as "dead" (the two had
    # opposite remedies behind one code).
    _refuse_if_pending(db, caller, user, post, target, token=token, kind=KIND_PUBLISH)
    payload = verify_token(
        caller,
        user,
        post,
        target,
        token=token,
        kind=KIND_PUBLISH,
    )
    pf = reconfirm(db, user, post, target, payload)

    # Account lock FIRST, then the post's row, then its delivery lock
    # (`locks.account_pace_lock`): a delete in another tab locks the same row,
    # so the draft is re-read under it — never a delivery for a post deleted
    # since the preview.
    from app.services.posts.locking import lock_post

    with account_pace_lock(db, user.id, target.id):
        if not lock_post(db, user.id, post.id):
            raise McpFailure("Draft not found.", code="not_found")
        take_delivery_lock(db, user.id, post.id, target.id)
        publish_guards.require_no_partial_delivery(db, post, target)
        pace_ops.pace_for(
            caller, db, target, datetime.now(timezone.utc),
            post=post, texts=pace_ops.pf_texts(pf), exclude_post_id=post.id,
        )
        # The decisive re-check, under the lock (see `publish_guards`).
        in_flight = active_task_for(db, post.id, target.id)
        if in_flight is not None:
            raise McpFailure(
                "A delivery of this post to that account is already in "
                "progress.",
                code="already_publishing",
                task_id=str(in_flight.id),
            )
        if not allow_republish:
            permalink = publish_guards.already_delivered_to(db, post, target)
            if permalink is not None:
                raise McpFailure(
                    "This post has already been published to that account.",
                    code="already_published",
                    permalink=permalink or None,
                    hint="Pass allow_republish=true to post it again.",
                )
        # Charge only when the insert wins, before its commit/dispatch.
        # A concurrent idempotency winner never spends another slot.
        try:
            row = dispatch_direct_publish(
                db,
                user,
                post,
                target,
                created_via=caller.created_via,
                mcp_grant_id=caller.grant_id,
                idempotency_key=idempotency_key,
                # The parts the fingerprint above was computed over, not a
                # fresh resolve: between that compare and this insert the
                # draft is still mutable, and the row must store exactly
                # what the user approved in the preview.
                resolved_parts=pf.resolved_parts,
                confirmed_settings=pf.confirmed_settings,
                mcp_grant_token_version=payload["grant_token_version"],
                on_created=lambda: take(user.id, RateClass.PUBLISH),
            )
        except AlreadyPublishing as exc:
            raise McpFailure(
                "A delivery of this post to that account is already in "
                "progress.",
                code="already_publishing",
                task_id=str(exc.task_id) if exc.task_id else None,
            ) from exc
    return _dispatch_body(
        row,
        approval_mode=confirm_store.approval_mode(payload),
        credits=approved_credits(payload),
    )


def approved_credits(payload: Optional[dict]) -> Optional[float]:
    """What this delivery was APPROVED to cost, or None when there is nothing
    to report.

    The number the user said yes to lives only in the consumed confirmation
    (``cost.credits_per_delivery``, minted by ``run_preflight``), and it is the
    price the settlement actually uses — ``publish_credits._delivery_cost``
    charges an MCP delivery its stored approved price, not the current plan's.
    Rounded through ``_credits``, so the audit row and the approval page the
    user said yes to cannot disagree on representation.

    None — so the key is left OUT — in the two cases where a number would be a
    claim: no price in the payload (a replay consumes no confirmation), and a
    zero, which is an account publishing does not cost credits on at all.
    ``schedule_ops`` passes its own preflight's cost as ``{"cost": pf.cost}``
    for the same reason; ``tools_publish``'s ``summarize_result`` reads the
    answer for the audit row.
    """
    cost = (payload or {}).get("cost") or {}
    value = _credits(cost.get("credits_per_delivery"))
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value or None


def _dispatch_body(
    row,
    *,
    replayed_call: bool = False,
    approval_mode: Optional[str] = None,
    credits: Optional[float] = None,
) -> dict:
    """The delivery as dispatched. Never the answer on its own: the tool body
    hands it to ``publish_outcome.await_outcome``, which waits for the row to
    land and writes ``status``, ``note`` and — on ``success`` only — keeps
    ``credits``."""
    body = {
        "task_id": str(row.id),
        "status": row.status,
        "post_id": str(row.post_id),
        "connection_id": (
            str(row.social_connection_id) if row.social_connection_id else None
        ),
    }
    if replayed_call:
        body["replayed"] = True
    if approval_mode:
        # How the spent confirmation was approved — the audit row records it.
        body["approval_mode"] = approval_mode
    if credits is not None:
        # What the user approved this delivery to cost. The audit row records
        # it too, so the activity panel can say what an action spent.
        body["credits"] = credits
    return body


__all__ = [
    "approved_credits",
    "dispatch_confirmed",
    "public_cost",
    "run_preflight",
    "run_publish",
]
