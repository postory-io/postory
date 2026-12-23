"""``GET /api/analytics/overview``: the ``/analytics`` page's read.

* X: totals and change from ``performance.summarize``, top posts, hours,
  formats, the follower window and the observed growth from the day rows;
* Bluesky: every view number is null, never 0;
* no history yet: ``history_since`` null and empty series, no error;
* a previous period before the held history: change null, never a fake change;
* a foreign account is 404; a period the page has not is 422.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.metric_day import AccountMetricDay, PostMetricDay
from app.models.x_import import XImportedPost
from app.schemas.analytics import AnalyticsDays
from tests.factories import auth_headers, make_bluesky_connection, make_user, make_x_connection

pytestmark = pytest.mark.db

NOW = datetime.now(timezone.utc)
TODAY = NOW.date()
URL = "/api/analytics/overview"


def _on_day(days_ago: int) -> datetime:
    """An hour before now, days_ago days back — but never before that UTC day starts: the periods are calendar
    days, and in the first hour of a day "an hour before" fell on the day before (open CI, 00:20 UTC 12-19)."""
    start = datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time(), timezone.utc)
    return max(NOW - timedelta(days=days_ago, hours=1), start)


def _archived(db, conn, pid, days_ago, **counts):
    db.add(XImportedPost(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        text=f"post {pid}", posted_at=_on_day(days_ago),
        permalink=f"https://example.com/{pid}", **counts,
    ))
    db.flush()


def _day(db, conn, pid, days_ago, *, views=None, likes=0):
    day = TODAY - timedelta(days=days_ago)
    db.add(PostMetricDay(
        user_id=conn.user_id, social_connection_id=conn.id, stream="posts",
        platform_post_id=pid, day=day, likes=likes, replies=0, reposts=0, quotes=0,
        views=views, observed_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc),
    ))
    db.flush()


def _followers(db, conn, days_ago, count):
    day = TODAY - timedelta(days=days_ago)
    db.add(AccountMetricDay(
        user_id=conn.user_id, social_connection_id=conn.id, day=day, followers_count=count,
        observed_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc),
    ))
    db.flush()


def _seed(db, conn, *, views: bool):
    for i, (pid, likes) in enumerate((("p1", 9), ("p2", 3), ("p3", 1), ("p4", 5))):
        _archived(db, conn, pid, 2 + i, likes=likes, views=(100 * likes) if views else 0)
    _archived(db, conn, "old", 10, likes=2, views=20 if views else 0)  # the period before
    _day(db, conn, "p1", 3, views=300 if views else None, likes=4)
    _day(db, conn, "p1", 1, views=900 if views else None, likes=9)
    _followers(db, conn, 20, 50)
    _followers(db, conn, 1, 58)


def test_x_overview(client, db):
    user = make_user(db)
    conn = make_x_connection(db, user)
    _seed(db, conn, views=True)

    res = client.get(URL, params={"connection_id": str(conn.id), "days": 7},
                     headers=auth_headers(user))

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["platform"] == "x" and body["views_available"] is True and body["days"] == 7
    assert body["totals"]["items"] == 4 and body["totals"]["engagement"] == 18
    assert body["totals"]["views"] == 1800
    assert body["previous"]["totals"]["items"] == 1
    # One post before is no baseline ("+300%"): no change.
    assert body["previous"]["change_pct"] == dict.fromkeys(
        ("items", "views", "engagement", "engagement_rate")
    )
    assert [p["id"] for p in body["top_posts"]] == ["p1", "p4", "p2"]
    assert body["formats"][0]["media_type"] == "TEXT" and body["formats"][0]["items"] == 4
    assert sum(h["items"] for h in body["by_hour"]) == 4
    assert body["account"]["start"] == 50 and body["account"]["end"] == 58
    assert body["account"]["change"] == 8
    assert body["observed"]["gained"] == {"views": 600, "engagement": 5}
    assert body["history_since"] == (TODAY - timedelta(days=3)).isoformat()
    # The 7-day period opens before the first reading: said, not hidden.
    assert body["history_incomplete"] is True


def test_bluesky_overview_has_null_views(client, db):
    user = make_user(db)
    conn = make_bluesky_connection(db, user)
    _seed(db, conn, views=False)

    res = client.get(URL, params={"connection_id": str(conn.id), "days": 7},
                     headers=auth_headers(user))

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["views_available"] is False
    assert body["totals"]["views"] is None and body["totals"]["engagement"] == 18
    assert body["averages"]["views"] is None
    assert body["averages"]["engagement_rate_pct"] is None
    assert body["previous"]["change_pct"]["views"] is None
    assert all(p["views"] is None for p in body["top_posts"])
    assert all(h["avg_views"] is None for h in body["by_hour"])
    assert body["observed"]["gained"]["views"] is None
    assert body["observed"]["gained"]["engagement"] == 5
    assert all(d["views"] is None for d in body["observed"]["daily"])


def test_overview_compares_once_the_previous_period_holds_three_posts(client, db):
    """``performance.MIN_BASELINE_ITEMS``: 3 posts before is a baseline, 2 is not."""
    from app.services.x_data.performance import MIN_BASELINE_ITEMS

    user = make_user(db)
    conn = make_x_connection(db, user)
    _seed(db, conn, views=True)
    for n in range(MIN_BASELINE_ITEMS - 2):
        _archived(db, conn, f"old-{n}", 9, likes=2, views=20)
    params = {"connection_id": str(conn.id), "days": 7}

    thin = client.get(URL, params=params, headers=auth_headers(user)).json()["previous"]
    assert thin["totals"]["items"] == MIN_BASELINE_ITEMS - 1
    assert thin["change_pct"]["items"] is None

    _archived(db, conn, "old-last", 11, likes=2, views=20)
    body = client.get(URL, params=params, headers=auth_headers(user)).json()["previous"]
    assert body["totals"]["items"] == MIN_BASELINE_ITEMS
    assert body["change_pct"]["items"] == round(100.0 * (4 - MIN_BASELINE_ITEMS) / MIN_BASELINE_ITEMS, 1)


def test_overview_nulls_the_change_when_the_previous_period_is_not_held(client, db):
    """A partial archive (more than a connect page, no full import) held from
    10 days ago: the 7-day period before this one starts 14 days ago, so it is
    no baseline — change_pct null (``x_data/history_coverage``), totals kept."""
    user = make_user(db)
    conn = make_x_connection(db, user)
    for i in range(22):  # past the 20-post connect page: a partial stream
        _archived(db, conn, f"n{i}", 2 + (i % 5), likes=1, views=10)
    _archived(db, conn, "held-start", 10, likes=1, views=10)

    res = client.get(URL, params={"connection_id": str(conn.id), "days": 7},
                     headers=auth_headers(user))

    assert res.status_code == 200, res.text
    previous = res.json()["previous"]
    assert previous["change_pct"] == {
        "items": None, "views": None, "engagement": None, "engagement_rate": None,
    }
    assert previous["totals"]["items"] == 1


def test_overview_before_any_history(client, db):
    user = make_user(db)
    conn = make_x_connection(db, user)

    res = client.get(URL, params={"connection_id": str(conn.id)}, headers=auth_headers(user))

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["days"] == 30
    assert body["history_since"] is None and body["history_incomplete"] is True
    assert body["observed"]["daily"] == [] and body["observed"]["days_with_data"] == 0
    assert body["account"] == {
        "history_since": None, "start": None, "end": None, "end_date": None, "change": None, "daily": [],
    }
    assert body["top_posts"] == [] and body["daily"] == [] and body["totals"]["items"] == 0


def test_overview_refuses_a_foreign_account_and_another_period(client, db):
    owner = make_user(db)
    conn = make_x_connection(db, owner)
    stranger = make_user(db)

    foreign = client.get(URL, params={"connection_id": str(conn.id)},
                         headers=auth_headers(stranger))
    assert foreign.status_code == 404
    odd = client.get(URL, params={"connection_id": str(conn.id), "days": 8},
                     headers=auth_headers(owner))
    assert odd.status_code == 422


@pytest.mark.parametrize("days", list(AnalyticsDays))
def test_every_period_the_page_offers_is_answered(client, db, days):
    user = make_user(db)
    conn = make_x_connection(db, user)
    _seed(db, conn, views=True)
    res = client.get(URL, params={"connection_id": str(conn.id), "days": int(days)}, headers=auth_headers(user))
    assert res.status_code == 200, res.text
    assert res.json()["days"] == int(days)


def test_one_day_is_today_so_far_or_the_whole_of_yesterday(client, db):
    """``day=`` on every plan, over ``days``; today is compared with yesterday by the same hour."""
    user = make_user(db)
    conn = make_x_connection(db, user)
    _archived(db, conn, "now", 0, likes=1, views=100)
    for n in range(2):
        _archived(db, conn, f"y{n}", 1, likes=5, views=200)
    bodies = {}
    for day in ("today", "yesterday"):
        res = client.get(URL, params={"connection_id": str(conn.id), "day": day, "days": 365}, headers=auth_headers(user))
        assert res.status_code == 200, res.text
        bodies[day] = res.json()
        assert (bodies[day]["days"], bodies[day]["day"]) == (1, day)
    assert [bodies[d]["totals"]["items"] for d in ("today", "yesterday")] == [1, 2]
    assert [bodies[d]["period"]["since"][:10] for d in ("today", "yesterday")] == [
        TODAY.isoformat(), (TODAY - timedelta(days=1)).isoformat()]
    assert client.get(URL, params={"connection_id": str(conn.id), "days": 730}, headers=auth_headers(user)).status_code == 422
    assert client.get(URL, params={"connection_id": str(conn.id), "day": "monday"}, headers=auth_headers(user)).status_code == 422


@pytest.mark.parametrize("hour", [0, 9, 23])
def test_today_is_compared_with_yesterday_by_the_same_hour(hour):
    from zoneinfo import ZoneInfo

    from app.services.x_data import performance

    zone = ZoneInfo("Europe/Warsaw")
    now = datetime(2026, 12, 22, hour, 30, tzinfo=zone)
    today = performance.resolve_period("Europe/Warsaw", zone, days=1, since=None, until=None, now=now)
    assert (today.since, today.until) == (now.replace(hour=0, minute=0), now)
    assert (today.previous.since, today.previous.until) == (
        now.replace(day=21, hour=0, minute=0), now.replace(day=21))
    whole = performance.resolve_period("Europe/Warsaw", zone, days=None, since="2026-12-21", until="2026-12-21", now=now)
    assert (whole.previous.since, whole.previous.until) == (
        now.replace(day=20, hour=0, minute=0), now.replace(day=21, hour=0, minute=0))


@pytest.mark.parametrize("readings, days, end, change, read", [
    # Nothing read inside the week: the last known count, and no change.
    ([(20, 57), (10, 57)], 7, 57, None, 10),
    # One reading ever: a count, not a period without a change.
    ([(1, 57)], 7, 57, None, 1),
    ([(10, 57), (1, 57)], 7, 57, 0, 1),
    ([(3, 57), (1, 60)], 7, 60, 3, 1),
])
def test_a_follower_change_needs_two_readings(client, db, readings, days, end, change, read):
    user = make_user(db)
    conn = make_x_connection(db, user)
    for days_ago, count in readings:
        _followers(db, conn, days_ago, count)

    account = client.get(URL, params={"connection_id": str(conn.id), "days": days},
                         headers=auth_headers(user)).json()["account"]

    assert (account["end"], account["change"]) == (end, change)
    assert account["end_date"] == (TODAY - timedelta(days=read)).isoformat()
