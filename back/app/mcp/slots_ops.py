"""``get_posting_slots``'s work: the next times one X account may take a post.

The slot search lives in ``services/publish/posting_slots.py`` (the queue and
the agent's scheduling share it); this module adds the MCP parts — ``after``, the
permission check, the notes a model reads. Built on the pace itself
(``services/publish/pacing.py``), not a copy of its rules: each slot is what ``pacing.earliest`` returns for the post lane, and a
found slot joins the load as a counted :class:`pacing.Instant` before the next
search — ``check_account_pace`` uses the same trick for its ``next_allowed_at``.
So a slot passes the 10-minute gap and the 30-per-24-hours cap against every
delivery already queued, scheduled or sent, and against the slots before it.

**No text is searched.** ``pacing._conflict`` runs the duplicate-text rule only
when the candidate has text, and a slot has none, so ``""`` goes in and no
stand-in string exists to leak anywhere. The duplicate rule is still enforced
where it belongs: ``schedule_draft`` re-checks the real copy.

``prefer_best_hours`` ranks by the user's own history
(``x_data/performance.hour_scores``, last 90 days, hours with 3+ posts): the
free slots inside the best local hours over the next 7 days, best hour first.
It needs the account-data permission; without it, or without enough history,
the answer is soonest-first and says why.

**Saved slots win.** An account whose user saved weekly posting slots
(``connection_publish_prefs.slots``) answers its next free ones — the user's
slots ∩ the pace, through the same ``queue.SlotQueue`` the web queue and
``schedule_draft("next_slot")`` take — with ``ranked_by: "saved_slots"``.

**Slots off**: an account whose user turned its posting slots
off answers no slots, ``slots_enabled: false`` and :data:`SLOTS_OFF_NOTE` — its
posts go out at a time the user picks, and ``"next_slot"`` is ``slots_off``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from app.mcp.auth import McpCaller
from app.mcp.common import publish_platforms, iso, read_scope_connections
from app.mcp.errors import McpFailure
from app.mcp.scopes import SCOPE_DATA, label
from app.services.publish.posting_slots import (
    RANK_HISTORY_DAYS,
    RANK_HORIZON_DAYS,
    Loader as _Loader,
    ceil_minute as _ceil_minute,
    earliest_start,
    ranked as _ranked,
    soonest as _soonest,
)


#: The answer for an account whose posting slots are off.
SLOTS_OFF_NOTE = (
    "Posting slots are off for this account: its posts are scheduled at a time "
    "the user picks (scheduled_at as ISO 8601), never \"next_slot\"."
)


def _slots_off(db, connection, tz: str) -> Optional[dict]:
    """The answer for a slots-off account, or None when its slots are on."""
    from app.services.publish.queue import slots_off_ids

    if connection.id not in slots_off_ids(db, [connection.id]):
        return None
    return {"connection_id": str(connection.id), "tz": tz, "slots_enabled": False,
            "slots": [], "note": SLOTS_OFF_NOTE}


def _start_at(after: Optional[datetime], now: datetime) -> datetime:
    """The first instant a slot may take: what ``schedule_draft`` will accept.

    ``schedule.MCP_MIN_LEAD`` plus a margin from now, or ``after`` when later;
    an ``after`` past ``MCP_HORIZON`` could only yield slots that
    ``schedule_draft`` refuses, so it is refused here, naming the limit.
    """
    from app.services.publish.schedule import MCP_HORIZON

    if after is not None:
        after = after if after.tzinfo else after.replace(tzinfo=timezone.utc)
        if after > now + MCP_HORIZON:
            raise McpFailure(
                f"after must be within {MCP_HORIZON.days} days from now: "
                "schedule_draft only accepts times inside that window.",
                code="invalid_argument", message_id="slots_after_horizon",
            )
    earliest = earliest_start(now)
    return max(_ceil_minute(after), earliest) if after is not None else earliest


def posting_slots(
    caller: McpCaller,
    connection_id: Optional[UUID],
    count: int,
    after: Optional[datetime],
    prefer_best_hours: bool,
) -> dict:
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.calendar_timezone import user_zone
    from app.services.publish import pacing

    db = SessionLocal()
    try:
        scoped, _ids, _handles = read_scope_connections(
            db, caller, connection_id, publish_platforms()
        )
        connection = scoped[0]
        tz, zone = user_zone(db.get(User, caller.user_id))
        off = _slots_off(db, connection, tz)
        if off is not None:
            return off
        now = datetime.now(timezone.utc)
        start_at = _start_at(after, now)
        gap, cap = pacing.min_gap(), pacing.daily_cap()
        load = _Loader(db, connection.id, start_at - pacing.DAY)
        queued = sum(
            1 for i in load(start_at + pacing.DAY)
            if pacing.is_post(i) and start_at <= i.at < start_at + pacing.DAY
        )
        body: dict = {
            "tz": tz,
            "pace": {
                "min_gap_minutes": int(gap.total_seconds() // 60),
                "daily_cap": cap,
                "queued_next_24h": queued,
            },
            "ranked_by": "soonest",
        }
        slots: list[tuple[datetime, Optional[int]]] = []
        saved = _saved_slots(db, connection, start_at, now, count)
        if saved is not None:
            # The user's own weekly slots win: the times the web queue and
            # schedule_draft("next_slot") use, each still pace-clean.
            slots = [(slot, None) for slot in saved]
            body["ranked_by"] = "saved_slots"
            if prefer_best_hours:
                body["note"] = (
                    "This account has its own posting slots, so these are its next "
                    "free ones; best hours are not used."
                )
            if len(slots) < count:
                body["note"] = (
                    f"Only {len(slots)} of this account's posting slots are free before "
                    f"{iso(now + _mcp_horizon())}."
                )
        elif prefer_best_hours:
            scores, why = _best_hours(db, caller, connection, tz, zone)
            if scores:
                slots = _ranked(load, start_at, count, gap, cap, zone, scores)
                body["ranked_by"] = "best_hours"
                slots.sort(key=lambda pair: pair[0])
                if len(slots) < count:
                    body["note"] = (
                        f"Only {len(slots)} free slot(s) fall in the best hours of "
                        f"the next {RANK_HORIZON_DAYS} days."
                    )
            else:
                body["note"] = why
        if not slots and saved is None:
            slots = [(slot, None) for slot in _soonest(load, start_at, count, gap, cap)]
        slots = _within_horizon(slots, now, count, body, rest=caller.transport == "rest")
        body["slots"] = [
            {
                "at": iso(slot),
                "at_local": slot.astimezone(zone).isoformat(),
                **({"best_hour": hour} if hour is not None else {}),
            }
            for slot, hour in slots
        ]
        return body
    finally:
        db.close()


def _mcp_horizon():
    from app.services.publish.schedule import MCP_HORIZON

    return MCP_HORIZON


def _saved_slots(db, connection, start_at: datetime, now: datetime, count: int) -> Optional[list[datetime]]:
    """The next free instants of the account's SAVED weekly slots
    (``connection_publish_prefs.slots``, ``publish/queue.py``), or None when it
    has none saved (its defaults are the computed search below)."""
    from app.services.publish.queue import SOURCE_USER, SlotQueue, account_slots

    found = account_slots(db, connection)
    if found.source != SOURCE_USER:
        return None
    queue = SlotQueue(db, connection, after=start_at, now=now, slots=found, horizon_days=_mcp_horizon().days)
    out: list[datetime] = []
    for _ in range(count):
        at = queue.take_next()
        if at is None:
            break
        out.append(at)
    return out


def _within_horizon(slots: list, now: datetime, count: int, body: dict, *, rest: bool = False) -> list:
    """Drop slots ``schedule_draft`` would refuse (past ``MCP_HORIZON``), saying so.

    An ``after`` near the horizon passes ``_start_at``, but pacing or the
    best-hours search can still push slots past it. A short list gets a note —
    appended to one already there — so the model does not promise ``count``.
    ``rest``: the call came on ``/api/v1``, so the sentence names the route.
    It is chosen here, not by a ``hint_id`` (``api/v1_rest_text``): an id
    replaces the whole note, and this one may be appended to another.
    """
    from app.services.publish.schedule import MCP_HORIZON

    limit = now + MCP_HORIZON
    kept = [pair for pair in slots if pair[0] <= limit]
    if len(kept) < count and len(kept) < len(slots):
        schedule = "POST /api/v1/drafts/{post_id}/schedule" if rest else "schedule_draft"
        short = (
            f"Only {len(kept)} slot(s) fit before {iso(limit)}: {schedule} "
            f"accepts times up to {MCP_HORIZON.days} days ahead."
        )
        body["note"] = f"{body['note']} {short}" if body.get("note") else short
    return kept


def _best_hours(db, caller: McpCaller, connection, tz, zone) -> tuple[dict, Optional[str]]:
    """``(scores, why-not)`` — the user's best local hours, or the reason none.

    Scored by average engagement (likes + replies + reposts + quotes) on every
    platform, so a Bluesky account, which has no view counts, ranks the same
    way; Threads posts before its insights start carry no counts and are left
    out (``x_data/platform_metrics``)."""
    if SCOPE_DATA not in caller.scopes:
        return {}, (
            f"Ranking by best hours needs the '{label(SCOPE_DATA)}' permission, "
            "which this app does not have; slots are soonest first."
        )
    from app.services.x_data import performance, platform_metrics

    period = performance.resolve_period(
        tz, zone, days=RANK_HISTORY_DAYS, since=None, until=None
    )
    scores = performance.hour_scores(
        db, connection.id, period,
        measured_from=platform_metrics.measured_since(connection.platform),
    )
    if not scores:
        return {}, (
            f"Too few posts with counts in the last {RANK_HISTORY_DAYS} days to "
            f"rank hours (an hour needs {performance.MIN_BUCKET}+); slots are "
            "soonest first."
        )
    return scores, None


def queue_slots(caller: McpCaller, connection_id: Optional[UUID], count: int, after: Optional[datetime]) -> dict:
    """``get_posting_slots(queue=true)``: the account's next free QUEUE slots,
    in the order ``schedule_draft(scheduled_at="next_slot")`` and REST's
    ``POST /posts`` ``mode: queue`` take them (``services/publish/queue``,
    inside the 30-day window an agent may schedule in). (B5 qa: answering the
    soonest pace-clean minutes for a queue disagreed with where a queued post
    landed.)"""
    from app.database import SessionLocal
    from app.services.publish.queue import SlotQueue, account_slots

    db = SessionLocal()
    try:
        scoped, _ids, _handles = read_scope_connections(db, caller, connection_id, publish_platforms())
        connection = scoped[0]
        found = account_slots(db, connection)
        if not found.enabled:
            return {**_slots_off(db, connection, found.tz), "source": found.source,
                    "weekly": [slot.as_dict() for slot in found.slots]}
        queue = SlotQueue(db, connection, after=after, slots=found, horizon_days=_mcp_horizon().days)
        upcoming = []
        while len(upcoming) < count and (at := queue.take_next()) is not None:
            upcoming.append(at)
        return {
            "connection_id": str(connection.id),
            "tz": found.tz,
            "source": found.source,
            "weekly": [slot.as_dict() for slot in found.slots],
            "slots": [{"at": iso(at), "at_local": at.astimezone(found.zone).isoformat()} for at in upcoming],
        }
    finally:
        db.close()


__all__ = ["posting_slots", "queue_slots"]
