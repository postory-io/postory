"""Where a Studio turn's new posts go.

An AI app's chat (``generate_post``) carries a server-written ``placement_default``
(plain drafts); any create turn may name a
placement itself (``PostPlan.placement``, the kind code combines from the plan's
``placement_where`` and ``placement_schedule``, used only when its quote is this
turn's words). :func:`resolve` picks the one that holds, :func:`place` acts on it:

* ``drafts`` — each post saved as a draft (no date);
* ``free_slots`` — each saved as a draft dated at its own spread slot
  (``publish/slot_spread``: at most ``per_day`` a day, 2 hours apart, around the
  dated drafts and deliveries already there). ``Post.event_date`` only: no
  delivery, no credits;
* ``schedule_free_slots`` — saved, then scheduled at those slots through the
  SCHEDULE branch's own op (``studio_actions.schedule``: horizon, pace, credits);
  on an account whose posting slots are off, saved as plain drafts and answered
  ``slots_off`` — ``free_slots`` still dates drafts at its slots;
* ``schedule_at`` — saved and scheduled at the time the user named, only when its
  words are the user's — this turn's, or an earlier message of the chat it continues
  in order (``time_words_this_turn``: a word in any inflected
  form, a number exactly) and its hour a number they wrote or their ``placement_hour_quote``
  (``schedule_hour.hour_named``); else "which time?" and nothing is saved;
* ``dated_draft`` — saved as a draft dated at the time the user named (a time
  with no ask to schedule it), its words this turn's as for ``schedule_at``.

A timed kind may give each post its own time ("one per day Monday to Friday at
9:00", the plan's ``placement_times``): post i goes at time i; a post
past the list is not saved and the reply asks its time ("Which time for posts 4
and 5?"). One time, or none listed: every post at ``placement_at``.

A slot kind may start on a day the user named ("put them in my free slots from
Dec 14", ``placement_from``): no slot before that day's local midnight, its words
this turn's, else "from which day?" and nothing is saved — never dropped (
qa: the create path spread from today); plain ``drafts`` with a first day named ("save
them as drafts for next week") are ``free_slots`` — the period is kept, never dropped.
Scheduling still holds its 30 days: a
first day past them is ``too_far`` (the posts saved as plain drafts), and the
slots are looked for only up to that horizon.

An AI app's chat (``generate_post``) is drafts only: the two scheduling kinds save
drafts there, dated at the slots or the named time (:func:`drafts_only_kind`).

Every save is the one Studio save path (``studio_drafts.save_session_post``).
Each post's outcome is an ``ActionResult``: a placed draft is ``draft_saved`` with
``at`` (its receipt reads "Saved to drafts · Tue 9:00 · X").
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.user import User

logger = logging.getLogger(__name__)

#: The session state keys an AI app's chat carries (``mcp/generation_ops.py``).
PLACEMENT_DEFAULT_KEY = "placement_default"
STUDIO_ORIGIN_KEY = "studio_origin"
#: Kinds a session default may hold (a time is never a default).
DEFAULT_KINDS = ("drafts", "free_slots", "schedule_free_slots")
SLOT_KINDS = ("free_slots", "schedule_free_slots")
#: A chat an AI app or the API started through ``generate_post``: ``studio_origin``
#: is written by the server at creation (never by a client's request), with the
#: app's provenance beside it, which its saves carry.
MCP_ORIGIN = "mcp"
MCP_PROVENANCE_KEY = "_mcp_provenance"
#: On the turn's own record (``TURN_RECORD_KEY``): the turn ``generate_post`` started
#: (``sessions.chat.dispatch_turn(mcp_run=True)``). The user's later turns in the chat
#: are any chat turn.
MCP_RUN_KEY = "mcp_run"
#: A draft dated at the named time: a plan's time with no ask to schedule, or an AI app's ``schedule_at``.
DATED_DRAFT = "dated_draft"
#: A generation's saved draft to schedule at ``at`` once its create is done.
TO_SCHEDULE = "to_schedule"
#: Beside it: the post generation whose turn it is (``generate_post``, ``post_generations``).
GENERATION_KEY = "generation_id"
#: Kinds that need the time the user named (``at``).
TIMED_KINDS = ("schedule_at", DATED_DRAFT)


def provenance(state: Mapping[str, Any]) -> dict:
    """``save_session_post`` keywords for an AI app's chat (``created_via`` and
    ``mcp_grant_id``), else ``{}`` (a Studio save stays ``chat``)."""
    from uuid import UUID

    from app.services.posts.provenance import AGENT_SOURCES

    if state.get(STUDIO_ORIGIN_KEY) != MCP_ORIGIN:
        return {}
    origin = state.get(MCP_PROVENANCE_KEY) if isinstance(state.get(MCP_PROVENANCE_KEY), Mapping) else {}
    created_via = origin.get("created_via") if origin.get("created_via") in AGENT_SOURCES else MCP_ORIGIN
    try:
        grant = UUID(str(origin["grant_id"])) if origin.get("grant_id") else None
    except ValueError:
        grant = None
    return {"created_via": created_via, "mcp_grant_id": grant}


def origin_via(state: Mapping[str, Any]) -> Optional[str]:
    """Who started an AI app's chat — ``created_via`` mcp/api — else None (the
    Studio's own chat). The Studio list reads the same in SQL (``studio_projects``)."""
    return provenance(state).get("created_via")


def agents_turn(state: Mapping[str, Any]) -> bool:
    """A turn an AI app or the API started in its chat; the user's own turns there are any chat turn."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    record = state.get(TURN_RECORD_KEY)
    return state.get(STUDIO_ORIGIN_KEY) == MCP_ORIGIN and isinstance(record, Mapping) and bool(record.get(MCP_RUN_KEY))


def drafts_only_kind(state: Mapping[str, Any], placement: Mapping[str, Any]) -> Optional[str]:
    """The placement kind :func:`place` runs. An AI app's turn is drafts only
    (``generate_post`` needs only ``postory:drafts``):
    a scheduling placement it asks for saves drafts instead — dated at the
    free slots, or at the named time (:data:`DATED_DRAFT`), else plain — unless its
    generation may schedule (``generation_turn.may_schedule``). Nothing in
    such a turn queues a delivery under the in-app principal."""
    from app.agents.generation_turn import may_schedule

    kind = placement.get("kind")
    if not agents_turn(state) or may_schedule(state) or kind not in ("schedule_free_slots", *TIMED_KINDS):
        return kind
    if kind == "schedule_free_slots":
        return "free_slots"
    return DATED_DRAFT if placement.get("at") is not None else "drafts"


def _from_day(state: Mapping[str, Any], fields: Mapping[str, Any]) -> tuple[bool, Optional[datetime]]:
    """The plan's first day (``placement_from``, its words in ``placement_from_quote``)
    as the queue reads one (``schedule_queue.first_day``)."""
    from app.agents.graph.pipeline.schedule_queue import first_day

    return first_day(state, fields.get("placement_from"), fields.get("placement_from_quote"), asked_ok=True,
                     chat_ok=True)


def _local_time(state: Mapping[str, Any], value: Any) -> Optional[datetime]:
    """A planner's local ``YYYY-MM-DDTHH:MM`` in the chat's zone, as UTC; None when unreadable."""
    from app.agents.graph.pipeline.schedule_ops import chat_zone

    if not value:
        return None
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=chat_zone(state))).astimezone(timezone.utc)


def resolve(state: Mapping[str, Any], fields: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """``{"kind", "per_day", "at", "after", "from_ok", "source"}`` for this turn, or
    None (no placement); a timed kind with a time per post adds ``"times"``.

    The plan's placement wins when its quote is this turn's words; a ``schedule_at``
    whose time is not quoted keeps ``at`` None ("which time?"). Otherwise the
    chat's ``placement_default``. A slot kind's first day (:func:`_from_day`) is
    ``after``; ``from_ok`` False when one was named but cannot be used.
    """
    from app.agents.graph.pipeline.schedule_hour import hour_named
    from app.agents.graph.pipeline.schedule_queue import first_day
    from app.agents.shared.turn_quotes import quoted_this_turn, time_words_this_turn

    # Retired calendar wizard chats stay readable, but their preset no longer
    # auto-places future turns. An explicit request below still works.
    default = state.get(PLACEMENT_DEFAULT_KEY) if state.get(STUDIO_ORIGIN_KEY) != "calendar" else None
    default = default if isinstance(default, Mapping) and default.get("kind") in DEFAULT_KINDS else None
    per_day = int((default or {}).get("per_day") or 1)
    fields = fields or {}
    kind = fields.get("placement")
    from_ok, after = _from_day(state, fields)
    if kind == "drafts" and after is not None:  # a period they named dates the drafts, never dropped
        kind = "free_slots"
    # The asking words this turn's or the request its question answered ("…and schedule it
    # tomorrow at 9", a facts question, the answer — the schedule was dropped), in order, a word in any
    # inflected form (``time_words_this_turn``, A1b): a schedule the planner read is never silently lost.
    quote = fields.get("placement_quote")
    # Or an earlier message of the chat this one continues (``chat_ok``).
    quoted = kind and (quoted_this_turn(state, quote, asked_ok=True, chat_ok=True)
                       or time_words_this_turn(state, quote, asked_ok=True, chat_ok=True))
    if kind and not quoted:
        logger.info("[STUDIO] plan placement %s dropped: quote %r not this turn's", kind, fields.get("placement_quote"))
    if quoted:
        at, times = None, []
        # The time's words this turn's, in order: "Monday to Friday at 9:00" may be
        # quoted with a word left out, never a time the user did not write.
        # Their hours too (``schedule_hour.hour_named``): "schedule it on friday" names none.
        listed = [v for v in [fields.get("placement_at"), *(fields.get("placement_times") or [])] if v]
        if kind in TIMED_KINDS and time_words_this_turn(state, fields.get("placement_at_quote"), asked_ok=True,
                                                         chat_ok=True) and all(
                hour_named(state, v, fields.get("placement_at_quote"), fields.get("placement_hour_quote"))
                for v in listed):
            at = _local_time(state, fields.get("placement_at"))
            times = [t for t in (_local_time(state, v) for v in fields.get("placement_times") or []) if t]
            at = at or (times[0] if times else None)
        slots = kind in SLOT_KINDS
        placement = {"kind": kind, "per_day": per_day, "at": at, "after": after if slots else None,
                     "from_ok": from_ok or not slots, "source": "plan"}
        if slots and after is not None:  # the period's last day ("for next week" -> its Sunday), its words the first's
            ok, last = first_day(state, fields.get("placement_until"), fields.get("placement_from_quote"), True, True)
            if ok and last is not None and last >= after:
                placement["before"] = last + timedelta(days=1)
        if len(times) > 1:  # one listed time is the one time for every post
            placement["times"] = times
        return placement
    if default:
        return {"kind": default["kind"], "per_day": per_day, "at": None, "after": after, "from_ok": from_ok,
                "source": "default"}
    return None


def _slots_off(db, connections) -> list:
    """The accounts among ``connections`` whose posting slots are off."""
    from app.services.publish.queue import slots_off_ids

    off = slots_off_ids(db, [c.id for c in connections])
    return [c for c in connections if c.id in off]


def _result(code: str, ok: bool = False, **extra) -> dict:
    from app.services.studio_actions import ActionResult

    return ActionResult(op="place", ok=ok, code=code, **extra).as_dict()


def _accounts(state: Mapping[str, Any], session_post: Mapping[str, Any]) -> list[str]:
    from app.agents.graph.pipeline.op_accounts import resolve_accounts
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    return resolve_accounts(state, ScheduleOp(action="schedule_next_slot"), session_post=dict(session_post))


def _save(db, user, state, session_post, at: Optional[datetime], *, in_slot: bool = False,
          since: Optional[Mapping[str, str]] = None):
    """``(ActionResult dict, Post | None)`` — one save through the Studio save path.
    ``params.slot``: ``at`` is a free slot the placement found, not a time the user
    named; ``params.from``: the first day those slots were held to."""
    from fastapi import HTTPException

    from app.services import generation_scope
    from app.services.studio_actions import save_key
    from app.services.studio_drafts import save_session_post

    base = {"session_post_id": str(session_post.get("id") or "") or None}
    # A post generation's save is replay-safe: the same board post placed again answers its draft.
    key = {"idempotency_key": save_key(session_post)} if generation_scope.current() is not None else {}
    try:
        saved = save_session_post(db, user, state, session_post, placement_at=at, **provenance(state), **key)
    except HTTPException:
        db.rollback()
        return _result("save_failed", **base), None
    post = saved.post
    accounts = [str(post.social_connection_id)] if post.social_connection_id else []
    accounts += [cid for cid in _accounts(state, session_post) if cid not in accounts]
    return _result(
        "draft_saved", ok=True, post_id=str(post.id), connection_ids=accounts,
        at=at.isoformat() if at else None, params={"placed": at is not None, "slot": in_slot and at is not None, **(since if in_slot and at else {})},
        **base,
    ), post


#: Board post key of the date its placement saved its draft at (ISO; None: undated).
PLACED_AT_KEY = "placed_at"


def saved_marks(results: Sequence[Mapping[str, Any]], saved: Mapping[str, str]) -> dict[str, dict]:
    """``{session_post_id: marks}`` for the posts :func:`place` saved: the draft
    (``saved_draft_id``) and the date this placement set on it (:data:`PLACED_AT_KEY`,
    its ``draft_saved`` result's ``at``) — read by an AI app's answer, whatever set it."""
    dated = {
        str(r.get("session_post_id")): r.get("at")
        for r in results
        if r.get("code") == "draft_saved" and r.get("ok") and r.get("session_post_id")
    }
    return {pid: {"saved_draft_id": draft_id, PLACED_AT_KEY: dated.get(pid)} for pid, draft_id in saved.items()}


def place(
    db: Session,
    user: User,
    state: Mapping[str, Any],
    session_posts: Sequence[Mapping[str, Any]],
    placement: Mapping[str, Any],
    *,
    now: Optional[datetime] = None,
    verify: Optional[Any] = None,
) -> tuple[list[dict], dict[str, str]]:
    """Act on ``placement`` for ``session_posts`` (module docstring).

    ``verify(db, session_post, draft) -> bool``: a check of each saved draft before any
    delivery is made (a carousel's slides copied whole and in order); a draft
    that fails it is deleted, nothing is scheduled, and the outcome is ``save_incomplete``.

    ``(results, saved)``: every outcome as an ``ActionResult`` dict, and
    ``{session_post_id: draft id}`` for the posts saved.
    """
    from app.services import generation_scope
    from app.services.publish import MCP_HORIZON
    from app.services.publish.queue import handles
    from app.services.publish.slot_spread import HORIZON_DAYS, spread
    from app.services.studio_plan import chat_connections, state_connection_ids

    kind = drafts_only_kind(state, placement)
    posts = [p for p in session_posts if isinstance(p, Mapping) and p.get("id")]
    results: list[dict] = []
    saved: dict[str, str] = {}
    if not posts or not kind:
        return results, saved
    asks: list[dict] = []
    if kind in TIMED_KINDS and placement.get("at") is None:
        asks = [_result("needs_time", session_post_id=str(p["id"])) for p in posts]
    elif kind in SLOT_KINDS and placement.get("from_ok") is False:
        asks = [_result("needs_from_date")]
    if asks:
        if generation_scope.current() is None:
            return asks, saved
        # A generate_post request's posts are always saved: undated, the question beside them.
        results, kind = asks, "drafts"

    now = now or datetime.now(timezone.utc)
    after = placement.get("after") if kind in SLOT_KINDS else None
    before = placement.get("before") if after is not None else None
    since = {"from": after.isoformat(), **({"until": (before - timedelta(days=1)).isoformat()} if before else {})} \
        if after is not None else {}
    horizon = HORIZON_DAYS if before is None else min(HORIZON_DAYS, (before - max(now, after)).days + 1)
    if kind == "schedule_free_slots" and after is not None:
        # Scheduling holds 30 days from now: look for slots only up to them.
        horizon = (now + MCP_HORIZON - max(now, after)).days
        if after > now + MCP_HORIZON:
            results.append(_result("too_far", params=since))
            kind = "drafts"
    times: list[Optional[datetime]] = [None] * len(posts)
    if kind in TIMED_KINDS:
        # Each post its own named time when the plan listed them, else the one time.
        named = list(placement.get("times") or []) or [placement.get("at")] * len(posts)
        times = [*named[:len(posts)], *([None] * (len(posts) - len(named)))]
        # A post past the times the user named is not saved (a generate_post request's is, undated): the reply
        # asks its time.
        untimed = [p for p, t in zip(posts, times) if t is None]
        results += [_result("needs_time", session_post_id=str(p["id"])) for p in untimed]
        if generation_scope.current() is not None:
            _place_batch(db, user, state, untimed, [None] * len(untimed), "drafts", {}, results, saved, verify)
        posts, times = [p for p, t in zip(posts, times) if t], [t for t in times if t]
    if kind not in SLOT_KINDS:
        _place_batch(db, user, state, posts, times, kind, since, results, saved, verify)
    else:
        # Each post takes the free slots of the accounts it goes to (9): a Threads
        # post an X chat wrote for Threads lands in Threads' slots, never X's. One group per
        # set of accounts, each saved before the next looks, so no two share a slot.
        groups: dict[tuple, list] = {}
        for session_post in posts:
            ids = _accounts(state, session_post) or state_connection_ids(state)
            groups.setdefault(tuple(str(c.id) for c in chat_connections(db, user, ids)), []).append(session_post)
        missing, start = 0, len(results)
        for key, group in groups.items():
            connections = chat_connections(db, user, key)
            if kind == "schedule_free_slots" and connections and (off := _slots_off(db, connections)):
                # Scheduling at slots on a slots-off account: none is queued;
                # the posts are saved as plain drafts and the reply asks for a time.
                results.append(_result("slots_off", connection_ids=[str(c.id) for c in off],
                                       params={"accounts": handles(off), "count": len(group), **since}))
                _place_batch(db, user, state, group, [None] * len(group), "drafts", since, results, saved, verify)
                continue
            found = spread(db, connections, len(group), per_day=int(placement.get("per_day") or 1), now=now,
                           after=after, horizon_days=max(0, horizon)) if connections else []
            found = [at for at in found if before is None or at < before]  # inside the period they named
            if not connections:
                results.append(_result("no_account", params={"count": len(group), **since}))
            else:
                missing += len(group) - len(found)
            _place_batch(db, user, state, group, [*found, *([None] * (len(group) - len(found)))], kind, since,
                         results, saved, verify)
        if missing:  # said first, as before the saves
            results.insert(start, _result("no_free_slot", params={"count": missing, **since}))
    logger.info("[STUDIO] placement %s: %s", kind, [(r["code"], r.get("at")) for r in results])
    return results, saved


def _discard(db, user, post) -> None:
    """A draft this placement just saved that failed its check: deleted, so the board post
    keeps resolving to its complete shadow and a retry saves one verified draft."""
    from app.services import post_generation_receipts
    from app.services.posts.crud import delete_post

    try:
        post_generation_receipts.discard(db, post.id)
        delete_post(db, user, post.id)
    except Exception:  # noqa: BLE001 - logged; the outcome still says the save was incomplete
        db.rollback()
        logger.error("[STUDIO] could not delete incomplete draft %s", post.id, exc_info=True)


def _place_batch(db, user, state, posts, times, kind, since, results: list, saved: dict, verify=None) -> None:
    """Save (and schedule) ``posts`` at ``times``, adding their outcomes to ``results``."""
    from app.services import generation_scope, studio_actions
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    for session_post, slot in zip(posts, times):
        draft_at = slot if kind in ("free_slots", DATED_DRAFT) else None
        result, post = _save(db, user, state, session_post, draft_at, in_slot=kind == "free_slots", since=since)
        if post is None:
            results.append(result)
            continue
        if verify is not None and not verify(db, session_post, post):
            _discard(db, user, post)
            results.append(_result("save_incomplete", session_post_id=str(session_post["id"])))
            continue
        saved[str(session_post["id"])] = str(post.id)
        when = slot if kind in ("schedule_at", "schedule_free_slots") else None
        if when is None:
            results.append(result)
            continue
        accounts = _accounts(state, session_post)
        if not accounts and session_post.get(ACCOUNTS_CLEARED_KEY):
            # On no account (several, or none, on the network it was written for): which one?
            results.append(_result("needs_account", session_post_id=str(session_post["id"]),
                                   at=when.isoformat() if hasattr(when, "isoformat") else str(when)))
            continue
        if generation_scope.current() is not None:
            # Queued once its images are on it (``agent_v2/generation_placing``): a queued post takes no more changes.
            results.append(_result(TO_SCHEDULE, ok=True, post_id=str(post.id), session_post_id=str(session_post["id"]),
                                   at=when.isoformat(), connection_ids=accounts))
            continue
        for scheduled in studio_actions.schedule(db, user, post, accounts, when, session_post_id=str(session_post["id"])):
            results.append(scheduled.as_dict())


__all__ = [
    "DEFAULT_KINDS",
    "PLACEMENT_DEFAULT_KEY",
    "SLOT_KINDS",
    "DATED_DRAFT",
    "TIMED_KINDS",
    "TO_SCHEDULE",
    "agents_turn",
    "drafts_only_kind",
    "MCP_ORIGIN",
    "MCP_PROVENANCE_KEY",
    "PLACED_AT_KEY",
    "STUDIO_ORIGIN_KEY",
    "origin_via",
    "place",
    "provenance",
    "resolve",
    "saved_marks",
]
