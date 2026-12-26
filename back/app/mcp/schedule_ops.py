"""Queueing a delivery for later — the DB half of ``schedule_draft``, and the
one place any MCP schedule is committed (``bulk_delivery_ops`` calls
:func:`schedule_one` per item).

**One call, no confirmation**: a schedule
queues inside Postory and the post leaves only at its time, by Postory's
worker; the user sees it on the calendar and a cancel returns it to a draft.
So the call validates and queues at once.

What still holds, in order:

* the **replay is resolved first — before the horizon is checked**, so a retry
  of a call whose response was lost is answered with the delivery it already
  created instead of being told a time it can no longer change is now too soon.
  The answer reports that delivery's REAL status: a key whose row was since
  cancelled is not ``already_scheduled``, and the key can never queue anything
  again;
* the **preflight** — the same engine ``preflight_publish`` runs — refuses with
  ``preflight_failed`` and the same ``issues``/remedy/reconnect fields. Its
  balance check is the credit gate for one delivery (credits are charged when
  the schedule publishes); several deliveries in one call are checked together
  (``bulk_delivery_ops.require_batch_credits``);
* a schedule is **bound to the content this call validated**
  (``confirmed_parts`` → ``scheduled_posts.parts_confirmed_at``, and the price
  in ``confirmed_settings``). The draft stays editable while the row waits, and
  the delivery worker publishes that snapshot rather than re-reading the draft
  at send time. A web schedule passes nothing and keeps the composer's
  contract: it publishes the user's current version;
* the **per-account pace** (``pace_ops``) is decided under
  ``account_pace_lock``, taken before the posts row lock and
  ``schedule_post``'s delivery lock, with no commit until the insert;
* the **PUBLISH bucket is charged last**, once the row exists — and the row is
  taken back out if the bucket is what refuses, so "rate limited" and the
  calendar agree.

Cancelling, listing and reporting on an existing delivery are ``delivery_ops``.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid5

from sqlalchemy.exc import IntegrityError

from app.edition_text import sold
from app.mcp import credit_outlook, draft_accounts, pace_ops, publish_guards, reply_target_ops
from app.mcp.common import as_instant, publish_platforms, iso, parse_datetime, same_instant
from app.mcp.errors import McpFailure, public_issues, remedy_for_codes
from app.mcp.gates import require_publisher
from app.mcp.publish_ops import HIDDEN_STATUS, approved_credits, post_and_target
from app.mcp.ratelimit import RateClass, take
from app.mcp.reconnect import reconnect_for_codes
from app.mcp.user_time import localize
from app.services.publish import (
    ACTIVE_DELIVERY_STATUSES,
    MCP_LATE_GRACE,
    MCP_MIN_LEAD,
    DeliveryClaimConflict,
    account_pace_lock,
    far_bound,
    live_schedule_for,
    load_post_for_schedule,
    mcp_time,
    schedule_entry,
    schedule_for_idempotency_key,
    schedule_post,
)
from app.services.publish.queue import NEXT_SLOT, next_slot


def _session():
    from app.database import SessionLocal

    return SessionLocal()


#: The notes ``schedule_draft`` answers with. The shape around them —
#: ``scheduled_post_id`` · ``already_scheduled`` · ``scheduled_at`` — is what
#: agents read, so every answer is built by the one function below.
_QUEUED_NOTE = (
    "Queued. Postory publishes it at that time and notifies the user; it shows "
    "on the Postory calendar. {cancel} it to a draft. {ends_it} cancels it. "
    "If AI access is still paused when it is due, it is skipped."
)
_CANCEL = "A cancel before then returns"
#: Only for a delivery that costs credits: a plan's posts cost none, and a note that
#: named credits on each of them had the AI app tell the user they would be charged.
_CANCEL_PRICED = sold(
    "Its credits are charged when it publishes; a cancel before then costs nothing and returns", _CANCEL,
)
#: What revoking the caller's credential is called, by ``caller.credential``:
#: an API key is revoked in AI apps → API keys, not disconnected.
_ENDS_IT = {"api_key": "Revoking this API key"}
_ENDS_IT_DEFAULT = "Disconnecting this AI app"


def queued_note(caller=None, *, priced: bool = False) -> str:
    """The queued note, naming what ends ``caller``'s access and, for a delivery
    that costs credits (``priced``), when they are charged."""
    credential = getattr(caller, "credential", None)
    return _QUEUED_NOTE.format(
        cancel=_CANCEL_PRICED if priced else _CANCEL,
        ends_it=_ENDS_IT.get(credential, _ENDS_IT_DEFAULT),
    )

_EXISTING_NOTE = (
    "This post already has a delivery queued for that account. "
    "Re-time it with bulk_deliveries action reschedule."
)
#: A replayed key whose row still exists but is no longer live — cancelled
#: with ``return_to_draft=false``, or by the grant being revoked — is not
#: "already scheduled": nothing is queued, and while that row stands the
#: partial unique index ``uq_scheduled_posts_idempotency`` keeps the key from
#: queueing anything. A default cancel (``return_to_draft=true``) DELETES the
#: row, so the key is free again and the next call with it queues a new
#: delivery.
_DEAD_NOTE = (
    "The delivery this idempotency_key created is no longer queued, and nothing "
    "is scheduled now. Check its status, then schedule again with a NEW "
    "idempotency_key if the post should still go out."
)


_REPEATS_NOTE = "This post repeats (`repeat`): its copies start from this schedule. Tell the user; set_repeat off stops it."
_SLOT_NOTE = "Placed in this account's next free posting slot: {at}."
_LATE_NOTE = "The time asked for is too near or just past, so it goes out at the first one possible: {at}."


def parse_when(value, name: str, zone=None):
    """``scheduled_at`` as given: an instant (``zone``: the clock of one with no
    offset, ``user_time.zone_for``), or :data:`queue.NEXT_SLOT` — the
    account's next free posting slot, resolved when the delivery is queued."""
    if value == NEXT_SLOT:
        return NEXT_SLOT
    return parse_datetime(value, name, zone)


#: A next-slot request on accounts whose posting slots are off.
SLOTS_OFF_MESSAGE = (
    "Posting slots are off for this account, so it has no next free slot. "
    "Give scheduled_at a time (ISO 8601) instead."
)


def slots_off_failure(connections) -> McpFailure:
    """``slots_off``, the accounts named in structured fields, never the message."""
    from app.services.publish.queue import SLOTS_OFF, handles

    return McpFailure(
        SLOTS_OFF_MESSAGE, code=SLOTS_OFF,
        accounts=handles(connections), connection_ids=[str(c.id) for c in connections],
        hint="Ask the user for a time, or publish now. Nothing was queued.",
    )


def require_slots_on(db, connections) -> None:
    """Refuse a next-slot request whole when any of ``connections`` has its
    posting slots off (``slots_off``), before anything is written."""
    from app.services.publish.queue import SlotsOff, require_slots_on as require

    try:
        require(db, list(connections))
    except SlotsOff as exc:
        raise slots_off_failure(exc.connections) from exc


def resolve_slot(db, target, *, taken=()):
    """The account's next free slot inside the MCP horizon, or ``conflict``
    (``slots_off`` when its posting slots are off).

    ``queue.next_slot`` starts past ``MCP_MIN_LEAD`` and is pace-clean;
    ``mcp_time`` still bounds it at 30 days.
    """
    from app.services.publish.queue import SlotsOff
    from app.services.publish.schedule import MCP_HORIZON

    try:
        at = next_slot(db, target, taken=taken, horizon_days=MCP_HORIZON.days)
    except SlotsOff as exc:
        raise slots_off_failure(exc.connections) from exc
    if at is None:
        raise McpFailure(
            f"This account has no free posting slot in the next {MCP_HORIZON.days} "
            "days. Give scheduled_at a time instead.",
            code="conflict",
        )
    return mcp_time(at)


def schedule_body(row, *, created: bool, replayed: bool = False, credits=None, caller=None) -> dict:
    """The one answer shape, reporting the row's REAL state.

    ``already_scheduled`` is true only when the row still holds a queued
    delivery; ``status`` is the row's, always. ``credits`` — the price this
    call validated — only when this call actually QUEUED a delivery: a replay
    or an existing row created nothing and cost nothing.
    """
    active = row is not None and row.status in ACTIVE_DELIVERY_STATUSES
    body = {
        "scheduled_post_id": str(row.id) if row else None,
        "already_scheduled": (not created) and active,
        "status": row.status if row else None,
        "scheduled_at": iso(row.scheduled_at) if row else None,
        "post_id": str(row.post_id) if row else None,
        "connection_id": str(row.social_connection_id) if row else None,
        "note": queued_note(caller, priced=bool(credits)) if created else (_EXISTING_NOTE if active else _DEAD_NOTE),
    }
    if active and not created:
        body["hint_id"] = "reschedule_existing"
    if replayed:
        body["replayed"] = True
    if created and credits is not None:
        body["credits"] = credits
    return body


def _asked_time(row, asked) -> bool:
    """``row`` was queued for ``asked``: that very instant, or, asked late, the
    earliest one ``mcp_time`` gave it when the row was made. Every late time
    asks for that same earliest instant, so another late one under the key is
    the same delivery too (never a second), answered with its real time."""
    if same_instant(row.scheduled_at, asked):
        return True
    made, at, wanted = as_instant(row.created_at), as_instant(row.scheduled_at), as_instant(asked)
    if None in (made, at, wanted):
        return False
    soonest = at <= made + MCP_MIN_LEAD + timedelta(minutes=1)
    return soonest and at - MCP_MIN_LEAD - MCP_LATE_GRACE <= wanted < at


def _same_delivery(row, post, target, scheduled_at, *, grant_id) -> bool:
    """A replayed key answers for the delivery it created, and nothing else;
    True when this grant created it (a replay), False when another grant of
    the same user did (the delivery is answered as already queued, as a call
    with no key answers it: ``live_schedule_for``).

    An IDENTITY check, not a liveness one — a cancelled row is still the
    delivery this key created, and ``schedule_body`` reports its status. The
    time is compared as an instant (``same_instant``), never as two strings;
    a ``next_slot`` replay (``scheduled_at`` None) takes the time the key got.
    Since a
    schedule needs none, so the same user, post, account and time under a
    reconnected client's new grant was refused while it was queued.
    """
    if (
        row.user_id != post.user_id
        or row.post_id != post.id
        or row.social_connection_id != target.id
        or (scheduled_at is not None and not _asked_time(row, scheduled_at))
    ):
        raise McpFailure(
            "That idempotency_key already belongs to a different scheduled "
            "delivery. Use a new key.",
            code="conflict",
        )
    return row.mcp_grant_id == grant_id


def checked_preflight(db, user, post, target, scheduled_at):
    """The preflight of this delivery, or ``preflight_failed`` carrying the
    same issues and remedy fields ``preflight_publish`` shows."""
    from app.services.publish.preflight import preflight

    pf = preflight(
        db, user, post, target, scheduled_at=scheduled_at,
        allowed_platforms=publish_platforms(),
    )
    if not pf.ok:
        raise preflight_refusal(pf.issues)
    return pf


def preflight_refusal(issues, message: str = "This post cannot be scheduled as it is.", **fields) -> McpFailure:
    """``preflight_failed`` over a preflight's issues: the issues and the
    remedy/reconnect fields their codes carry — the one body a schedule's
    refusal and ``set_repeat``'s account answer (``post_automation_ops``) give."""
    codes = [issue.code for issue in issues]
    # Merged, not two splats: both halves can carry a `hint`; reconnect
    # wins, since a dead token has its own.
    return McpFailure(
        message, code="preflight_failed", issues=public_issues(issues),
        **{**remedy_for_codes(codes), **reconnect_for_codes(codes)}, **fields,
    )


def account_issues(db, user, post, target) -> list:
    """The schedule path's account gates for ``target`` (``preflight``'s own,
    run alone, read-only): what ``checked_preflight`` refuses before any
    content is read."""
    from app.services.publish.preflight import account_issues as gates

    return gates(db, user, post, target, allowed_platforms=publish_platforms())


def account_key(idempotency_key, connection_id):
    """One account's key under a several-account call's key: replaying the
    call replays every account's delivery, and no two rows share a key."""
    return uuid5(idempotency_key, str(connection_id)) if idempotency_key else None


def schedule_one(
    db, caller, user, post, target, scheduled_at, *, idempotency_key=None, pf=None, allow_republish=False,
) -> dict:
    """Queue ``post`` to ``target`` at ``scheduled_at``, or raise the refusal.

    ``pf`` is a preflight the caller already ran for this delivery (a batch
    checks every item before it queues any); without one it runs here.
    ``scheduled_at`` may be :data:`NEXT_SLOT`: the slot is found now and again
    under the account's pace lock, where it is decided.
    """
    slot = scheduled_at == NEXT_SLOT
    asked = None if slot else scheduled_at
    replayed = schedule_for_idempotency_key(db, user.id, idempotency_key)
    if replayed is not None:
        own = _same_delivery(replayed, post, target, asked, grant_id=caller.grant_id)
        return schedule_body(replayed, created=False, replayed=own)
    # The horizon bounds a NEW delivery, so it is checked after the replay.
    # Postory's own chat is held only to the 2-minute lead (``far_bound``);
    # a slot is found inside the 30 days either way.
    if slot:
        scheduled_at = resolve_slot(db, target)
    scheduled_at = mcp_time(scheduled_at, far=far_bound(caller))
    if post.status == HIDDEN_STATUS:
        raise McpFailure("Draft not found.", code="not_found")
    # A post status `schedule_post` would refuse, or a direct publish of this
    # post to this account in flight (`already_publishing` with the task to
    # poll). A post scheduled for, or delivered to, ANOTHER account is no
    # refusal: one post, several accounts, one delivery each.
    publish_guards.require_schedulable(db, post, target, allow_republish=allow_republish)
    existing = live_schedule_for(db, post.id, target.id)
    if existing is not None:
        return schedule_body(existing, created=False)
    if pf is None:
        pf = checked_preflight(db, user, post, target, scheduled_at)

    # The decisive pace check. The advisory lock is transaction-scoped, so it
    # is held past this block until `schedule_post`'s one commit after its
    # insert — nothing between here and that insert commits.
    with account_pace_lock(db, user.id, target.id):
        if slot:
            # Another schedule may have taken it since; nothing is queued yet.
            scheduled_at = resolve_slot(db, target)
        # A Studio time the user wrote is warned, never refused (`pace_for`).
        _verdict, pace_warning = pace_ops.pace_for(
            caller, db, target, scheduled_at, post=post,
            texts=pace_ops.pf_texts(pf), exclude_post_id=post.id,
        )
    locked = load_post_for_schedule(db, user, post.id)
    # An AI app's row is BOUND to the copy and price validated above: the draft
    # stays editable while it waits. Studio's principal (``services/studio_actions``)
    # sets ``bind_snapshot=False``: the user keeps editing in the composer and the
    # web rule holds — the current version publishes at its time.
    bind = getattr(caller, "bind_snapshot", True)
    # Same order as schedule_post: post row, then delivery lock.
    from app.services.publish.locks import take_delivery_lock

    take_delivery_lock(db, user.id, post.id, target.id)
    publish_guards.require_no_partial_delivery(db, locked, target)
    try:
        # `schedule_post` runs the reply gate again under the lock and raises;
        # this keeps the race (target answered or taken meanwhile) a typed code.
        with reply_target_ops.typed_refusals():
            result = schedule_post(
                db, user, locked, [schedule_entry(target.id, scheduled_at)],
                mode="auto", created_via=caller.created_via, mcp_grant_id=caller.grant_id,
                source=getattr(caller, "schedule_source", "mcp"),
                confirmed_parts=pf.resolved_parts if bind else None,
                confirmed_settings=pf.confirmed_settings if bind else None,
                mcp_grant_token_version=(user.token_version or 0) if bind else None,
                idempotency_key=idempotency_key,
            )
    except DeliveryClaimConflict as exc:
        # A direct publish for this pair was dispatched between the check and
        # the service's own check under the lock.
        db.rollback()
        raise McpFailure(
            "A delivery of this post to that account is already in "
            "progress, so it cannot also be scheduled.",
            code="already_publishing",
            task_id=str(exc.claim.id),
            hint="Poll get_publish_status with that task_id.",
            hint_id="poll_task",
        ) from exc
    except IntegrityError:
        # Two replays of one key raced; the winner's row is the answer.
        db.rollback()
        winner = schedule_for_idempotency_key(db, user.id, idempotency_key)
        if winner is None:
            raise
        own = _same_delivery(winner, post, target, asked, grant_id=caller.grant_id)
        return schedule_body(winner, created=False, replayed=own)
    if not result.created:
        # A live row appeared between the check above and the insert.
        return schedule_body(live_schedule_for(db, post.id, target.id), created=False)
    row = result.created[0]
    # One publish slot per delivery actually created, so a refused schedule
    # costs none; if the bucket refuses, the row goes back out.
    try:
        take(user.id, RateClass.PUBLISH)
    except Exception:
        from app.services.publish.cancel import cancel_scheduled_post

        cancel_scheduled_post(db, user, row, return_to_draft=True)
        raise
    row_at = row.scheduled_at
    body = schedule_body(row, created=True, credits=approved_credits({"cost": pf.cost}), caller=caller)
    if slot:
        body["note"] = f"{_SLOT_NOTE.format(at=body['scheduled_at'])} {body['note']}"
    elif not same_instant(row_at, asked):
        body["note"] = f"{_LATE_NOTE.format(at=body['scheduled_at'])} {body['note']}"
    if pace_warning:
        body["pace_warning"] = pace_warning
    if pf.cost.get("x_posts_note"):
        # The plan's X posts may run out before this one goes: then it costs credits.
        body["x_posts_note"] = pf.cost["x_posts_note"]
    if post.repeat_interval is not None:
        # A cancelled schedule keeps the post's repeat: this one starts it again, never unsaid.
        from app.mcp.post_automation_ops import repeat_block

        body["repeat"] = repeat_block(db, user, post)
        body["note"] = f"{body['note']} {_REPEATS_NOTE}"
    return body


def run_schedule(caller, params: dict) -> dict:
    db = _session()
    try:
        user = require_publisher(db, caller)
        post, target = post_and_target(
            db, caller, user, params["post_id"], params["connection_id"]
        )
        if params["connection_id"] is None and draft_accounts.is_multi(post):
            # Every live account of the draft in this one call:
            # scheduling only the primary would leave the others silently out.
            from app.mcp import bulk_delivery_ops  # it imports this module

            body = bulk_delivery_ops.schedule_draft_accounts(
                db, caller, user, post, params["scheduled_at"], params["idempotency_key"],
                allow_republish=params.get("allow_republish", False),
            )
            if body is not None:
                body = localize(_with_preview(db, post, body, params), user)
                if not any(line.get("ok") for line in body["deliveries"]):
                    raise _none_scheduled(body)
                return body
        body = schedule_one(
            db, caller, user, post, target, params["scheduled_at"],
            idempotency_key=params["idempotency_key"],
            allow_republish=params.get("allow_republish", False),
        )
        body = credit_outlook.add(db, user, body, check=credit_outlook.queued(body))
        return localize(_with_preview(db, post, body, params), user)
    finally:
        db.close()


def _none_scheduled(body: dict) -> McpFailure:
    """Every account of a several-account draft refused: a refusal, as a
    one-account draft's is, so an automation's step fails instead of passing
    with nothing queued (Make, live 2026-12-12). The code is the one every
    line shares, else ``not_scheduled``; ``deliveries`` says why per account."""
    codes = {str((line.get("error") or {}).get("code") or "") for line in body["deliveries"]}
    code = codes.pop() if len(codes) == 1 and "" not in codes else "not_scheduled"
    return McpFailure(
        "No account was scheduled: `deliveries` says why for each.", code=code, **body,
    )


def _with_preview(db, post, body: dict, params: dict) -> dict:
    """``preview_url`` when the post has a public preview link;
    ``share_preview`` makes one. Absent otherwise."""
    from app.services.post_share_links import preview_url_for

    url = preview_url_for(post, db=db, create=bool(params.get("share_preview")))
    if url:
        body["preview_url"] = url
    return body


__all__ = [
    "account_issues", "account_key", "checked_preflight", "parse_when", "preflight_refusal", "require_slots_on", "resolve_slot", "run_schedule",
    "schedule_body", "schedule_one", "slots_off_failure",
]
