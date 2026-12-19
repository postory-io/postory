"""Posting slots and the queue: "put this post in the account's next free slot".

**Slots** are one account's weekly posting times — ``[{"weekday": 0..6,
"time": "HH:MM"}]`` (Monday = 0), stored in ``connection_publish_prefs.slots``
and read in the **user's calendar timezone** (``calendar_timezone.user_zone``),
the clock the calendar and the slot editor show. An account with no saved slots
has default ones, derived and never written (:func:`default_slots`):

* its best hours — two a day (:data:`SEED_HOURS`), spaced: the best-scoring
  local hour of the last ``posting_slots.RANK_HISTORY_DAYS`` days
  (``performance.hour_scores``, the scorer behind MCP ``get_posting_slots``),
  then the best-scoring one at least :data:`SEED_SPACING_HOURS` from it, else the
  :data:`FALLBACK_TIMES` hour farthest from it — never 08:00 + 09:00; on every
  weekday, at the top of the hour;
* else, too little history to score an hour: :data:`FALLBACK_TIMES` every day.

So the defaults follow the account's history as it grows, until the user saves
their own; saving an empty list returns to them.

**Slots off** (``connection_publish_prefs.slots_enabled`` false):
the account has no queue. :class:`SlotQueue` (so :func:`next_slot` and
:func:`next_slots`) raises :class:`SlotsOff` for it, :func:`free_between` finds
nothing, and :func:`require_slots_on` refuses a set of accounts as a whole before
anything is written; each surface maps :class:`SlotsOff` to its ``slots_off``
refusal. The saved slots stay; only a caller that DATES a draft (a Plan
placement, no delivery) walks them anyway (``SlotQueue(..., dating=True)``).

**The queue** (:class:`SlotQueue`, :func:`next_slot`) walks the slot instants
from ``posting_slots.earliest_start(now)`` and takes the first one the pace lets
in AT that instant — ``posting_slots.slot_at(load, slot, gap, cap) == slot``,
the same search ``get_posting_slots`` runs over ``pacing.earliest``. A slot is
therefore skipped when a delivery already queued, scheduled or sent sits within
the minimum gap of it, or when it would pass the daily cap; a slot it takes joins
the load (``posting_slots.take``) before the next search, so N posts placed in
one go land in N consecutive free slots, and a queued post is pace-clean by
construction. ``taken`` adds deliveries not in the database yet (the earlier
items of one batch).

Nothing here knows the caller: the MCP's lead and horizon, the web's lock, and
the answer shapes stay with them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Iterable, Iterator, Optional, Sequence

from app.services.publish import pacing, posting_slots

#: The ``when`` value that asks for the account's next free slot instead of a
#: time (web schedule entries, the delivery plan, MCP ``schedule_draft`` and
#: ``bulk_deliveries``). A fixed parameter value, never read out of free text.
NEXT_SLOT = "next_slot"

#: How far ahead :func:`next_slot` looks before it answers "no free slot".
HORIZON_DAYS = 60
#: Best hours a default schedule takes, every day.
SEED_HOURS = 2
#: The least distance between the two default hours (on the 24-hour clock).
SEED_SPACING_HOURS = 4
#: The default schedule when the history scores no hour: two spaced posts a day.
FALLBACK_TIMES = ("09:00", "17:00")
#: The refusal code every surface answers a next-slot request on a slots-off account with.
SLOTS_OFF = "slots_off"
#: Most slots one account may save: ten a day.
MAX_SLOTS = 70

#: Where an account's slots come from.
SOURCE_USER = "user"
SOURCE_BEST_HOURS = "best_hours"
SOURCE_DEFAULT = "default"

_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


@dataclass(frozen=True, order=True)
class Slot:
    """One weekly posting time: ``weekday`` 0 (Monday) .. 6, ``time`` HH:MM."""

    weekday: int
    time: str

    @property
    def clock(self) -> time:
        hour, minute = self.time.split(":")
        return time(int(hour), int(minute))

    def as_dict(self) -> dict:
        return {"weekday": self.weekday, "time": self.time}


@dataclass(frozen=True)
class AccountSlots:
    """An account's slots as the queue reads them."""

    slots: list[Slot]
    #: :data:`SOURCE_USER`, :data:`SOURCE_BEST_HOURS` or :data:`SOURCE_DEFAULT`.
    source: str
    #: The calendar timezone the times are in.
    tz: str
    zone: object
    #: False: the user turned the account's slots off — no queue (module docstring).
    enabled: bool = True


class SlotsOff(Exception):
    """A next-slot request on accounts whose posting slots are off.

    ``connections`` are the slots-off accounts (``SocialConnection`` rows); each
    surface answers its ``slots_off`` refusal naming them (:func:`handles`).
    """

    code = SLOTS_OFF

    def __init__(self, connections: Sequence) -> None:
        self.connections = list(connections)
        super().__init__(f"Posting slots are off for {', '.join(handles(self.connections))}.")


def handles(connections: Sequence) -> list[str]:
    """``@handle`` of each account (its display name, else its id, when it has none)."""
    out = []
    for c in connections:
        name = getattr(c, "platform_username", None)
        out.append(f"@{name}" if name else str(getattr(c, "platform_display_name", None) or c.id))
    return out


class SlotsInvalid(ValueError):
    """A slot list that cannot be saved; ``message`` says which item and why."""


def parse_slots(raw: Iterable) -> list[Slot]:
    """Validated, de-duplicated and sorted slots, or :class:`SlotsInvalid`."""
    out: set[Slot] = set()
    for index, item in enumerate(raw or []):
        weekday = item.get("weekday") if isinstance(item, dict) else getattr(item, "weekday", None)
        clock = item.get("time") if isinstance(item, dict) else getattr(item, "time", None)
        if not isinstance(weekday, int) or isinstance(weekday, bool) or not 0 <= weekday <= 6:
            raise SlotsInvalid(f"slots[{index}].weekday must be 0 (Monday) to 6 (Sunday).")
        if not isinstance(clock, str) or not _TIME.match(clock):
            raise SlotsInvalid(f"slots[{index}].time must be HH:MM, 00:00 to 23:59.")
        out.add(Slot(weekday, clock))
    if len(out) > MAX_SLOTS:
        raise SlotsInvalid(f"An account holds at most {MAX_SLOTS} slots.")
    return sorted(out)


def _stored(raw) -> list[Slot]:
    """Saved slots, leniently: an item the editor could not have written is dropped."""
    slots = []
    for item in raw or []:
        try:
            slots.extend(parse_slots([item]))
        except SlotsInvalid:
            continue
    return sorted(set(slots))


def every_day(times: Iterable[str]) -> list[Slot]:
    clocks = set(times)
    return sorted(Slot(day, clock) for day in range(7) for clock in clocks)


def default_slots(db, connection, tz: str, zone) -> tuple[list[Slot], str]:
    """``(slots, source)`` for an account with none saved (module docstring)."""
    from app.services.x_data import performance, platform_metrics

    period = performance.resolve_period(
        tz, zone, days=posting_slots.RANK_HISTORY_DAYS, since=None, until=None
    )
    scores = performance.hour_scores(
        db, connection.id, period,
        measured_from=platform_metrics.measured_since(connection.platform),
    )
    best = [h for h in sorted(scores, key=lambda h: (-scores[h], h)) if scores[h] > 0]
    if best:
        return every_day(f"{h:02d}:00" for h in spaced_hours(best)), SOURCE_BEST_HOURS
    return every_day(FALLBACK_TIMES), SOURCE_DEFAULT


def _hours_apart(a: int, b: int) -> int:
    gap = abs(a - b) % 24
    return min(gap, 24 - gap)


def spaced_hours(ranked: Sequence[int]) -> list[int]:
    """The two default hours from ``ranked`` (best first): the top one, then the
    best at least :data:`SEED_SPACING_HOURS` from it, else the
    :data:`FALLBACK_TIMES` hour farthest from it."""
    top = ranked[0]
    partner = next((h for h in ranked[1:] if _hours_apart(h, top) >= SEED_SPACING_HOURS), None)
    if partner is None:
        fallback = [int(t.split(":")[0]) for t in FALLBACK_TIMES]
        partner = max(fallback, key=lambda h: _hours_apart(h, top))
    return sorted({top, partner})[:SEED_HOURS]


def user_zone_for(db, connection) -> tuple[str, object]:
    """The account owner's calendar timezone ``(name, ZoneInfo)``."""
    from app.models.user import User
    from app.services.calendar_timezone import user_zone

    return user_zone(db.get(User, connection.user_id))


def account_slots(db, connection, *, prefs=None) -> AccountSlots:
    """The account's saved slots, else its defaults."""
    from app.services.post_plan import load_prefs

    tz, zone = user_zone_for(db, connection)
    if prefs is None:
        prefs = load_prefs(db, connection.id)
    enabled = getattr(prefs, "slots_enabled", True) is not False
    saved = _stored(getattr(prefs, "slots", None))
    if saved:
        return AccountSlots(saved, SOURCE_USER, tz, zone, enabled)
    slots, source = default_slots(db, connection, tz, zone)
    return AccountSlots(slots, source, tz, zone, enabled)


def slots_off_ids(db, connection_ids: Iterable) -> set:
    """The ids among ``connection_ids`` whose posting slots are off (one query;
    an account with no prefs row is on)."""
    from app.models.connection_publish_prefs import ConnectionPublishPrefs

    ids = [cid for cid in dict.fromkeys(connection_ids) if cid is not None]
    if not ids:
        return set()
    rows = (
        db.query(ConnectionPublishPrefs.connection_id)
        .filter(
            ConnectionPublishPrefs.connection_id.in_(ids),
            ConnectionPublishPrefs.slots_enabled.is_(False),
        )
        .all()
    )
    return {row[0] for row in rows}


def require_slots_on(db, connections: Sequence) -> None:
    """Raise :class:`SlotsOff` naming every account of ``connections`` whose
    slots are off — the whole request refused before anything is written."""
    off = slots_off_ids(db, [c.id for c in connections])
    if off:
        raise SlotsOff([c for c in connections if c.id in off])


def slot_instants(slots: Sequence[Slot], zone, start: datetime, days: int) -> Iterator[datetime]:
    """Every slot instant (UTC) from ``start`` for ``days`` local days, in order.

    A local time a DST change skips resolves as ``zoneinfo`` places it (fold 0);
    the walk keeps time order and never repeats an instant.
    """
    by_day: dict[int, list[time]] = {}
    for slot in slots:
        by_day.setdefault(slot.weekday, []).append(slot.clock)
    for clocks in by_day.values():
        clocks.sort()
    first_day = start.astimezone(zone).date()
    last: Optional[datetime] = None
    for offset in range(days + 1):
        day = first_day + timedelta(days=offset)
        for clock in by_day.get(day.weekday(), []):
            at = datetime.combine(day, clock, tzinfo=zone).astimezone(timezone.utc)
            if at < start or (last is not None and at <= last):
                continue
            last = at
            yield at


class SlotQueue:
    """The free slots of one account, taken one by one (module docstring).

    ``after``: no slot before it (never before ``earliest_start(now)``).
    ``taken``: deliveries not in the database that must count — datetimes or
    ``pacing.Instant`` (a reply instant keeps its own lane).
    """

    def __init__(
        self,
        db,
        connection,
        *,
        after: Optional[datetime] = None,
        taken: Sequence = (),
        now: Optional[datetime] = None,
        horizon_days: int = HORIZON_DAYS,
        slots: Optional[AccountSlots] = None,
        dating: bool = False,
    ) -> None:
        self.slots = slots or account_slots(db, connection)
        if not self.slots.enabled and not dating:
            raise SlotsOff([connection])
        now = now or datetime.now(timezone.utc)
        start = posting_slots.earliest_start(now)
        if after is not None:
            after = after if after.tzinfo else after.replace(tzinfo=timezone.utc)
            start = max(start, posting_slots.ceil_minute(after))
        self.gap, self.cap = pacing.min_gap(), pacing.daily_cap()
        self.load = posting_slots.Loader(db, connection.id, start - pacing.DAY)
        for item in taken:
            if isinstance(item, pacing.Instant):
                self.load.extra.append(item)
            else:
                posting_slots.take(self.load, item)
        self._walk = slot_instants(self.slots.slots, self.slots.zone, start, horizon_days)

    def take_next(self) -> Optional[datetime]:
        """The next free slot, now counted as taken — or None in the horizon."""
        for at in self._walk:
            if posting_slots.slot_at(self.load, at, self.gap, self.cap) == at:
                posting_slots.take(self.load, at)
                return at
        return None


def free_between(
    db,
    connection,
    start: datetime,
    end: datetime,
    *,
    now: Optional[datetime] = None,
    slots: Optional[AccountSlots] = None,
) -> list[datetime]:
    """The account's slots in ``[start, end)`` a post could take now (UTC).

    Each one is judged alone, as ``take_next`` judges a slot — the pace's
    minimum gap and daily cap against the account's deliveries — but none is
    taken: the calendar's Day draws every slot the next post could land on.
    Never one before ``earliest_start(now)``; none on a slots-off account.
    """
    now = now or datetime.now(timezone.utc)
    begin = max(start, posting_slots.earliest_start(now))
    if begin >= end:
        return []
    found = slots or account_slots(db, connection)
    if not found.enabled:
        return []
    gap, cap = pacing.min_gap(), pacing.daily_cap()
    load = posting_slots.Loader(db, connection.id, begin - pacing.DAY)
    out = []
    for at in slot_instants(found.slots, found.zone, begin, (end - begin).days + 1):
        if at >= end:
            break
        if posting_slots.slot_at(load, at, gap, cap) == at:
            out.append(at)
    return out


def next_slot(
    db,
    connection,
    *,
    after: Optional[datetime] = None,
    taken: Sequence = (),
    now: Optional[datetime] = None,
    horizon_days: int = HORIZON_DAYS,
) -> Optional[datetime]:
    """The account's next free slot (UTC), or None in ``horizon_days``;
    :class:`SlotsOff` when its slots are off."""
    return SlotQueue(
        db, connection, after=after, taken=taken, now=now, horizon_days=horizon_days
    ).take_next()


def next_slots(
    db,
    connection,
    count: int,
    *,
    after: Optional[datetime] = None,
    taken: Sequence = (),
    now: Optional[datetime] = None,
) -> list[datetime]:
    """Up to ``count`` consecutive free slots — where N posts placed now land."""
    queue = SlotQueue(db, connection, after=after, taken=taken, now=now)
    out = []
    for _ in range(count):
        at = queue.take_next()
        if at is None:
            break
        out.append(at)
    return out


__all__ = [
    "AccountSlots",
    "FALLBACK_TIMES",
    "HORIZON_DAYS",
    "MAX_SLOTS",
    "NEXT_SLOT",
    "SEED_HOURS",
    "SEED_SPACING_HOURS",
    "SLOTS_OFF",
    "SOURCE_BEST_HOURS",
    "SOURCE_DEFAULT",
    "SOURCE_USER",
    "Slot",
    "SlotQueue",
    "SlotsInvalid",
    "SlotsOff",
    "account_slots",
    "default_slots",
    "every_day",
    "free_between",
    "handles",
    "next_slot",
    "next_slots",
    "parse_slots",
    "require_slots_on",
    "slot_instants",
    "slots_off_ids",
    "spaced_hours",
]
