"""Free posting slots on one account's pace — the search its callers share.

MCP ``get_posting_slots`` (``mcp/slots_ops.py``), the queue (``queue.py``) and
the agent's scheduling (``schedule_queue.py``) ask the same question: *when may
this account take its next post?* The answer is built on
the pace itself (``pacing.py``), not a copy of its rules: each slot is what
``pacing.earliest`` returns for the post lane, and a found slot joins the load
as a counted :class:`pacing.Instant` before the next search, so a slot passes
the 10-minute gap and the 30-per-24-hours cap against every delivery already
queued, scheduled or sent, and against the slots before it.

**No text is searched.** ``pacing._conflict`` runs the duplicate-text rule only
when the candidate has text, and a slot has none, so ``""`` goes in.

The MCP-only parts — the ``after`` argument, the permission check, the notes a
model reads — stay in ``slots_ops``; this module has no caller identity.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from app.services.publish import pacing

#: How far ahead the best-hours search looks.
RANK_HORIZON_DAYS = 7
#: History the best hours are measured over.
RANK_HISTORY_DAYS = 90
#: How far past a slot the loader fetches rows in one query.
_LOAD_AHEAD = timedelta(days=3)
#: Past ``MCP_MIN_LEAD``: the lead is checked again when a schedule call runs,
#: a moment after this answer, so a slot exactly at the lead would be refused.
LEAD_MARGIN = timedelta(minutes=1)


def ceil_minute(value: datetime) -> datetime:
    floor = value.replace(second=0, microsecond=0)
    return floor if floor == value else floor + timedelta(minutes=1)


def earliest_start(now: datetime) -> datetime:
    """The first instant a slot may take: ``MCP_MIN_LEAD`` plus a margin."""
    from app.services.publish.schedule import MCP_MIN_LEAD

    return ceil_minute(now + MCP_MIN_LEAD) + LEAD_MARGIN


class Loader:
    """``account_delivery_instants`` behind a cache: one query per widening.

    ``pacing.earliest`` asks for rows up to a moving ``end``; every call here
    starts from the same ``start``, so a wider window is the only reason to go
    back to the database. The found slots ride along as ``extra``.
    """

    def __init__(self, db, connection_id, start: datetime) -> None:
        self.db, self.connection_id, self.start = db, connection_id, start
        self.end: Optional[datetime] = None
        self.rows: list = []
        self.extra: list = []

    def __call__(self, end: datetime) -> list:
        if self.end is None or end > self.end:
            self.end = end + _LOAD_AHEAD
            self.rows = pacing.account_delivery_instants(
                self.db, self.connection_id, self.start, self.end
            )
        return self.rows + self.extra


def slot_at(load: Loader, at: datetime, gap, cap) -> datetime:
    _first, slot, _rows = pacing.earliest(load, at, "", gap, cap, counts=pacing.is_post)
    return slot


def take(load: Loader, slot: datetime) -> None:
    load.extra.append(pacing.Instant(slot, None, "", False))


def soonest(load: Loader, after: datetime, count: int, gap, cap) -> list[datetime]:
    slots, at = [], after
    for _ in range(count):
        slot = slot_at(load, at, gap, cap)
        slots.append(slot)
        take(load, slot)
        at = slot
    return slots


def ranked(
    load: Loader, after: datetime, count: int, gap, cap, zone, scores: dict[int, float]
) -> list[tuple[datetime, int]]:
    """Free slots inside the best local hours, best hour first, then soonest.

    Each candidate is the top of a scored local hour in the next
    :data:`RANK_HORIZON_DAYS`; it counts when the pace lets a post in before
    that hour ends.
    """
    local_now = after.astimezone(zone)
    candidates = []
    for day in range(RANK_HORIZON_DAYS + 1):
        base = (local_now + timedelta(days=day)).replace(minute=0, second=0, microsecond=0)
        for hour in scores:
            start = base.replace(hour=hour).astimezone(timezone.utc)
            if start + timedelta(hours=1) <= after:
                continue
            candidates.append((-scores[hour], start, hour))
    candidates.sort()
    picked: list[tuple[datetime, int]] = []
    for _score, start, hour in candidates:
        if len(picked) >= count:
            break
        at = max(start, after)
        slot = slot_at(load, at, gap, cap)
        if slot < start + timedelta(hours=1):
            picked.append((slot, hour))
            take(load, slot)
    return picked


__all__ = [
    "LEAD_MARGIN",
    "Loader",
    "RANK_HISTORY_DAYS",
    "RANK_HORIZON_DAYS",
    "ceil_minute",
    "earliest_start",
    "ranked",
    "slot_at",
    "soonest",
    "take",
]
