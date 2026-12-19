"""When an account's counts were last re-read (``x_data/metrics_window.py``).

* a refresh that walked its posts stamps ``posts`` with its ``completed_at``
  (the stamp ignored every refresh);
* a refresh that read no page, or did not land, stamps nothing;
* a run from before still counts through its covered window marker —
  the only stamp the user's own ``replies`` can have, since no refresh walks
  them.

Harness: ``tests/support/x_data_walk.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.x_import import XImportRun
from app.services.x_data import execute, metrics_window
from app.services.x_data.pages import Page, WalkResult
from tests.support.x_data_walk import (  # noqa: F401 — `ctx`, `posts_only` are fixtures
    ctx,
    install_pages,
    posts_only,
    refresh_run,
    tweet,
)

pytestmark = pytest.mark.db


def _run(db, connection, *, minutes_ago, kind="refresh", status="completed", result=None):
    at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    row = XImportRun(
        user_id=connection.user_id, social_connection_id=connection.id,
        requested_posts=0, requested_replies=0, kind=kind, trigger="user",
        status=status, created_at=at, started_at=at, completed_at=at,
        credit_budget=1, credits_charged=1, result_json=result or {},
    )
    db.add(row)
    db.flush()
    return row


def _stamp(db, connection, stream):
    return metrics_window.refreshed_at(db, [connection.id], stream)


async def test_a_landed_refresh_stamps_the_posts_counts(db, monkeypatch, ctx, posts_only):
    user, connection = ctx
    now = datetime.now(timezone.utc)
    legacy = _run(db, connection, minutes_ago=600, kind="import", result={
        "replies": {"pages": 1, "window": {"size": 50, "refreshed": 3, "covered": True}},
    })
    install_pages(monkeypatch, {"posts": [
        Page(index=0, items=[tweet("n1", timestamp=(now - timedelta(hours=3)).isoformat())],
             ids={"n1"}, next_cursor=None),
        WalkResult(pages=1, stop_reason="no_cursor"),
    ]})
    run = refresh_run(db, connection, user)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed" and run.result_json["posts"]["pages"] == 1
    assert _stamp(db, connection, "posts") == run.completed_at
    # No refresh walks the user's own replies: theirs stays the old pass's.
    assert _stamp(db, connection, "replies") == legacy.completed_at


def test_a_refresh_that_read_no_page_or_did_not_land_stamps_nothing(db, ctx):
    _user, connection = ctx
    _run(db, connection, minutes_ago=5, result={"profile": "fresh"})  # TikTok's profile-only
    _run(db, connection, minutes_ago=4, result={"posts": {"pages": 0, "status": "failed"}})
    _run(db, connection, minutes_ago=3, status="failed", result={"posts": {"pages": 2}})
    _run(db, connection, minutes_ago=2, status="cancelled", result={"posts": {"pages": 2}})
    _run(db, connection, minutes_ago=1, kind="voice", result={"posts": {"pages": 1}})
    assert _stamp(db, connection, "posts") is None
    assert _stamp(db, connection, "replies") is None
    assert metrics_window.refreshed_at(db, [], "posts") is None


def test_the_newest_of_a_refresh_and_an_old_covered_pass_wins(db, ctx):
    _user, connection = ctx
    refresh = _run(db, connection, minutes_ago=30, status="partial", result={
        "posts": {"pages": 3, "status": "partial", "stop_reason": "at_capacity"},
    })
    _run(db, connection, minutes_ago=900, kind="import", result={
        "posts": {"pages": 2, "window": {"size": 200, "refreshed": 9, "covered": True}},
    })
    _run(db, connection, minutes_ago=10, kind="import", result={
        "posts": {"pages": 1, "window": {"size": 200, "refreshed": 1, "covered": False}},
    })
    assert _stamp(db, connection, "posts") == refresh.completed_at


def test_refreshed_counts_reads_the_markers_only():
    result = {
        "streams": ["posts", "replies"],
        "posts": {"new": 0, "window": {"size": 200, "refreshed": 37, "covered": True}},
        "replies": {"new": 2, "window": {"size": 50, "refreshed": 0, "covered": False}},
    }
    assert metrics_window.refreshed_counts(result) == {"posts": 37}
    assert metrics_window.refreshed_counts(None) == {}
