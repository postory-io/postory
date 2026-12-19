"""Pure timezone/format helpers behind the reminder-overdue nudge.

The notification body renders ``scheduled_at`` (stored UTC) in the user's persisted
calendar timezone, so the local *date* can differ from the UTC date and the offset
changes across a DST transition. Those are the parts the user actually reads. Driven
with ``SimpleNamespace`` and fixed instants — no DB, no clock. Covers §03 U46–U52.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.tasks.reminder_notifications import _format_when, _user_tz, reminder_cta


# ─── _user_tz ────────────────────────────────────────────────────────────────


def test_user_tz_none_user_falls_back_to_utc():
    assert _user_tz(None) == "UTC"


@pytest.mark.parametrize("prefs", [None, {}, "garbage", {"tz": None}])
def test_user_tz_bad_prefs_fall_back_to_utc(prefs):
    """A missing / malformed / non-dict ``calendar_preferences`` must never raise —
    it silently reads as UTC so the scan keeps nudging."""
    assert _user_tz(SimpleNamespace(calendar_preferences=prefs)) == "UTC"


def test_user_tz_reads_persisted_zone():
    assert (
        _user_tz(SimpleNamespace(calendar_preferences={"tz": "Europe/Kyiv"}))
        == "Europe/Kyiv"
    )


# ─── _format_when ────────────────────────────────────────────────────────────


def test_format_when_rolls_the_date_forward_across_the_dateline():
    """23:30 UTC is 08:30 the *next* day in Tokyo (UTC+9): the local date must
    advance, not just the time-of-day."""
    at = datetime(2026, 1, 15, 23, 30, tzinfo=timezone.utc)
    assert _format_when(at, "Asia/Tokyo") == "Jan 16 at 08:30"


def test_format_when_invalid_zone_falls_back_to_utc():
    """An unknown zone must not blow up the scan — it renders in UTC instead."""
    at = datetime(2026, 1, 15, 23, 30, tzinfo=timezone.utc)
    assert _format_when(at, "Mars/Olympus") == "Jan 15 at 23:30"


def test_format_when_applies_dst_offset_per_instant():
    """US spring-forward is 2026-03-08 07:00 UTC. Two instants one hour apart
    straddle it, so New York renders one at EST (-5) and one at EDT (-4)."""
    after = datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc)
    before = datetime(2026, 3, 8, 6, 30, tzinfo=timezone.utc)
    assert _format_when(after, "America/New_York") == "Mar 8 at 03:30"
    assert _format_when(before, "America/New_York") == "Mar 8 at 01:30"


# ─── reminder_cta ────────────────────────────────────────────────────────────
#
# The nudge used to open a bare "/calendar", which restores the user's remembered
# view — so a reminder that went overdue on an earlier day was simply not on
# screen and they had to page back with no hint where to. The calendar already
# accepts ?date=; the deep link has to name the row's LOCAL day, because that is
# the day the calendar draws it on.


def test_reminder_cta_uses_the_local_day_not_the_utc_one():
    """23:30 UTC is already the next day in Tokyo."""
    at = datetime(2026, 1, 15, 23, 30, tzinfo=timezone.utc)
    assert reminder_cta(at, "Asia/Tokyo") == "/calendar?date=2026-01-16"
    assert reminder_cta(at, "UTC") == "/calendar?date=2026-01-15"


def test_reminder_cta_falls_back_to_utc_on_a_bad_zone():
    at = datetime(2026, 1, 15, 23, 30, tzinfo=timezone.utc)
    assert reminder_cta(at, "Mars/Olympus") == "/calendar?date=2026-01-15"


def test_reminder_cta_is_accepted_by_the_telegram_path_validator():
    """A stored cta the validator rejects silently falls back to the per-type
    default, i.e. straight back to the bug."""
    from app.tasks.telegram_send import _stored_cta_path

    at = datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc)
    path = reminder_cta(at, "UTC")
    assert _stored_cta_path(path) == path
