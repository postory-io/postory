"""The user's own clock: the timezone saved on their profile.

The browser sends its IANA zone with ``GET /api/auth/me`` and
``services/calendar_scope.remember_user_tz`` stores it on
``user.calendar_preferences["tz"]``. Anything that answers "when, for this
user" without a browser in the loop — a lifecycle email's send window, the MCP
server's weekdays and hours, a reminder's local time — reads it back here,
falling back to UTC.

``resolve_tz`` validates an IANA name.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FALLBACK_TZ = "UTC"


def user_tz(user) -> str:
    """The user's saved calendar timezone name, falling back to UTC.

    Not validated: a caller doing date math wants :func:`user_zone`.
    """
    prefs = getattr(user, "calendar_preferences", None) or {}
    tz = prefs.get("tz") if isinstance(prefs, dict) else None
    return tz or FALLBACK_TZ


def saved_tz(user) -> str | None:
    """The zone saved on the user's profile when it is one this runtime knows, else None — for a
    caller with a zone of its own to keep when none is saved (a chat's ``_timezone``)."""
    prefs = getattr(user, "calendar_preferences", None) or {}
    name = prefs.get("tz") if isinstance(prefs, dict) else None
    if not name or not isinstance(name, str):
        return None
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return None
    return name


def user_zone(user) -> tuple[str, ZoneInfo]:
    """``(name, ZoneInfo)`` for the user's clock — UTC when the saved name is
    missing or no longer a zone this runtime knows."""
    name = user_tz(user)
    try:
        return name, ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return FALLBACK_TZ, ZoneInfo(FALLBACK_TZ)


def resolve_tz(tz: str) -> ZoneInfo:
    """Validate and resolve an IANA tz name; raise ValueError on bad input."""
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as e:
        raise ValueError(f"invalid tz: {tz}") from e


__all__ = [
    "FALLBACK_TZ",
    "resolve_tz",
    "user_tz",
    "user_zone",
]
