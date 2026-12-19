"""The user's own clock in an answer.

Every time an answer carries is UTC (``common.iso``), and a user who says
"Monday 10:00" means their own clock. ``timezone`` (``get_me``,
``list_accounts``) names that clock — the zone the web app saved for them
(``services/calendar_timezone``) — and :func:`with_local_times` puts
``scheduled_at_local`` (the same instant at the user's offset) beside every
``scheduled_at`` of an answer (``delivered_at_local`` beside a published row's
``delivered_at``), so the model can say "Mon 10:00" without
converting, and a delivery listing reads in the user's week.

Only the label changes: ``scheduled_at`` stays the UTC instant every tool
takes back. An input with no offset is the user's own clock wherever a post is
planned (``scheduled_at``, ``event_date``, the calendar's and the drafts' date
filters; :func:`zone_for`): a sheet, Make and Zapier send
"2026-12-20 09:00", and read as UTC it went out hours off.

A card draws every time on the same clock: its payload carries the
zone and :func:`region_of` its country, so the card's 12- or 24-hour form is
that country's (Warsaw → 24-hour), not the chat app's language default.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.services.calendar_timezone import user_zone

#: An answer's UTC key -> the key of its local twin.
LOCAL_KEYS = {"scheduled_at": "scheduled_at_local", "delivered_at": "delivered_at_local",
              "next_post_at": "next_post_at_local"}


def zone_of(user) -> tuple[str, ZoneInfo]:
    """``(IANA name, ZoneInfo)`` of ``user``'s clock; UTC when none is saved."""
    return user_zone(user)


def _tz_files(name: str) -> list[Path]:
    """``name`` in the ``tzdata`` package's copy of the tz database, then the system's."""
    paths = []
    try:
        import tzdata

        paths.append(Path(tzdata.__file__).parent / "zoneinfo" / name)
    except ImportError:  # pragma: no cover — tzdata is a dependency
        pass
    paths.append(Path("/usr/share/zoneinfo") / name)
    return paths


def _read_first(name: str) -> list[str]:
    for path in _tz_files(name):
        try:
            return path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
    return []


@lru_cache(maxsize=1)
def _zone_countries() -> dict[str, str]:
    """IANA zone -> ISO 3166 country, from the tz database's ``zone.tab``,
    a link name ("Europe/Kiev", which browsers still report) through its
    target (``tzdata.zi``'s ``L`` lines). Empty when neither file is there: a
    card then keeps its locale's clock."""
    out: dict[str, str] = {}
    for line in _read_first("zone.tab"):
        cols = line.split("\t")
        if len(cols) >= 3 and not line.startswith("#"):
            out[cols[2]] = cols[0]
    for line in _read_first("tzdata.zi"):
        cols = line.split()
        if len(cols) == 3 and cols[0] == "L" and cols[1] in out:
            out.setdefault(cols[2], out[cols[1]])
    return out


def region_of(tz_name: Any) -> Optional[str]:
    """The country ``tz_name`` keeps time for ("Europe/Warsaw" -> "PL"), or
    None (UTC, an ``Etc/`` zone, an unknown name)."""
    if not isinstance(tz_name, str) or not tz_name:
        return None
    region = _zone_countries().get(tz_name)
    return region if isinstance(region, str) and len(region) == 2 and region.isalpha() else None


def local_iso(value: Any, zone: ZoneInfo) -> str | None:
    """``value`` (a datetime or an ISO 8601 string) at ``zone``'s offset, or
    ``None`` when it is not an instant."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(zone).isoformat()


def with_local_times(body: Any, zone: ZoneInfo) -> Any:
    """``body`` with each ``scheduled_at`` followed by its local twin, at any
    depth (an item, a delivery, a schedule). Edited in place and returned."""
    if isinstance(body, list):
        for item in body:
            with_local_times(item, zone)
    elif isinstance(body, dict):
        if any(key in body for key in LOCAL_KEYS):
            items = list(body.items())
            body.clear()
            for key, value in items:
                if key in LOCAL_KEYS.values():
                    continue
                body[key] = with_local_times(value, zone)
                if key in LOCAL_KEYS:
                    local = local_iso(value, zone)
                    if local is not None:
                        body[LOCAL_KEYS[key]] = local
        else:
            for value in body.values():
                with_local_times(value, zone)
    return body


def caller_zone(user_id) -> ZoneInfo:
    """The saved clock of the user ``user_id`` (UTC when none): one short read."""
    from app.database import SessionLocal
    from app.models.user import User

    db = SessionLocal()
    try:
        return zone_of(db.get(User, user_id))[1]
    finally:
        db.close()


def _is_naive(value: Any) -> bool:
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).tzinfo is None
    except ValueError:
        return False


async def zone_for(caller, *values: Any) -> Optional[ZoneInfo]:
    """The caller's saved clock when one of ``values`` is a date or time with no
    offset (one short read), else None: nothing to read it for."""
    if not any(_is_naive(value) for value in values):
        return None
    import anyio.to_thread

    return await anyio.to_thread.run_sync(caller_zone, caller.user_id)


async def caller_period(caller, days, since, until) -> tuple[Optional[datetime], Optional[datetime]]:
    """``common.parse_period`` with ``days`` counted on the caller's own clock,
    as ``get_performance_summary`` counts it. The zone
    is read only when ``days`` sets the start."""
    from app.mcp.common import parse_period

    zone = None
    if days is not None and since is None:
        import anyio.to_thread

        zone = await anyio.to_thread.run_sync(caller_zone, caller.user_id)
    return parse_period(days, since, until, zone=zone)


def day_end(day: date, zone: ZoneInfo) -> datetime:
    """The last second of ``day`` on ``zone``'s clock, in UTC: the instant the
    composer's Repeat stores (``ComposerRepeatControl.endOfDayIso``)."""
    # fold=1: where the clock goes back over 23:59:59, the second one ends the day.
    end = datetime.combine(day, time(23, 59, 59, fold=1), tzinfo=zone)
    try:
        return end.astimezone(timezone.utc)
    except OverflowError:  # 9999-12-31 west of UTC ("no end")
        return end.replace(tzinfo=timezone.utc)


async def caller_day_end(caller, value: Optional[str], name: str) -> Optional[datetime]:
    """``common.parse_datetime`` on the caller's saved clock, but a bare date is
    the last moment of that day."""
    from app.mcp.common import is_bare_date, parse_datetime

    zone = await zone_for(caller, value)
    if zone is not None and is_bare_date(value):
        return day_end(date.fromisoformat(value), zone)
    return parse_datetime(value, name, zone)


def localize(body: Any, user) -> Any:
    """:func:`with_local_times` in ``user``'s zone."""
    return with_local_times(body, zone_of(user)[1])


__all__ = [
    "LOCAL_KEYS", "caller_day_end", "caller_period", "caller_zone", "day_end", "local_iso", "localize", "region_of",
    "with_local_times", "zone_of",
]
