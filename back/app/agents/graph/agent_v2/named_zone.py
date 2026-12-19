"""A time the user gave in a zone they named ("December 22 at 15:00 UTC", "9am New York time").

The model read it converted to the chat's own zone, and ``schedule_hour.hour_named`` then found no 16 in "15:00 UTC" and
asked the time again. So the action holds the zone beside the time: ``at`` as they said it and ``at_zone`` (an IANA name or
an offset). The adapters pass the time on with its offset (:func:`zoned`), and every later reader
takes it as an instant: the hour check sees the hour they said, the calendar the instant. No zone: the chat's own, as before.
"""

from __future__ import annotations

import re
import zoneinfo
from datetime import datetime, timezone, tzinfo
from typing import Any, Optional

_OFFSET = re.compile(r"(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?", re.IGNORECASE)


def zone_of(name: Any) -> Optional[tzinfo]:
    """The zone ``name`` is — an IANA name or an offset ("+02:00", "U"); None for neither."""
    text = str(name or "").strip()
    if text.upper() in ("UTC", "GMT", "Z"):
        return timezone.utc
    if (found := _OFFSET.fullmatch(text)) is not None:
        sign, hours, minutes = found.groups()
        try:
            return datetime.fromisoformat(f"2000-01-01T00:00{sign}{int(hours):02d}:{minutes or '00'}").tzinfo
        except ValueError:
            return None
    if not text or text.lower().startswith("etc/"):  # Etc/GMT+5 is U: an offset says it plainly
        return None
    try:
        return zoneinfo.ZoneInfo(text)
    except (KeyError, ValueError, OSError, zoneinfo.ZoneInfoNotFoundError):
        return None


def zone_label(name: Any) -> str:
    """How a reply names the zone: "UTC", "UTC+2", "U:30", "New York" (an IANA name's city)."""
    text = str(name or "").strip()
    if text.upper() in ("UTC", "GMT", "Z"):
        return "GMT" if text.upper() == "GMT" else "UTC"
    if (found := _OFFSET.fullmatch(text)) is not None:
        sign, hours, minutes = found.groups()
        return f"UTC{sign}{int(hours)}" + (f":{minutes}" if minutes and minutes != "00" else "")
    return text.rsplit("/", 1)[-1].replace("_", " ")


def zoned(at: str, zone_name: Any) -> str:
    """``at`` ('YYYY-MM-DDTHH:MM', as said in the zone) with its offset there; itself with no zone, or unreadable.
    A wall time the zone skips (02:30 on the night clocks go forward) is no time: "" (code asks the time again); one
    it has twice (the night they go back) is the first of them."""
    zone = zone_of(zone_name)
    try:
        said = datetime.fromisoformat(at) if zone is not None else None
        if said is None or said.tzinfo is not None:
            return at
        aware = said.replace(tzinfo=zone, fold=0)
        if aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != said:
            return ""
        return aware.isoformat()
    except (TypeError, ValueError, OverflowError):  # a year the calendar cannot hold: left as it is
        return at


def errors(n: int, holder: Any, prefix: str = "") -> list[dict]:
    """``unknown_zone`` when ``holder``'s zone (a place's or a schedule's) is none."""
    from app.agents.graph.agent_v2.validate import error

    if not holder.at_zone.strip() or zone_of(holder.at_zone) is not None:
        return []
    return [error(n, f"{prefix}at_zone", "unknown_zone")]


__all__ = ["errors", "zone_label", "zone_of", "zoned"]
