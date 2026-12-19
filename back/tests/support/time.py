"""The one frozen clock the whole suite shares.

The app calls ``datetime.now(timezone.utc)`` inline in hundreds of places, so time is faked
with ``freezegun`` rather than an injected clock. Import ``NOW`` instead of inventing a local
instant: assertions that compare against a per-test ``datetime.now()`` are tautologies, and two
tests that disagree about "now" cannot share fixtures.

**``freeze()`` must wrap the ARRANGE step, not just the ACT step.** Every factory in
``tests/factories`` stamps ``created_at``/``updated_at`` from ``datetime.now(timezone.utc)`` when
the caller does not pass one. Build the row outside the frozen block and it gets a real
wall-clock timestamp, while the code under test sees ``NOW`` — the row silently lands minutes in
the past (or future), and cutoff/window/dedup assertions pass or fail for the wrong reason::

    # WRONG — post.created_at is real wall-clock time, the reaper cutoff is NOW
    post = make_post(db, user)
    with freeze():
        reap_stale_publish_tasks()

    # RIGHT — one clock for arrange and act
    with freeze():
        post = make_post(db, user)
        reap_stale_publish_tasks()

Offsets relative to the canonical instant read as ``NOW - timedelta(minutes=11)`` and can be
passed explicitly to a factory; freezing a *different* instant is ``freeze(NOW + delta)``, which
is also how a second frozen block simulates the passage of time without sleeping.

Caveat on ``time.monotonic`` — freezegun **1.5.5** (this repo's pin) DOES patch
``time.monotonic`` / ``time.perf_counter``: inside a plain ``freeze()`` they return a
**constant**, so a duration measured entirely within a frozen block is ``0`` — not real wall
time, and not flaky, but wrong. Worse, a *polling* loop written as ``deadline =
time.monotonic() + N; while time.monotonic() < deadline: ...`` (``bluesky/publish.py:176``)
never terminates under a frozen clock, because ``monotonic`` never advances past the deadline.
Use :func:`fake_monotonic` to drive an independently-controllable monotonic clock while the wall
clock stays frozen at one instant — the two are then decoupled, which is exactly what a latency
or timeout assertion needs.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import Iterator
from unittest import mock

import freezegun

__all__ = [
    "NOW",
    "freeze",
    "fake_monotonic",
    "MonotonicClock",
    "TZ_MATRIX",
    "KYIV",
    "KYIV_SPRING_FORWARD",
    "KYIV_FALL_BACK",
]

# One canonical instant. Wednesday, mid-morning UTC: exercises weekday logic
# without sitting on a boundary, and is far from DST transitions.
NOW: datetime = datetime(2026, 7, 15, 10, 30, 0, tzinfo=timezone.utc)


def freeze(at: datetime = NOW) -> freezegun.api._freeze_time:
    """Freeze the clock at ``at``. Usable as a context manager or a decorator."""
    return freezegun.freeze_time(at)


# --------------------------------------------------------------------------- #
# Monotonic clock — decoupled from the frozen wall clock.
# --------------------------------------------------------------------------- #
class MonotonicClock:
    """A hand-advanced stand-in for ``time.monotonic``.

    Callable (so ``time.monotonic()`` returns the current value) with an
    ``advance(seconds)`` to simulate elapsed time. Independent of ``freeze()``:
    the wall clock can sit frozen at one instant while a measured duration moves
    exactly as the test dictates.
    """

    def __init__(self, start: float = 1000.0) -> None:
        self._t = float(start)

    def __call__(self) -> float:
        return self._t

    def advance(self, seconds: float) -> float:
        self._t += float(seconds)
        return self._t

    def set(self, value: float) -> float:
        self._t = float(value)
        return self._t


@contextmanager
def fake_monotonic(start: float = 1000.0) -> Iterator[MonotonicClock]:
    """Patch ``time.monotonic`` with a controllable clock for the duration.

    Every production call site uses ``import time; time.monotonic()`` (never
    ``from time import monotonic``), so patching the attribute on the ``time``
    module reaches all of them. Enter this **inside** a ``freeze()`` block: the
    patch is applied last and therefore wins over freezegun's own monotonic
    fake, and is cleanly restored to it on exit.
    """
    clock = MonotonicClock(start)
    with mock.patch("time.monotonic", clock):
        yield clock


# --------------------------------------------------------------------------- #
# Timezone matrix — the offsets that break naive "today" math.
# --------------------------------------------------------------------------- #
# Each entry stresses a different failure mode of UTC-only date logic:
#   Pacific/Kiritimati  +14:00      the earliest calendar date on Earth
#   Pacific/Niue        -11:00      the latest — a full day behind Kiritimati
#   Asia/Kathmandu      +05:45      a sub-hour offset that trips minute-granular math
#   Australia/Lord_Howe +10:30/+11  a 30-MINUTE DST shift (not the usual hour)
#   UTC                  +00:00      the control
TZ_MATRIX: tuple[str, ...] = (
    "UTC",
    "Pacific/Kiritimati",
    "Pacific/Niue",
    "Asia/Kathmandu",
    "Australia/Lord_Howe",
)

# Europe/Kyiv DST transitions in 2026 (verified against zoneinfo):
#   spring-forward 2026-03-29: 03:00 -> 04:00, so local 03:00-03:59 never exists
#   fall-back      2026-10-25: 04:00 -> 03:00, so local 03:00-03:59 happens twice
KYIV = "Europe/Kyiv"
KYIV_SPRING_FORWARD: date = date(2026, 3, 29)
KYIV_FALL_BACK: date = date(2026, 10, 25)
