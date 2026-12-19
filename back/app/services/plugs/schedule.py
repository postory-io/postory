"""When an Auto-plug run reads the likes next — pure arithmetic over its times.

The first check is 5 minutes after the delivery went out; each later one waits
half of the time elapsed since then, at least 5 minutes and at most 6 hours, so
a fresh post is read often and an old one rarely. No check is placed past the
deadline, and one lands exactly on it: at the deadline the run either reached
the threshold or did not. A read that failed at the deadline is tried again
every ``RETRY_GAP`` for ``GRACE`` more before the run settles.
"""

from __future__ import annotations

from datetime import datetime, timedelta

FIRST_CHECK = timedelta(minutes=5)
MIN_GAP = timedelta(minutes=5)
MAX_GAP = timedelta(hours=6)
#: After a failed read at or past the deadline: how often, and for how long more.
RETRY_GAP = timedelta(minutes=5)
GRACE = timedelta(hours=1)
#: Before a retried action (an explicit 429, a connection never made).
ACTION_RETRY_GAP = timedelta(minutes=2)
#: Attempts per action, the first included.
MAX_ACTION_ATTEMPTS = 3


def first_check_at(started_at: datetime, deadline_at: datetime) -> datetime:
    """The run's first check: 5 minutes in, or the deadline if it comes first."""
    return min(started_at + FIRST_CHECK, deadline_at)


def next_check_at(started_at: datetime, deadline_at: datetime, now: datetime) -> datetime | None:
    """The check after one made at ``now``; None when ``now`` is the deadline or past it."""
    if now >= deadline_at:
        return None
    gap = min(max((now - started_at) / 2, MIN_GAP), MAX_GAP)
    return min(now + gap, deadline_at)


def retry_after_failed_read(deadline_at: datetime, now: datetime) -> datetime | None:
    """A failed read at or past the deadline: the next try, None once the grace is spent."""
    if now >= deadline_at + GRACE:
        return None
    return now + RETRY_GAP
