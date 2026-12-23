"""Reads over the daily metric history in the MCP.

* ``get_post_stats`` — one post's latest counts and its observed days, named by
  the platform's id/link or by a Postory post id (its delivery); a post sent to
  two accounts asks which; Bluesky has no views; no history is an empty series;
* ``get_performance_summary`` — ``followers`` (start carried from before the
  window, end, change) and ``observed`` (what each reading added, per post).

The writer is ``tests/test_x_data_metric_days.py``; these seed day rows directly.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastmcp.exceptions import ToolError

from app.mcp.errors import McpFailure
from app.mcp.tools_insights import get_performance_summary, get_post_stats
from app.models.metric_day import AccountMetricDay, PostMetricDay
from app.models.x_import import XImportedPost
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

NOW = datetime.now(timezone.utc)
TODAY = NOW.date()


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def account(db, monkeypatch):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="owner")
    as_caller(monkeypatch, db, user)
    return user, conn


def archived(db, conn, *, pid=None, posted_at=None, **counts):
    pid = pid or str(uuid4().int)[:19]
    row = XImportedPost(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        text="a post", posted_at=posted_at or NOW - timedelta(days=6),
        permalink=f"https://x.com/owner/status/{pid}", **counts,
    )
    db.add(row)
    db.flush()
    return row


def day_row(db, conn, pid, days_ago, *, views=None, likes=0, replies=0, reposts=0, quotes=0):
    day = TODAY - timedelta(days=days_ago)
    db.add(PostMetricDay(
        user_id=conn.user_id, social_connection_id=conn.id, stream="posts",
        platform_post_id=pid, day=day, posted_at=NOW - timedelta(days=60),
        likes=likes, replies=replies, reposts=reposts, quotes=quotes, views=views,
        observed_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc),
    ))
    db.flush()


def account_row(db, conn, days_ago, followers):
    day = TODAY - timedelta(days=days_ago)
    db.add(AccountMetricDay(
        user_id=conn.user_id, social_connection_id=conn.id, day=day,
        followers_count=followers, following_count=7,
        observed_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc),
    ))
    db.flush()


# --------------------------------------------------------------------------- #
# get_post_stats
# --------------------------------------------------------------------------- #
async def test_post_stats_give_latest_totals_and_the_days_in_the_window(db, account):
    _user, conn = account
    row = archived(db, conn, views=200, likes=10, replies=4, reposts=3, quotes=3)
    pid = row.platform_post_id
    day_row(db, conn, pid, 40, views=5, likes=1)  # outside days=30, still history
    day_row(db, conn, pid, 3, views=100, likes=6, replies=2)
    day_row(db, conn, pid, 0, views=200, likes=10, replies=4, reposts=3, quotes=3)

    body = await get_post_stats(platform_post_id=row.permalink)

    assert body["platform_post_id"] == pid and body["stream"] == "posts"
    assert body["totals"] == {
        "likes": 10, "reposts": 3, "replies": 4, "quotes": 3, "engagement": 20,
        "views": 200, "engagement_rate_pct": 10.0,
    }
    assert body["metrics_as_of"]
    assert [d["date"] for d in body["daily"]] == [
        (TODAY - timedelta(days=3)).isoformat(), TODAY.isoformat(),
    ]
    assert body["daily"][0] == {
        "date": (TODAY - timedelta(days=3)).isoformat(), "likes": 6, "reposts": 0,
        "replies": 2, "quotes": 0, "engagement": 8, "views": 100,
    }
    assert body["history_since"] == (TODAY - timedelta(days=40)).isoformat()
    assert body["acting_as"]["x"] == "owner"

    narrow = await get_post_stats(platform_post_id=pid, days=2)
    assert [d["date"] for d in narrow["daily"]] == [TODAY.isoformat()]


async def test_post_stats_by_postory_post_follow_its_delivery(db, account):
    user, conn = account
    row = archived(db, conn, views=50, likes=5)
    day_row(db, conn, row.platform_post_id, 1, views=50, likes=5)
    post = make_post(db, user, social_connection_id=conn.id, status="posted")
    make_scheduled_post(db, user, post, conn, status="published",
                        platform_post_id=row.platform_post_id)

    body = await get_post_stats(post_id=str(post.id))

    assert body["post_id"] == str(post.id)
    assert body["platform_post_id"] == row.platform_post_id
    assert body["totals"]["engagement"] == 5 and len(body["daily"]) == 1


async def test_a_platform_id_sent_as_post_id_is_read_as_one(db, account):
    """list_posts calls the platform's id `id`; apps pass it as post_id."""
    _user, conn = account
    row = archived(db, conn, views=50, likes=5)

    body = await get_post_stats(post_id=row.platform_post_id)

    assert body["platform_post_id"] == row.platform_post_id and body["totals"]["likes"] == 5


async def test_a_post_whose_delivery_has_not_landed_names_that_delivery(db, account):
    """A publish failing at X read by post_id answered only 'not published' (call:3913)."""
    user, conn = account
    post = make_post(db, user, social_connection_id=conn.id, status="draft")
    sched = make_scheduled_post(db, user, post, conn, status="failed")

    with pytest.raises(ToolError) as raised:
        await get_post_stats(post_id=str(post.id))

    body = _error(raised)
    assert body["code"] == "not_found" and body["hint_id"] == "stats_post_undelivered"
    assert body["task_id"] == str(sched.id) and body["delivery_status"] == "failed"
    assert "get_publish_status" in body["hint"]

    from app.api.v1_rest_text import rest_text

    assert f"/api/v1/deliveries/{sched.id}" in rest_text(body)["hint"]


async def test_a_post_sent_to_two_accounts_asks_which(db, account):
    user, conn = account
    other = make_threads_connection(db, user, platform_username="second")
    post = make_post(db, user, social_connection_id=conn.id, status="posted")
    make_scheduled_post(db, user, post, conn, status="published", platform_post_id="111")
    make_scheduled_post(db, user, post, other, status="published", platform_post_id="222")

    with pytest.raises(ToolError) as raised:
        await get_post_stats(post_id=str(post.id))
    assert _error(raised)["code"] == "account_choice_required"
    assert len(_error(raised)["accounts"]) == 2

    body = await get_post_stats(post_id=str(post.id), connection_id=str(other.id))
    assert body["platform"] == "threads" and body["platform_post_id"] == "222"
    # Not in the archive yet: no counts, said so, and no error.
    assert body["metrics_available"] is False and body["daily"] == []


async def test_an_x_link_picks_the_x_account_among_three(db, account):
    """X, Threads and Bluesky connected, no connection_id: an x.com or
    twitter.com status link names X, as a threads.com link names Threads."""
    user, conn = account
    make_threads_connection(db, user)
    make_bluesky_connection(db, user)
    row = archived(db, conn, views=10, likes=1)
    day_row(db, conn, row.platform_post_id, 0, views=10, likes=1)

    for link in (row.permalink, f"https://twitter.com/owner/status/{row.platform_post_id}?s=20"):
        body = await get_post_stats(platform_post_id=link)
        assert body["platform"] == "x" and body["platform_post_id"] == row.platform_post_id

    # Bare digits name no platform, but only the X archive holds this one.
    body = await get_post_stats(platform_post_id=row.platform_post_id)
    assert body["platform"] == "x" and body["acting_as"]["x"] == "owner"

    # An id no archive holds: still a choice between X and Threads.
    with pytest.raises(ToolError) as raised:
        await get_post_stats(platform_post_id="1234567890123")
    assert _error(raised)["code"] == "account_choice_required"


async def test_the_account_holding_a_bare_id_beats_the_default_and_two_holders_ask(db, account):
    user, conn = account
    other = make_x_connection(db, user, platform_user_id="2", platform_username="second")
    user.mcp_default_connection_id = other.id
    db.flush()
    row = archived(db, conn, views=10, likes=1)

    body = await get_post_stats(platform_post_id=row.platform_post_id)
    assert body["acting_as"]["x"] == "owner" and body["totals"]["likes"] == 1

    # Both hold it: the usual rules decide (here the default).
    archived(db, other, pid=row.platform_post_id, views=20, likes=2)
    body = await get_post_stats(platform_post_id=row.platform_post_id)
    assert body["acting_as"]["x"] == "second" and body["totals"]["likes"] == 2


def test_a_tiktok_or_pin_link_carries_its_own_id():
    from app.mcp.common import parse_tweet_id

    for link, pid in (
        ("https://www.tiktok.com/@a.b/video/7722085965434572054?is_from_webapp=1", "7722085965434572054"),
        ("https://www.tiktok.com/@a/photo/7722083057494232342", "7722083057494232342"),
        ("tiktok.com/@a/video/7722085965434572054", "7722085965434572054"),
        ("https://uk.pinterest.com/pin/123456789/", "123456789"),
        ("https://www.pinterest.co.uk/pin/123456789", "123456789"),
    ):
        assert parse_tweet_id(link, "post_id") == pid
    for link in ("https://vm.tiktok.com/ZMabc/", "https://nottiktok.com/@a/video/1", "https://www.tiktok.com/@a"):
        with pytest.raises(McpFailure):
            parse_tweet_id(link, "post_id")


async def test_a_tiktok_link_picks_the_tiktok_account(db, account):
    from tests.factories.connections import make_connection

    user, _ = account
    conn = make_connection(db, user, platform="tiktok", platform_user_id="open-1", platform_username="owner")
    row = archived(db, conn, pid="7722085965434572054", views=12, likes=3)

    body = await get_post_stats(platform_post_id="https://www.tiktok.com/@owner/video/7722085965434572054")
    assert body["platform"] == "tiktok" and body["platform_post_id"] == row.platform_post_id
    assert body["totals"]["likes"] == 3


def test_named_platform_reads_links_and_uris():
    from app.mcp.post_refs import named_platform

    assert named_platform("https://x.com/a/status/123") == "x"
    assert named_platform("https://mobile.twitter.com/a/status/123") == "x"
    assert named_platform("https://www.threads.com/@a/post/DAbCdEfGh12") == "threads"
    assert named_platform("https://bsky.app/profile/a.bsky.social/post/3kabc") == "bluesky"
    assert named_platform("at://did:plc:abc/app.bsky.feed.post/3kabc") == "bluesky"
    assert named_platform("https://bsky.app/profile/did:plc:abc/post/3kabc") == "bluesky"
    assert named_platform("https://www.tiktok.com/@a.b/video/7722085965434572054?lang=en") == "tiktok"
    assert named_platform("https://www.pinterest.com/pin/123456789/") == "pinterest"
    assert named_platform("1234567890123") is None
    assert named_platform("https://example.com/status/123") is None


async def test_bluesky_post_stats_carry_no_views(db, monkeypatch):
    user = make_user(db)
    conn = make_bluesky_connection(db, user)
    as_caller(monkeypatch, db, user)
    pid = f"at://{conn.platform_user_id}/app.bsky.feed.post/3kabc"
    archived(db, conn, pid=pid, views=0, likes=4, replies=1)
    day_row(db, conn, pid, 0, likes=4, replies=1)

    body = await get_post_stats(platform_post_id=pid)

    assert body["views_available"] is False
    assert "views" not in body["totals"] and "engagement_rate_pct" not in body["totals"]
    assert body["totals"]["engagement"] == 5
    assert "views" not in body["daily"][0]


async def test_post_stats_with_no_history_answer_an_empty_series(db, account):
    _user, conn = account
    row = archived(db, conn, views=10, likes=1)

    body = await get_post_stats(platform_post_id=row.platform_post_id)

    assert body["daily"] == [] and body["history_since"] is None
    assert body["totals"]["likes"] == 1


async def test_post_stats_refusals(db, account):
    with pytest.raises(ToolError) as raised:
        await get_post_stats()
    assert _error(raised)["code"] == "invalid_argument"
    with pytest.raises(ToolError) as raised:
        await get_post_stats(post_id=str(uuid4()), platform_post_id="123")
    assert _error(raised)["code"] == "invalid_argument"
    with pytest.raises(ToolError) as raised:
        await get_post_stats(platform_post_id="1234567890123")
    assert _error(raised)["code"] == "post_not_found"
    with pytest.raises(ToolError) as raised:
        await get_post_stats(post_id=str(uuid4()))
    assert _error(raised)["code"] == "not_found"


# --------------------------------------------------------------------------- #
# get_performance_summary: followers and observed
# --------------------------------------------------------------------------- #
async def test_the_summary_gains_followers_and_observed(db, account):
    _user, conn = account
    account_row(db, conn, 40, 100)  # before the window: the start carried in
    account_row(db, conn, 10, 110)
    account_row(db, conn, 0, 125)
    a, b = "1001", "1002"
    day_row(db, conn, a, 40, views=10, likes=1)
    day_row(db, conn, a, 5, views=100, likes=10)
    day_row(db, conn, a, 2, views=160, likes=14)
    day_row(db, conn, b, 2, views=50, likes=5)  # a first reading adds nothing

    body = await get_performance_summary(days=30, refresh=False)

    assert body["followers"]["start"] == 100
    assert body["followers"]["end"] == 125
    assert body["followers"]["change"] == 25
    assert [d["followers"] for d in body["followers"]["daily"]] == [110, 125]
    observed = body["observed"]
    assert observed["history_since"] == (TODAY - timedelta(days=40)).isoformat()
    assert observed["history_incomplete"] is False
    assert observed["days_with_data"] == 2
    assert observed["daily"][0] == {
        "date": (TODAY - timedelta(days=5)).isoformat(), "posts": 1, "views": 100,
        "engagement": 10, "views_gained": 90, "engagement_gained": 9,
    }
    assert observed["daily"][1]["posts"] == 2
    assert observed["daily"][1]["views_gained"] == 60
    assert observed["gained"] == {"views": 150, "engagement": 13}


async def test_a_follower_count_carried_into_the_period_is_no_change(db, account):
    _user, conn = account
    account_row(db, conn, 40, 100)

    body = await get_performance_summary(days=7, refresh=False)

    read = (TODAY - timedelta(days=40)).isoformat()
    assert body["followers"] == {"start": 100, "end": 100, "end_date": read, "change": None, "daily": []}
    assert f"100 is the count read on {read}" in body["note"]


async def test_the_summary_before_any_history(db, account):
    body = await get_performance_summary(days=7, refresh=False)

    assert "followers" not in body
    assert body["observed"] == {
        "history_since": None, "history_incomplete": True, "days_with_data": 0,
        "gained": {"engagement": None, "views": None}, "daily": [],
    }


async def test_instagram_and_facebook_links_find_the_saved_post(db, account):
    from app.mcp.tools_content import list_posts
    from tests.factories.connections import make_connection

    user, _ = account
    cases = {
        "instagram": (
            "17900000000000001", "https://www.instagram.com/reel/DAbC-dE_f12/",
            ("https://www.instagram.com/p/DAbC-dE_f12/?igsh=abc", "instagram.com/owner/reel/DAbC-dE_f12",
             "https://instagram.com/reels/DAbC-dE_f12/"),
        ),
        "facebook": (
            "100000000000001_901", "https://www.facebook.com/reel/555000111222333/",
            ("https://www.facebook.com/reel/555000111222333?mibextid=x", "https://m.facebook.com/watch/?v=555000111222333",
             "https://www.facebook.com/owner/videos/a-title/555000111222333/",
             "https://www.facebook.com/owner/posts/901", "facebook.com/permalink.php?story_fbid=901&id=100000000000001"),
        ),
    }
    for platform, (pid, permalink, links) in cases.items():
        conn = make_connection(db, user, platform=platform, platform_user_id=f"id-{platform}", platform_username="owner")
        row = archived(db, conn, pid=pid, views=12, likes=3)
        row.permalink = permalink
        db.flush()
        for link in links:
            body = await get_post_stats(platform_post_id=link)
            assert (body["platform"], body["platform_post_id"], body["totals"]["likes"]) == (platform, pid, 3), link
        listed = await list_posts(post_id=links[0], refresh=False)
        assert [i["id"] for i in listed["items"]] == [pid]

    for link, code in (
        ("https://www.instagram.com/p/NotSavedCode/", "post_not_found"),
        ("https://www.facebook.com/owner/posts/pfbid02AbCdEf", "post_not_found"),
        ("https://www.instagram.com/share/p/BADabcdef/", "invalid_argument"),
        ("https://www.facebook.com/share/p/1AbCdEf/", "invalid_argument"),
    ):
        with pytest.raises(ToolError) as raised:
            await get_post_stats(platform_post_id=link)
        assert _error(raised)["code"] == code, link


def test_a_meta_post_link_never_names_a_comment_under_it(db, account):
    """Instagram comments are stored with their post's link."""
    from app.mcp.post_refs import resolve
    from app.models.x_received_reply import XReceivedReply
    from tests.factories.connections import make_connection

    user, _ = account
    links = {
        "instagram": ("17800000000000002", "https://www.instagram.com/p/DAbCdEfGh12/",
                      "https://www.instagram.com/p/DAbCdEfGh12/c/17800000000000002/"),
        "facebook": ("901_1234", "https://www.facebook.com/o/posts/901?comment_id=1234",
                     "https://www.facebook.com/o/posts/901?comment_id=77&reply_comment_id=1234"),
    }
    for platform, (pid, post_link, comment_link) in links.items():
        conn = make_connection(db, user, platform=platform, platform_user_id=f"c-{platform}")
        db.add(XReceivedReply(
            user_id=user.id, social_connection_id=conn.id, platform_post_id=pid, author_id="u1", text="great",
            permalink=post_link, posted_at=NOW, parent_post_id="p", parent_kind="post", conversation_id="p",
        ))
        db.flush()
        assert resolve(db, conn, comment_link, "reply_id", kind="reply") == pid
        with pytest.raises(McpFailure) as raised:
            resolve(db, conn, post_link.split("?")[0], "reply_id", kind="reply")
        assert raised.value.code == "not_found"
