"""The insight tools (MCP Wave C): performance, posting slots, voice, fresh counts.

* ``get_performance_summary`` — engagement is likes+replies+reposts+quotes, the
  rate is over items WITH views, days are the user's calendar, and a
  placeholder row is counted as "no metrics" and nowhere else;
* ``get_posting_slots`` — slots respect the pace against what is already
  queued, carry no text, and best-hours ranking needs the account-data grant;
* ``get_voice_profile`` — the audit's style wins over live counters, examples
  are the best recent posts;
* low counts name the refresh (``start_import``, 1 credit) that re-reads them;
  ``mode="metrics"`` is now that same refresh (``test_mcp_refresh_tools``).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastmcp.exceptions import ToolError

from app.mcp.scopes import SCOPE_READ
from app.mcp.tools_insights import (
    get_performance_summary,
    get_posting_slots,
    get_voice_profile,
)
from app.models.x_import import XImportedPost
from app.services.calendar_timezone import user_zone
from app.services.publish import pacing
from app.services.x_data import performance
from tests.factories import make_bluesky_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def account(db, monkeypatch):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="owner")
    as_caller(monkeypatch, db, user)
    return user, conn


def _post(db, conn, posted_at, *, provisional=False, text="a post", **metrics):
    post_id = str(uuid4().int)[:19]
    row = XImportedPost(
        user_id=conn.user_id,
        social_connection_id=conn.id,
        platform_post_id=post_id,
        text=text,
        posted_at=posted_at,
        permalink=f"https://x.com/owner/status/{post_id}",
        provisional=provisional,
        **metrics,
    )
    db.add(row)
    db.flush()
    return row


# --------------------------------------------------------------------------- #
# get_performance_summary
# --------------------------------------------------------------------------- #
async def test_the_summary_counts_in_the_users_calendar_and_skips_placeholders(db, account):
    user, conn = account
    user.calendar_preferences = {"tz": "Europe/Warsaw"}
    db.flush()
    now = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)
    # 22:30 UTC on the 18th is 00:30 on Saturday the 19th in Warsaw.
    late = _post(db, conn, datetime(2026, 9, 18, 22, 30, tzinfo=timezone.utc),
                 views=100, likes=5, replies=3, reposts=1, quotes=1)
    _post(db, conn, datetime(2026, 9, 17, 10, 0, tzinfo=timezone.utc), views=0, likes=2)
    _post(db, conn, datetime(2026, 9, 17, 11, 0, tzinfo=timezone.utc), provisional=True)
    _post(db, conn, datetime(2026, 9, 10, 10, 0, tzinfo=timezone.utc), views=50, likes=1)

    tz, zone = user_zone(user)
    period = performance.resolve_period(tz, zone, days=7, since=None, until=None, now=now)
    body = performance.summarize(db, conn.id, period)

    assert body["period"]["tz"] == "Europe/Warsaw"
    assert body["totals"]["items"] == 2
    assert body["totals"]["engagement"] == 12
    # 10 engagement over 100 views: the item with no views adds nothing to either.
    assert body["averages"]["engagement_rate_pct"] == 10.0
    assert body["excluded"] == {"no_metrics": 1, "no_views": 1}
    assert [d["date"] for d in body["daily"]] == ["2026-09-17", "2026-09-19"]
    assert body["top"][0]["id"] == late.platform_post_id
    assert "text" in body["top"][0] and "url" in body["top"][0]
    assert body["previous"]["totals"]["items"] == 1
    # One post before is no baseline (performance.MIN_BASELINE_ITEMS): no change.
    assert body["previous"]["change_pct"] == dict.fromkeys(performance.CHANGE_KEYS)


def _week(db, conn, views_by_age):
    """Zero-engagement posts, the first the newest; returns them in that order."""
    now = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)
    rows = [
        _post(db, conn, now - timedelta(days=1, hours=i), views=views)
        for i, views in enumerate(views_by_age)
    ]
    period = performance.resolve_period("UTC", ZoneInfo("UTC"), days=7, since=None, until=None, now=now)
    return rows, performance.summarize(db, conn.id, period, compare_previous=False)


async def test_an_engagement_tie_goes_to_the_post_people_saw_more(db, account):
    # call:3318: a 3-view post above a 25-view one, both engagement 0.
    _, conn = account
    (newer, older), body = _week(db, conn, [3, 25])
    assert [i["id"] for i in body["top"]] == [older.platform_post_id, newer.platform_post_id]


async def test_bottom_ranks_the_least_seen_tie_first_and_never_repeats_top(db, account):
    _, conn = account
    rows, body = _week(db, conn, [10, 40, 1, 25, 7, 3])
    by_views = {r.views: r.platform_post_id for r in rows}
    assert [i["id"] for i in body["top"]] == [by_views[v] for v in (40, 25, 10)]
    assert [i["id"] for i in body["bottom"]] == [by_views[v] for v in (1, 3, 7)]


async def test_a_viewless_network_breaks_an_engagement_tie_by_recency(db, account):
    user, _ = account
    conn = make_bluesky_connection(db, user)
    (newest, middle, oldest), body = _week(db, conn, [0, 0, 0])
    assert [i["id"] for i in body["top"]] == [
        newest.platform_post_id, middle.platform_post_id, oldest.platform_post_id,
    ]


async def test_the_tool_names_the_refresh_when_counts_were_saved_early(db, account):
    _user, conn = account
    now = datetime.now(timezone.utc)
    # Saved an hour after posting, five days ago: low for good.
    low = _post(db, conn, now - timedelta(days=5), views=10, likes=1)
    low.created_at = low.posted_at + timedelta(hours=1)
    # Two hours old: its counts are still moving, and a refresh would re-date
    # it to now — still inside 48 h — so it must never ask for one.
    _post(db, conn, now - timedelta(hours=2), views=10, likes=1)
    db.flush()

    body = await get_performance_summary(days=30)

    assert body["metrics_as_of"]["early_snapshots"] == 1
    # Reaches back to the low post (5 days and a moment), not to the period start.
    assert "a refresh (start_import, 1 credit" in body["note"]
    assert "the last 90 days, 200 at most" in body["note"]
    assert body["acting_as"]["x"] == "owner"
    assert "freshness" in body


async def test_a_period_whose_items_have_no_counts_yet_reports_no_change(db, account):
    _user, conn = account
    now = datetime.now(timezone.utc)
    # The period's only post is a placeholder; the previous period had one measured.
    _post(db, conn, now - timedelta(days=3), provisional=True)
    _post(db, conn, now - timedelta(days=30), views=40, likes=2)

    body = await get_performance_summary(days=21)

    assert body["totals"]["items"] == 0
    assert body["excluded"]["no_metrics"] == 1
    assert body["previous"]["totals"]["items"] == 1
    assert body["previous"]["change_pct"] == dict.fromkeys(performance.CHANGE_KEYS)
    assert "no change to report" in body["note"]


async def test_a_period_with_no_items_at_all_still_reports_the_fall(db, account):
    _user, conn = account
    for hours in range(performance.MIN_BASELINE_ITEMS):
        _post(db, conn, datetime.now(timezone.utc) - timedelta(days=30, hours=hours),
              views=40, likes=2)

    body = await get_performance_summary(days=21)

    assert body["previous"]["change_pct"]["items"] == -100.0
    assert "note" not in body


async def test_young_posts_never_ask_for_a_refresh(db, account):
    _user, conn = account
    _post(db, conn, datetime.now(timezone.utc) - timedelta(hours=2), views=10, likes=1)

    body = await get_performance_summary(days=7)

    assert body["metrics_as_of"]["early_snapshots"] == 0
    assert "note" not in body


def _history_since(monkeypatch, stream, held):
    """Where the held history starts (``history_coverage.held_since``)."""
    from app.services.x_data import history_coverage

    monkeypatch.setattr(history_coverage, "held_since", lambda db, connection, s="posts": held)


async def test_a_previous_period_before_the_held_history_has_no_numbers(
    db, account, monkeypatch
):
    _user, conn = account
    now = datetime.now(timezone.utc)
    _post(db, conn, now - timedelta(days=3), views=40, likes=2)
    _history_since(monkeypatch, "posts", now - timedelta(days=5))

    body = await get_performance_summary(days=7)

    previous = body["previous"]
    assert previous["change_pct"] == dict.fromkeys(performance.CHANGE_KEYS)
    assert set(previous["totals"]) == {"items", "views", "engagement"}
    assert all(v is None for v in previous["totals"].values())
    assert previous["averages"] and all(v is None for v in previous["averages"].values())
    assert "Postory holds posts only from" in body["note"]
    assert "not covered:" in body["note"]


async def test_a_previous_period_partly_before_the_held_history_keeps_its_totals(
    db, account, monkeypatch
):
    _user, conn = account
    now = datetime.now(timezone.utc)
    _post(db, conn, now - timedelta(days=3), views=40, likes=2)
    _post(db, conn, now - timedelta(days=9), views=10, likes=1)
    _history_since(monkeypatch, "posts", now - timedelta(days=10))

    body = await get_performance_summary(days=7)

    previous = body["previous"]
    assert previous["change_pct"] == dict.fromkeys(performance.CHANGE_KEYS)
    assert previous["totals"]["items"] == 1
    assert "not covered fully" in body["note"]


async def test_a_full_import_leaves_the_previous_period_alone(db, account, monkeypatch):
    _user, conn = account
    now = datetime.now(timezone.utc)
    _post(db, conn, now - timedelta(days=3), views=40, likes=2)
    for hours in range(performance.MIN_BASELINE_ITEMS):
        _post(db, conn, now - timedelta(days=9, hours=hours), views=10, likes=1)
    _history_since(monkeypatch, "posts", None)

    body = await get_performance_summary(days=7)

    assert body["previous"]["totals"]["items"] == performance.MIN_BASELINE_ITEMS
    assert body["previous"]["change_pct"]["items"] == round(
        100.0 * (1 - performance.MIN_BASELINE_ITEMS) / performance.MIN_BASELINE_ITEMS, 1
    )
    assert "note" not in body


async def test_a_thin_previous_period_reports_no_change_and_says_why(db, account, monkeypatch):
    """2 posts before against 19 now read "+850%": no change, and the note says why."""
    _user, conn = account
    now = datetime.now(timezone.utc)
    for hours in range(4):
        _post(db, conn, now - timedelta(days=3, hours=hours), views=40, likes=2)
    for hours in range(performance.MIN_BASELINE_ITEMS - 1):
        _post(db, conn, now - timedelta(days=9, hours=hours), views=10, likes=1)
    _history_since(monkeypatch, "posts", None)

    body = await get_performance_summary(days=7)

    assert body["previous"]["totals"]["items"] == performance.MIN_BASELINE_ITEMS - 1
    assert body["previous"]["change_pct"] == dict.fromkeys(performance.CHANGE_KEYS)
    assert "too few to compare" in body["note"]


async def test_a_period_outside_the_bounds_is_invalid_argument(db, account):
    for kwargs in ({"days": 0}, {"days": 367}, {"days": 7, "since": "2026-09-01"}, {"since": "not-a-date"}):
        with pytest.raises(ToolError) as raised:
            await get_performance_summary(**kwargs)
        assert _error(raised)["code"] == "invalid_argument"


# --------------------------------------------------------------------------- #
# get_posting_slots
# --------------------------------------------------------------------------- #
async def test_slots_keep_the_pace_against_what_is_queued(db, account, monkeypatch):
    _user, conn = account
    queued_at = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
    monkeypatch.setattr(
        pacing, "account_delivery_instants",
        lambda _db, _cid, _start, _end: [pacing.Instant(queued_at, uuid4(), "queued copy")],
    )

    body = await get_posting_slots(count=4)

    slots = [datetime.fromisoformat(s["at"]) for s in body["slots"]]
    # Past schedule_draft's 2-minute lead, with a minute to spare.
    assert slots[0] >= datetime.now(timezone.utc) + timedelta(minutes=2)
    gap = timedelta(minutes=body["pace"]["min_gap_minutes"])
    assert len(slots) == 4
    assert body["pace"]["queued_next_24h"] == 1
    for a, b in zip([queued_at, *slots], slots):
        assert b - a >= gap
    assert all(abs(s - queued_at) >= gap for s in slots)
    # No stand-in copy leaks: a slot has a time and nothing else to quote.
    assert all(set(s) <= {"at", "at_local", "best_hour"} for s in body["slots"])


async def test_slots_past_the_scheduling_horizon_are_refused(db, account):
    far = (datetime.now(timezone.utc) + timedelta(days=31)).isoformat()
    with pytest.raises(ToolError) as raised:
        await get_posting_slots(after=far)
    assert _error(raised)["code"] == "invalid_argument"
    assert "30 days" in _error(raised)["message"]



async def test_slots_that_pacing_pushes_past_the_horizon_are_dropped(db, account):
    # 15 min short of the horizon: 10-min pacing fits two slots, not five.
    near = datetime.now(timezone.utc) + timedelta(days=30) - timedelta(minutes=15)

    body = await get_posting_slots(after=near.isoformat(), count=5)

    horizon = datetime.now(timezone.utc) + timedelta(days=30)
    slots = [datetime.fromisoformat(s["at"]) for s in body["slots"]]
    assert 0 < len(slots) < 5
    assert all(slot <= horizon for slot in slots)
    assert "30 days ahead" in body["note"]


async def test_best_hours_need_the_account_data_permission(db, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="owner")
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ])

    body = await get_posting_slots(count=2, prefer_best_hours=True)

    assert body["ranked_by"] == "soonest"
    assert "permission" in body["note"]
    assert len(body["slots"]) == 2


async def test_best_hours_rank_slots_into_the_users_strongest_hour(db, account):
    _user, conn = account
    base = datetime.now(timezone.utc).replace(hour=10, minute=15, second=0, microsecond=0)
    for days_ago in (3, 4, 5):
        _post(db, conn, base - timedelta(days=days_ago), views=100, likes=40)
    _post(db, conn, base - timedelta(days=6, hours=4), views=100, likes=1)

    body = await get_posting_slots(count=2, prefer_best_hours=True)

    assert body["ranked_by"] == "best_hours"
    assert [s["best_hour"] for s in body["slots"]] == [10, 10]
    assert all(datetime.fromisoformat(s["at"]).hour == 10 for s in body["slots"])


async def test_saved_posting_slots_are_what_the_tool_answers(db, account):
    """The user's own weekly slots (``connection_publish_prefs.slots``) win
    over the computed search, still pace-clean, in their calendar timezone."""
    from app.models.connection_publish_prefs import ConnectionPublishPrefs

    user, conn = account
    user.calendar_preferences = {"tz": "UTC"}
    db.add(ConnectionPublishPrefs(
        connection_id=conn.id, user_id=user.id,
        slots=[{"weekday": day, "time": "07:30"} for day in range(7)],
    ))
    db.flush()

    body = await get_posting_slots(count=3, prefer_best_hours=True)

    assert body["ranked_by"] == "saved_slots"
    slots = [datetime.fromisoformat(s["at"]) for s in body["slots"]]
    assert len(slots) == 3
    assert all((s.hour, s.minute) == (7, 30) for s in slots)
    assert [b - a for a, b in zip(slots, slots[1:])] == [timedelta(days=1)] * 2
    assert "own posting slots" in body["note"]


# --------------------------------------------------------------------------- #
# get_voice_profile
# --------------------------------------------------------------------------- #
async def test_voice_measures_recent_posts_when_no_audit_exists(db, account):
    user, conn = account
    # No per-account instructions: in-app drafting falls to the global preference;
    # an old stored per-connection list is read by nothing.
    user.agent_preferences = {
        "writer_preferences_list": [
            {"connection_id": str(conn.id), "enabled": True, "content": "Not read."},
        ],
        "writer_preferences": {"enabled": True, "content": "Short sentences."},
    }
    _post(db, conn, datetime.now(timezone.utc) - timedelta(days=1), text="plain words here")

    body = await get_voice_profile(examples=0)

    assert body["writer_instructions"] == "Short sentences."
    assert body["style"]["source"] == "recent_posts"
    assert body["style"]["sample_size"] == 1
    assert body["examples"] == []
