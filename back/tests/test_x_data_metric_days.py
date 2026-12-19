"""Daily metric history (``x_data/metric_days.py``): one writer, every write site.

* a landed refresh writes one ``post_metric_days`` row per archive row it read,
  on the run's observation day;
* every writer of a connection's follower count — X's profile fetch (on an
  existing and on a brand-new connection), Threads' and Bluesky's profile
  analysis — writes the account's day row;
* a second observation the same day leaves one row with the latest values; an
  older one only fills gaps; None never overwrites a stored count;
* Bluesky has no views (NULL, not 0); a Threads post from before Meta's
  insights start and a placeholder carry no counts and get no row.

Harness: ``tests/support/x_data_walk.py`` (the refresh walk) and the analysis
fakes of ``tests/integration/tasks/test_connector_background_analysis.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.metric_day import AccountMetricDay, PostMetricDay
from app.models.social_connection import SocialConnection
from app.models.x_import import XImportedPost, XImportRun
from app.services.x_data import execute, metric_days, runs
from app.services.x_data.pages import Page, WalkResult
from tests.factories import make_bluesky_connection, make_threads_connection, make_user
from tests.integration.tasks.test_connector_background_analysis import (
    _patch_bluesky,
    _patch_threads,
)
from tests.support.x_data_walk import (  # noqa: F401 — `ctx` is a fixture
    ctx,
    install_pages,
    posts_only,
    tweet,
)

pytestmark = pytest.mark.db

NOW = datetime.now(timezone.utc)


def _post_days(db, connection_id) -> dict:
    db.expire_all()
    rows = db.query(PostMetricDay).filter_by(social_connection_id=connection_id).all()
    return {(r.stream, r.platform_post_id): r for r in rows}


def _account_days(db, connection_id) -> list:
    db.expire_all()
    return (
        db.query(AccountMetricDay).filter_by(social_connection_id=connection_id)
        .order_by(AccountMetricDay.day).all()
    )


def _stored(db, connection, post_id, *, run=None, posted_at=None, provisional=False, **counts):
    row = XImportedPost(
        user_id=connection.user_id,
        social_connection_id=connection.id,
        platform_post_id=post_id,
        text="stored",
        posted_at=posted_at or NOW - timedelta(days=2),
        permalink=f"https://example.com/{post_id}",
        provisional=provisional,
        import_run_id=run.id if run else None,
        **counts,
    )
    db.add(row)
    db.flush()
    return row


def _restamp(db, connection, run, **counts):
    """A later run re-reading the connection's rows: new counts, its stamp."""
    db.query(XImportedPost).filter_by(social_connection_id=connection.id).update(
        {"import_run_id": run.id, **counts}
    )


def _done_run(db, connection, started_at=NOW):
    """A refresh that already landed, observed at ``started_at``."""
    run = XImportRun(
        id=uuid.uuid4(), user_id=connection.user_id, social_connection_id=connection.id,
        kind="refresh", trigger="user", status="completed", progress_pct=100,
        requested_posts=0, requested_replies=0, requested_received_replies=0,
        credit_budget=Decimal(0), credits_charged=Decimal(0),
        created_at=started_at, started_at=started_at, completed_at=started_at,
        result_json={"streams": ["posts"]},
    )
    db.add(run)
    db.flush()
    return run


# --------------------------------------------------------------------------- #
# Post days
# --------------------------------------------------------------------------- #
async def test_a_refresh_run_writes_a_day_row_for_each_post_it_read(
    db, monkeypatch, ctx, posts_only
):
    user, connection = ctx
    _stored(db, connection, "m1", likes=1, views=10)
    _stored(db, connection, "o1", posted_at=NOW - timedelta(days=30), likes=3, views=30)
    install_pages(monkeypatch, {"posts": [
        Page(index=0, items=[
            tweet("n1", "new", timestamp=(NOW - timedelta(hours=3)).isoformat(), likes=2),
            tweet("m1", "x", timestamp=(NOW - timedelta(days=2)).isoformat(), likes=50, views=900),
        ], ids={"n1", "m1"}, next_cursor=None),
        WalkResult(pages=1, stop_reason="no_cursor"),
    ]})
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    days = _post_days(db, connection.id)
    assert set(days) == {("posts", "m1"), ("posts", "n1")}  # o1 was not on the page
    m1 = days[("posts", "m1")]
    assert (m1.likes, m1.views) == (50, 900)
    assert m1.day == run.started_at.astimezone(timezone.utc).date()
    assert m1.observed_at == run.started_at
    assert m1.user_id == user.id
    assert metric_days.history_since(db, connection.id) == m1.day


def _scan_tweet(tweet_id, **kw):
    return tweet(tweet_id, timestamp=(NOW - timedelta(days=1)).isoformat(), **kw)


def test_bluesky_views_are_null_and_never_overwrite(db):
    user = make_user(db)
    connection = make_bluesky_connection(db, user)
    # Both runs on one UTC day, as the test means (in a day's first half hour NOW - 30 min was the day before).
    early = _done_run(db, connection, max(NOW - timedelta(minutes=30),
                                          datetime.combine(NOW.date(), datetime.min.time(), timezone.utc)))
    _stored(db, connection, "b1", run=early, likes=2, views=0)
    # A row a reader wrote with a real count must survive Bluesky's "no views".
    assert metric_days.snapshot_run(db, early.id) == 1
    db.query(PostMetricDay).filter_by(social_connection_id=connection.id).update({"views": 5})
    later = _done_run(db, connection, NOW)
    _restamp(db, connection, later, likes=6)

    metric_days.snapshot_run(db, later.id)

    row = _post_days(db, connection.id)[("posts", "b1")]
    assert (row.likes, row.views) == (6, 5)


def test_threads_pre_insights_posts_and_placeholders_get_no_row(db):
    user = make_user(db)
    connection = make_threads_connection(db, user)
    run = _done_run(db, connection)
    _stored(db, connection, "t1", run=run, likes=1, views=11)
    _stored(db, connection, "old", run=run, posted_at=datetime(2024, 1, 1, tzinfo=timezone.utc))
    _stored(db, connection, "draft", run=run, provisional=True)

    assert metric_days.snapshot_run(db, run.id) == 1
    assert set(_post_days(db, connection.id)) == {("posts", "t1")}
    assert _post_days(db, connection.id)[("posts", "t1")].views == 11


def test_an_older_observation_only_fills_gaps(db):
    user = make_user(db)
    connection = make_threads_connection(db, user)
    late = _done_run(db, connection, NOW)
    _stored(db, connection, "t1", run=late, likes=9, views=90)
    metric_days.snapshot_run(db, late.id)
    early = _done_run(db, connection, NOW - timedelta(minutes=5))
    _restamp(db, connection, early, likes=1)

    metric_days.snapshot_run(db, early.id)

    row = _post_days(db, connection.id)[("posts", "t1")]
    assert (row.likes, row.observed_at) == (9, late.started_at)


# --------------------------------------------------------------------------- #
# Account days
# --------------------------------------------------------------------------- #
def test_same_day_followers_keep_one_row_latest_wins_none_never_overwrites(db):
    user = make_user(db)
    connection = make_threads_connection(db, user)
    t0 = NOW.replace(hour=12, minute=0, second=0, microsecond=0)

    metric_days.record_followers(connection, 100, t0, following=50)
    metric_days.record_followers(connection, None, t0 + timedelta(hours=1), following=60)
    metric_days.record_followers(connection, 90, t0 - timedelta(hours=1))  # older read

    (row,) = _account_days(db, connection.id)
    assert (row.followers_count, row.following_count) == (100, 60)
    assert row.observed_at == t0 + timedelta(hours=1)
    assert connection.followers_count == 90  # the setter still set what it read
    metric_days.record_followers(connection, None, t0)  # nothing read: no write
    assert len(_account_days(db, connection.id)) == 1
    assert metric_days.history_since(db, [connection.id], account=True) == t0.date()


def test_x_profile_fetch_writes_the_day_row(db, ctx):
    from app.services.x_connector_auth import _apply_x_profile_metrics

    _, connection = ctx
    _apply_x_profile_metrics(connection, {"public_metrics": {
        "followers_count": 321, "following_count": 12, "tweet_count": 40,
    }})

    (row,) = _account_days(db, connection.id)
    assert (row.followers_count, row.following_count, row.posts_count) == (321, 12, 40)
    assert connection.followers_count == 321


def test_a_new_x_connection_gets_its_day_row_with_its_insert(db):
    from app.services.x_connector_auth import _apply_x_profile_metrics

    user = make_user(db)
    connection = SocialConnection(
        user_id=user.id, platform="x", platform_user_id="new-x-1", access_token="tok",
    )
    _apply_x_profile_metrics(connection, {"public_metrics": {"followers_count": 7}})
    db.add(connection)
    db.flush()

    (row,) = _account_days(db, connection.id)
    assert (row.followers_count, row.user_id) == (7, user.id)


async def test_threads_profile_analysis_writes_the_day_row(db, monkeypatch):
    import app.services.connectors as connectors

    user = make_user(db)
    _patch_threads(monkeypatch, followers=777)
    conn = make_threads_connection(
        db, user, processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    (row,) = _account_days(db, conn.id)
    assert row.followers_count == 777


async def test_bluesky_profile_analysis_writes_the_day_row(db, monkeypatch):
    import app.services.bluesky.analysis as analysis

    user = make_user(db)
    _patch_bluesky(monkeypatch, posts=[], profile={
        "handle": "me.bsky.social", "followersCount": 55, "followsCount": 5, "postsCount": 9,
    })
    conn = make_bluesky_connection(
        db, user, processing_status="processing", processing_stage="fetching_posts",
    )

    await analysis.run_bluesky_background_analysis(user.id, conn.id)

    (row,) = _account_days(db, conn.id)
    assert (row.followers_count, row.following_count, row.posts_count) == (55, 5, 9)


async def test_bluesky_connect_writes_the_day_row_new_and_reconnect(db, monkeypatch):
    from fastapi import BackgroundTasks

    import app.services.bluesky.analysis as analysis

    user = make_user(db)
    profile = {"followersCount": 40, "followsCount": 4, "postsCount": 8}

    async def _exchange(*_a, **_kw):
        return {
            "did": "did:plc:metricdays", "handle": "me.bsky.social",
            "access_token": "a", "refresh_token": "r", "expires_in": 3600,
            "pds_url": "https://pds.example", "authserver_iss": "https://auth.example",
            "dpop_private_jwk": "{}", "dpop_authserver_nonce": "n",
        }

    async def _profile(_actor):
        return dict(profile)

    monkeypatch.setattr(analysis, "exchange_bluesky_token", _exchange)
    monkeypatch.setattr(analysis, "fetch_bluesky_profile", _profile)

    conn = await analysis.connect_bluesky(db, user.id, "code", "state", None, BackgroundTasks())
    (row,) = _account_days(db, conn.id)
    assert (row.followers_count, row.following_count, row.posts_count) == (40, 4, 8)

    profile["followersCount"] = 41
    again = await analysis.connect_bluesky(db, user.id, "code", "state", None, BackgroundTasks())
    assert again.id == conn.id
    (row,) = _account_days(db, conn.id)
    assert row.followers_count == 41
