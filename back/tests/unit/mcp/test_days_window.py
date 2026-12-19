"""``days=N`` is one window on every read.

prod call:3333 / call:3334 (ChatGPT, Asia/Tokyo, days=7): ``list_posts``
gave 4 posts and ``get_performance_summary`` 3. The reads counted the last
N*24 hours (``common.parse_period``), the summary today plus the N-1 local days
before it (``performance.resolve_period``). Both now start at
``performance.days_since`` on the user's saved clock, so a post between
``now - 7*24h`` and local midnight six days back is in none of them, and
each ends at now, as the summary does: a row dated later is in none either.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.mcp.common import parse_period
from app.mcp.tools_content import list_posts, list_replies
from app.mcp.tools_insights import get_performance_summary
from app.mcp.tools_received import get_replies_to_answer, list_received_replies
from app.mcp.tools_search import search_posts, search_replies, search_replies_by_parent
from app.models.x_import import XImportedPost, XImportedReply
from app.models.x_received_reply import XReceivedReply
from app.services.x_data import performance
from tests.factories import make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

TOKYO = ZoneInfo("Asia/Tokyo")


@pytest.mark.parametrize("now", [
    datetime(2026, 11, 27, 3, 0, tzinfo=timezone.utc),    # 12:00 in Tokyo
    datetime(2026, 11, 27, 16, 30, tzinfo=timezone.utc),  # 01:30 the next day in Tokyo
])
def test_days_starts_where_the_summary_starts(now):
    start, end = parse_period(7, None, None, zone=TOKYO, now=now)
    assert parse_period(7, None, "2026-11-28", zone=TOKYO, now=now)[1] == datetime(2026, 11, 28, tzinfo=timezone.utc)
    summary = performance.resolve_period("Asia/Tokyo", TOKYO, days=7, since=None, until=None, now=now)
    assert start == summary.since
    assert start.astimezone(TOKYO).time().isoformat() == "00:00:00"
    assert start > now - timedelta(days=7)
    assert end == now  # the summary's end: nothing dated after now (QA FIX)


def test_days_without_a_zone_is_utc_days():
    now = datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc)
    assert parse_period(1, None, None, now=now)[0] == datetime(2026, 11, 27, tzinfo=timezone.utc)
    assert parse_period(7, None, None, now=now)[0] == datetime(2026, 11, 21, tzinfo=timezone.utc)


def test_no_tool_reads_days_off_the_users_clock():
    """Every MCP/REST ``days`` read goes through ``user_time.caller_period``."""
    mcp = Path(__file__).resolve().parents[3] / "app" / "mcp"
    direct = [
        path.name for path in mcp.glob("tools_*.py")
        if re.search(r"parse_period\(\s*days", path.read_text())
    ]
    assert direct == []


# --------------------------------------------------------------------------- #
# The real tools on one boundary post
# --------------------------------------------------------------------------- #
@pytest.fixture()
def tokyo(db, monkeypatch):
    user = make_user(db)
    user.calendar_preferences = {"tz": "Asia/Tokyo"}
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="owner")
    db.flush()
    as_caller(monkeypatch, db, user)
    now = datetime.now(timezone.utc)
    start = performance.days_since(TOKYO, 7, now)
    # Inside N*24 h, before the local start: what the old reads let in.
    boundary = now - timedelta(days=7) + (start - (now - timedelta(days=7))) / 2
    # A row dated after now (a Bluesky createdAt can be): past the summary's end.
    future = now + timedelta(days=1)
    return conn, {"inside": now - timedelta(hours=1), "boundary": boundary, "future": future}


def _id() -> str:
    return str(uuid4().int)[:19]


def _posts(db, conn, at: dict) -> dict:
    ids = {}
    for name, when in at.items():
        pid = _id()
        db.add(XImportedPost(
            user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
            text=f"window {name}", posted_at=when, views=10, likes=1,
            permalink=f"https://x.com/owner/status/{pid}",
        ))
        ids[name] = pid
    db.flush()
    return ids


@pytest.mark.db
async def test_list_search_and_summary_select_the_same_posts(db, fake_redis, tokyo):
    conn, at = tokyo
    ids = _posts(db, conn, at)

    listed = await list_posts(days=7, refresh=False)
    found = await search_posts(query="window", days=7, refresh=False)
    summary = await get_performance_summary(days=7, refresh=False)

    assert [i["id"] for i in listed["items"]] == [ids["inside"]]
    assert [i["id"] for i in found["items"]] == [ids["inside"]]
    assert summary["totals"]["items"] == 1
    assert [i["id"] for i in summary["top"]] == [ids["inside"]]
    # The boundary post is the summary's period before, as it always was.
    assert summary["previous"]["totals"]["items"] == 1
    # days with until keeps working on the new start.
    until = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
    assert [i["id"] for i in (await list_posts(days=7, until=until, refresh=False))["items"]] == [ids["inside"]]


@pytest.mark.db
async def test_own_replies_cut_at_the_same_instant(db, fake_redis, tokyo):
    conn, at = tokyo
    ids = {}
    for name, when in at.items():
        pid = _id()
        db.add(XImportedReply(
            user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
            text=f"window {name}", posted_at=when, parent_post_id="100",
            parent_text="window parent", parent_author_username="someone",
            permalink=f"https://x.com/owner/status/{pid}",
        ))
        ids[name] = pid
    db.flush()

    listed = await list_replies(days=7)
    found = await search_replies(query="window", days=7)
    grouped = await search_replies_by_parent(query="window", days=7)

    assert [i["id"] for i in listed["items"]] == [ids["inside"]]
    assert [i["id"] for i in found["items"]] == [ids["inside"]]
    replies = [r["id"] for parent in grouped["items"] for r in parent["replies"]]
    assert replies == [ids["inside"]]


@pytest.mark.db
async def test_received_replies_cut_at_the_same_instant(db, fake_redis, tokyo):
    conn, at = tokyo
    ids = {}
    for name, when in at.items():
        pid = _id()
        db.add(XReceivedReply(
            user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
            conversation_id="100", parent_post_id="100", parent_kind="post",
            parent_text="my post", root_is_mine=True, author_id="900",
            author_username="fan", author_display_name="Fan", text=f"reply {name}",
            posted_at=when, context=[{"id": "100", "is_mine": True}],
        ))
        ids[name] = pid
    db.flush()

    listed = await list_received_replies(days=7, refresh=False)
    to_answer = await get_replies_to_answer(days=7, refresh=False, limit=10)

    assert [i["id"] for i in listed["items"]] == [ids["inside"]]
    assert [i["id"] for i in to_answer["items"]] == [ids["inside"]]
