"""Validate optional browser timezone hints shared by account summaries."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

def validated_tz(tz: str | None) -> str | None:
    if not tz or len(tz) > 64:
        return None
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return None
    return tz
