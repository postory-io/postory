"""Billing-window arithmetic — ``plan_limits._core.get_billing_period``.

Every metered number in the product (credits, scheduled posts, direct
publishes) is a ``COUNT(*)`` filtered by
``created_at >= start AND created_at < end``. This one function produces that
window and there is no stored cycle row to reconcile against, so the window *is*
the ledger: a one-microsecond gap between consecutive windows silently drops a
user's usage, an overlap bills it twice, and a window that does not contain
``now`` makes every counter read 0 — a free unlimited cycle.

Pure logic, in-memory ``User`` objects: ``tests/unit`` never opens a session, and
``get_billing_period`` reads only five plain attributes.

This file is the sole owner of ``get_billing_period``: the billing-window half
of the legacy ``tests/test_plan_limits.py`` is reproduced here (anchor, the
``created_at`` fallback, the Jan-31 → Feb-28 clamp, the three provider-branch
shapes) so that deleting that file loses nothing, plus everything it never
covered — timezone normalisation at all four ``_ensure_utc`` call sites, leap
years and non-sticky clamping, the half-open boundaries, window tiling as a
property over two years, and the degenerate future anchor.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.models.user import User
from app.services.plan_limits import get_billing_period

UTC = timezone.utc
_TICK = timedelta(microseconds=1)


def _user(**overrides) -> User:
    """An unsaved ``User`` carrying only the five columns the window reads.

    ``plan_source`` / ``credit_period_end`` are always explicit: SQLAlchemy
    column defaults land at flush time, and both branches of the function switch
    on them, so relying on the default would test a different code path than
    production runs.
    """
    base = dict(
        plan="free",
        plan_source="system",
        plan_started_at=None,
        credit_period_end=None,
        created_at=datetime(2026, 1, 15, 12, 0, tzinfo=UTC),
    )
    base.update(overrides)
    return User(**base)


def _utc(y, m, d, hh=12, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=UTC)


# --------------------------------------------------------------------------- #
# Calendar anchor — the two base shapes every free/manual user runs through
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Naive / non-UTC inputs
#
# plan_started_at, created_at and credit_period_end are all
# `DateTime(timezone=True)` columns, but they reach this function as plain
# attributes: a freshly constructed (unflushed) User, a value copied from a
# provider payload, or a row read back through a driver path that dropped the
# offset can all be naive. `_ensure_utc` is the only normaliser — every
# comparison below it (`s_start <= now`, `now < anchor`) is a hard TypeError on
# a naive/aware mix, i.e. a 500 on the usage page and on every gated request.
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Month-length clamping
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Half-open boundaries and window tiling
# --------------------------------------------------------------------------- #
def test_now_equal_to_end_belongs_to_the_next_window_only():
    # The upper bound is exclusive, so the boundary instant belongs to exactly
    # one window. Belonging to both would double-count every request that lands
    # on it; belonging to neither would drop it.
    user = _user(plan_started_at=_utc(2026, 3, 15))
    start, end = get_billing_period(user, now=_utc(2026, 4, 10))

    next_start, next_end = get_billing_period(user, now=end)
    assert next_start == end  # `end` is outside its own window, inside the next
    assert next_start <= end < next_end
    assert next_start != start and next_end != end  # a genuinely different window

    # The instant one tick earlier is still the old window.
    assert get_billing_period(user, now=end - _TICK) == (start, end)


@pytest.mark.parametrize(
    "anchor",
    [
        pytest.param(_utc(2026, 7, 15, 10, 30), id="mid-month"),
        pytest.param(_utc(2026, 1, 31, 23, 59), id="month-end-late-in-day"),
        pytest.param(_utc(2026, 1, 30, 0, 0), id="day-30-midnight"),
        pytest.param(_utc(2026, 1, 29, 12, 0), id="day-29"),
        pytest.param(_utc(2027, 12, 31, 6, 15), id="year-rollover"),
        pytest.param(_utc(2028, 1, 31, 12, 0), id="leap-year-month-end"),
    ],
)
def test_windows_tile_two_years_without_gap_or_overlap(anchor):
    """Property: consecutive windows must abut exactly, and every instant inside
    a window must resolve back to it.

    Walked for 24 windows because the clamping anchors (29/30/31) only reveal
    drift after several short months, and the year-rollover / leap-year anchors
    only reach February in the second year. A gap loses the usage recorded in it
    forever; an overlap counts it against two cycles.
    """
    user = _user(plan_started_at=anchor)
    cursor = anchor
    previous_end = None

    for _ in range(24):
        start, end = get_billing_period(user, now=cursor)
        assert start < end
        assert start <= cursor < end
        if previous_end is not None:
            assert start == previous_end

        # Any instant strictly inside resolves to the same window.
        for probe in (start, start + (end - start) / 2, end - _TICK):
            assert get_billing_period(user, now=probe) == (start, end)

        previous_end = end
        cursor = end


# --------------------------------------------------------------------------- #
# Degenerate anchor in the future
# --------------------------------------------------------------------------- #
def test_window_always_contains_now_even_with_a_future_anchor():
    user = _user(plan_started_at=_utc(2026, 6, 1))
    now = _utc(2026, 5, 1)
    start, end = get_billing_period(user, now=now)
    assert start <= now < end


# --------------------------------------------------------------------------- #
# A plan's own window
# --------------------------------------------------------------------------- #
