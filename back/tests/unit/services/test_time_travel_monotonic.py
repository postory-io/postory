"""Time-travel: monotonic clocks under a frozen wall clock.

Latency metrics and polling loops all over the app measure elapsed time with ``time.monotonic()``:
``publisher.py``/``agent.py`` stamp ``duration_ms``, and ``bluesky/publish.py:176`` polls ``while time.monotonic() < deadline``.

The §93.7 spec was written against the belief that "freezegun does not patch ``time.monotonic``".
That is NOT true of this repo's pin (**freezegun 1.5.5**): inside a plain ``freeze()`` block
``time.monotonic`` is frozen to a **constant**. The consequences a test author must know:

  * a duration measured entirely inside a frozen block is ``0`` — deterministic, but wrong;
  * a ``while time.monotonic() < deadline`` loop **never terminates** under a bare freeze, because
    the clock never advances past the deadline.

``tests/support/time.fake_monotonic`` is the remedy: it patches ``time.monotonic`` with a
hand-advanced clock so the wall clock can stay frozen at one instant while a measured duration moves
exactly as the test dictates. This file is that helper's contract, and the executable record of the
freezegun behaviour the spec got wrong.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from tests.support.time import NOW, fake_monotonic, freeze

UTC = timezone.utc


# --------------------------------------------------------------------------- #
# What freezegun actually does to monotonic in this repo.
# --------------------------------------------------------------------------- #
def test_freezegun_freezes_monotonic_to_a_constant():
    # Correcting the spec: under a bare freeze, monotonic does not advance at all,
    # so `elapsed = monotonic() - started` inside a frozen block is 0. Any test
    # asserting a realistic duration under freeze() alone is asserting against 0.
    with freeze(NOW):
        first = time.monotonic()
        second = time.monotonic()
    assert first == second


def test_bare_freeze_would_hang_a_monotonic_deadline_loop():
    # Documents the sharp edge without actually hanging: the deadline condition
    # NEVER flips under a frozen monotonic, so a real `while monotonic() < deadline`
    # (bluesky/publish.py) would spin forever. We assert the condition stays true
    # across repeated reads rather than looping on it.
    with freeze(NOW):
        deadline = time.monotonic() + 5.0
        assert time.monotonic() < deadline
        assert time.monotonic() < deadline  # still true — the clock is stuck


# --------------------------------------------------------------------------- #
# fake_monotonic — the remedy.
# --------------------------------------------------------------------------- #
def test_fake_monotonic_advances_independently_of_the_frozen_wall_clock():
    with freeze(NOW), fake_monotonic(100.0) as clock:
        before = time.monotonic()
        wall_before = datetime.now(timezone.utc)
        clock.advance(2.5)
        after = time.monotonic()
        wall_after = datetime.now(timezone.utc)

    assert (before, after) == (100.0, 102.5)      # monotonic moved exactly 2.5s
    assert wall_before == wall_after == NOW        # the wall clock never budged


def test_fake_monotonic_makes_a_measured_duration_deterministic():
    # Mirrors the production pattern `started = monotonic(); ...; ms = int((now-started)*1000)`.
    # With fake_monotonic the duration is whatever the test advances — here 1.5s.
    with freeze(NOW), fake_monotonic() as clock:
        started = time.monotonic()
        clock.advance(1.5)
        elapsed_ms = int((time.monotonic() - started) * 1000)
    assert elapsed_ms == 1500


def test_fake_monotonic_unblocks_a_deadline_poll_loop():
    # The bluesky-style poll terminates once monotonic crosses the deadline. The
    # iteration guard is a safety net; the assertion is that it stops on its own
    # after exactly the advances needed to reach a 5s deadline.
    with freeze(NOW), fake_monotonic(0.0) as clock:
        deadline = time.monotonic() + 5.0
        iterations = 0
        while time.monotonic() < deadline and iterations < 1000:
            clock.advance(1.0)
            iterations += 1
        assert time.monotonic() >= deadline
        assert iterations == 5


def test_fake_monotonic_set_and_restore():
    # `.set()` jumps the clock absolutely; on exit the patch is removed so the
    # module attribute is no longer our stand-in (freezegun's fake / the real
    # clock takes over again).
    with freeze(NOW), fake_monotonic() as clock:
        clock.set(42.0)
        assert time.monotonic() == 42.0
    # Outside the context the clock object is gone.
    assert not isinstance(time.monotonic, type(clock))
    assert callable(time.monotonic)
