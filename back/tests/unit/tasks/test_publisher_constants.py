"""The publisher's numbers have to agree with each other.

No DB, no Celery — one arithmetic invariant that nothing else in the codebase
enforces and that only shows up in production as a double-post.
"""

from __future__ import annotations

from app.tasks.publisher.constants import (
    MAX_RETRIES,
    PUBLISH_HARD_TIME_LIMIT,
    RETRY_DELAYS,
    SCHEDULED_MAX_RETRIES,
    SCHEDULED_RETRY_DELAYS,
)
from app.tasks.publisher.reaper import STUCK_PUBLISH_TASK_SECONDS


def test_the_reaper_cutoff_clears_one_retry_backoff_plus_one_execution():
    """``attempt_started_at`` is re-stamped at the start of every execution, so
    the longest legitimate gap between two stamps is one backoff plus one
    hard-time-limited run. A cutoff below that reaps a delivery that is still
    coming back — and a reaped row with live ``platform_post_ids`` reads as "not
    published" to the duplicate guard, which invites exactly the double-post the
    reaper exists to prevent.
    """
    longest_gap = max(RETRY_DELAYS) + PUBLISH_HARD_TIME_LIMIT
    assert STUCK_PUBLISH_TASK_SECONDS > longest_gap, (
        f"cutoff {STUCK_PUBLISH_TASK_SECONDS}s does not clear the longest gap "
        f"between two attempts ({longest_gap}s): a retrying delivery gets reaped"
    )


def test_the_retry_ladder_matches_the_retry_budget():
    """One delay per retry — a shorter ladder would make the last retry reuse a
    delay and quietly change the schedule the cutoff above is derived from."""
    assert len(RETRY_DELAYS) == MAX_RETRIES


def test_a_scheduled_post_rides_out_a_platform_outage_of_most_of_an_hour():
    """X answered 503 on media upload for longer than six
    minutes; a scheduled post nobody is watching waits it out (about 51 min of
    retries) instead of failing at its slot. Each wait stays under Redis's 1 h
    visibility timeout, past which a waiting ETA task can be delivered twice."""
    assert len(SCHEDULED_RETRY_DELAYS) == SCHEDULED_MAX_RETRIES
    assert sum(SCHEDULED_RETRY_DELAYS) >= 45 * 60
    assert max(SCHEDULED_RETRY_DELAYS) < 3600
    assert SCHEDULED_RETRY_DELAYS == sorted(SCHEDULED_RETRY_DELAYS)


def test_the_scheduled_task_allows_every_retry_the_ladder_plans():
    from app.tasks.publisher.scheduled import publish_scheduled_post

    assert publish_scheduled_post.max_retries == SCHEDULED_MAX_RETRIES
