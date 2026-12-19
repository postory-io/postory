"""The performance card's payload and the account face the feed cards draw.

* ``performance`` (``payloads_performance``) — ``get_performance_summary`` and
  ``get_post_stats`` reach the card through the same allowlist rule as every
  card: only what ``performance.html`` draws; Bluesky has no view key at all
  and says ``views_available: false`` (the card writes "n/a", never 0); a post
  with no counts carries none; links only on the networks' own hosts; the
  model's ``content`` is the tool's answer, unchanged;
* the face (``payload_faces``) — the account's network and handle from
  ``acting_as``, its name and avatar from the CALLER's own connection row; an
  avatar only on a CSP origin; two rows for one handle take the call's id or
  none; a failing lookup costs the face, never the card.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp import Client, FastMCP

from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.widgets import PAYLOAD_KEY, TOOL_WIDGET, widget_result
from app.mcp.widgets import payload_faces
from app.mcp.widgets import payloads as P
from app.mcp.widgets.dev import cards_performance as fx
from app.mcp.widgets.payloads_performance import POST_KEYS, SUMMARY_KEYS, TOP_ITEM_KEYS
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

ACTING = {"postory": "owner@example.com", "x": "postory_demo", "plan": "pro"}


def _keys(node) -> set:
    """Every key at any depth."""
    if isinstance(node, dict):
        return set(node) | set().union(*(_keys(v) for v in node.values()))
    if isinstance(node, list):
        return set().union(*(_keys(v) for v in node)) if node else set()
    return set()


def test_both_tools_draw_the_performance_card():
    assert TOOL_WIDGET["get_performance_summary"].name == "performance"
    assert TOOL_WIDGET["get_post_stats"].name == "performance"


def test_a_summary_payload_holds_only_what_the_card_draws():
    body = fx.summary_body()
    body["top"][0]["confirmation_token"] = "never"
    body["top"][1]["url"] = "https://evil.example/status/1"
    payload = P.build_payload("get_performance_summary", body, {"days": 30})

    # Beside the builder's keys, every card's clock (payload_common.stamp_clock).
    from app.mcp.widgets.pages import PAGE_KEYS
    from app.mcp.widgets.payload_common import CLOCK_KEYS

    assert set(payload) <= set(SUMMARY_KEYS) | CLOCK_KEYS | PAGE_KEYS, set(payload) - set(SUMMARY_KEYS)
    assert payload["tz"] == payload["period"]["tz"]
    assert payload["widget"] == "performance" and payload["kind"] == "summary"
    assert payload["args"] == {}  # read-only: nothing to replay
    assert payload["totals"]["views"] == 96210 and payload["rate"] == 2.56
    assert payload["change"] == {"items": 26.3, "views": 34.7, "engagement": 22.3, "engagement_rate": -9.2}
    assert payload["followers"] == {"start": 1204, "end": 1287, "change": 83}
    assert payload["best"]["weekday"]["weekday"] == "Tue" and payload["best"]["hour"]["hour"] == 9
    assert [m["type"] for m in payload["media"]] == ["TEXT", "IMAGE", "VIDEO"]  # most posts first
    assert len(payload["top"]) == 3 and len(payload["bottom"]) == 3
    for item in payload["top"] + payload["bottom"]:
        assert set(item) <= set(TOP_ITEM_KEYS)
    assert "permalink" not in payload["top"][1] and "platform" not in payload["top"][1]
    assert payload["top"][0]["platform"] == "x"
    assert payload["no_metrics"] == 1 and payload["days"] == 30
    # The model's notes and its observed history never reach the card.
    dumped = json.dumps(payload)
    assert "Model-only" not in dumped and "observed" not in payload and "owner@example.com" not in dumped
    assert P.find_forbidden(payload) == []
    assert all(set(d) <= {"date", "items", "views", "engagement"} for d in payload["daily"])


def test_bluesky_has_no_view_number_anywhere_and_says_so():
    payload = P.build_payload("get_performance_summary", fx.summary_body(platform="bluesky"), {"days": 30})
    assert payload["views_available"] is False
    keys = _keys(payload)
    assert not keys & {"views", "avg_views", "rate"}, keys & {"views", "avg_views", "rate"}
    assert payload["change"] == {"items": 26.3, "engagement": 22.3}  # no views-derived change
    assert payload["account"]["platform"] == "bluesky"

    stats = P.build_payload("get_post_stats", fx.post_stats_body(platform="bluesky"), {})
    assert stats["views_available"] is False and not _keys(stats) & {"views", "rate"}
    assert stats["post"]["platform"] == "bluesky" and stats["post"]["likes"] > 0


def test_a_post_with_no_counts_carries_none_not_zeros():
    stats = P.build_payload("get_post_stats", fx.post_stats_pending_body(), {})
    assert set(stats) <= set(POST_KEYS)
    assert stats["post"] == {"platform": "x", "metrics_available": False}
    assert "daily" not in stats

    full = P.build_payload("get_post_stats", fx.post_stats_body(), {"post_id": "x"})
    assert full["post"]["views"] == full["daily"][-1]["views"] and full["post"]["rate"] > 0
    assert full["post"]["permalink"].startswith("https://x.com/")


def test_an_empty_period_has_totals_and_no_lists():
    payload = P.build_payload("get_performance_summary", fx.empty_summary_body(), {"days": 7})
    assert payload["totals"]["items"] == 0
    assert not {"top", "bottom", "daily", "best", "media", "change", "rate"} & set(payload)
    assert payload["days"] == 7


def test_a_ranged_call_is_labelled_by_its_dates():
    body = fx.summary_body()
    payload = P.build_payload("get_performance_summary", body, {"since": "2026-10-01", "until": "2026-10-31"})
    assert payload["ranged"] is True
    assert P.build_payload("get_performance_summary", body, {})["days"] == 30  # the tool's default


# --------------------------------------------------------------------------- #
# What the data is and what it cost
# --------------------------------------------------------------------------- #
def _fresh(kind: str, stream: str = "posts") -> dict:
    from app.mcp.widgets.dev.fixtures import freshness_after

    return P._freshness({"freshness": freshness_after(datetime.now(timezone.utc), kind, stream)})


def test_a_read_that_refreshed_says_so_and_what_it_cost():
    fresh = _fresh("refreshed")
    assert fresh["refreshed"] is True and fresh["credits"] == 1 and fresh["stale"] is False
    assert isinstance(fresh["credits"], int) and "as_of" in fresh
    payload = P.build_payload("get_performance_summary", fx.summary_after_refresh("refreshed"), {"days": 30})
    assert payload["freshness"]["credits"] == 1 and payload["freshness"]["refreshed"] is True
    # A run that charged nothing (joined, or the hour's cache) names no price.
    free = P._freshness({"freshness": {"stale": False, "last_refreshed_at": "2026-11-21T14:32:00+00:00",
                                       "refreshed": {"run_id": "r", "credits_charged": 0.0, "new": {}}}})
    assert free == {"stale": False, "as_of": "2026-11-21T14:32:00+00:00", "refreshed": True}
    # A refresh that did not land is no "updated just now".
    failed = P._freshness({"freshness": {"stale": True, "refreshed": {"run_id": "r", "failed": True,
                                                                      "credits_charged": 0.0}}})
    assert failed == {"stale": True}


def test_a_running_refresh_and_a_missing_credit_each_carry_their_fact():
    running = _fresh("refreshing")
    assert running["refreshing"] is True and running["stale"] is True and running["as_of"]
    assert "credits" not in running and "refreshed" not in running
    broke = _fresh("no_credit")
    assert broke["needs_credit"] == 1 and broke["as_of"] and "refreshing" not in broke
    plain = _fresh("stale")
    assert set(plain) == {"stale", "as_of"}
    # The block never carries the buy link, the run id or the hint to the card.
    assert not {"buy_url", "run_id", "hint"} & (_keys(broke) | _keys(running))


def test_a_stale_block_dates_any_stream_it_served():
    """A stale block keys its stamp by the stream it served — received replies
    too, which the old reader (posts only) left undated."""
    received = _fresh("stale", stream="received_replies")
    assert received["as_of"] == _fresh("stale")["as_of"]
    from app.mcp.widgets.dev import fixtures_replies as fr

    payload = P.build_payload("list_received_replies", fr.received_after_refresh("refreshed"), {"days": 7})
    assert payload["freshness"]["refreshed"] is True and payload["freshness"]["credits"] == 1
    payload = P.build_payload("list_received_replies", fr.received_after_refresh("no_credit"), {"days": 7})
    assert payload["freshness"]["needs_credit"] == 1 and payload["freshness"]["as_of"]


def test_an_uncovered_previous_period_says_from_when_postory_holds_posts():
    payload = P.build_payload("get_performance_summary", fx.uncovered_summary_body(), {"days": 30})
    assert "change" not in payload
    held = fx.uncovered_summary_body()["previous"]["held_since"]
    assert payload["baseline"] == {"held_since": held}
    wholly = P.build_payload("get_performance_summary", fx.uncovered_summary_body(wholly=True), {"days": 30})
    assert wholly["baseline"]["held_since"] and "change" not in wholly
    # A note alone (no structured fact) moves nothing: the card never reads prose.
    body = fx.uncovered_summary_body()
    body["previous"].pop("held_since")
    body["previous"]["totals"]["items"] = 19
    assert "baseline" not in P.build_payload("get_performance_summary", body, {"days": 30})


def test_a_thin_previous_period_says_too_few_and_a_kept_change_says_nothing():
    from app.services.x_data.performance import MIN_BASELINE_ITEMS

    thin = P.build_payload("get_performance_summary", fx.thin_summary_body(), {"days": 30})
    assert thin["baseline"] == {"items": 2} and 2 < MIN_BASELINE_ITEMS and "change" not in thin
    full = P.build_payload("get_performance_summary", fx.summary_body(), {"days": 30})
    assert "baseline" not in full and full["change"]
    # Nothing before at all, or nothing now: no comparison, no word.
    assert "baseline" not in P.build_payload("get_performance_summary", fx.empty_summary_body(), {"days": 7})
    none_before = fx.thin_summary_body()
    none_before["previous"]["totals"]["items"] = 0
    assert "baseline" not in P.build_payload("get_performance_summary", none_before, {"days": 30})
    # The card's raw reader keeps the same threshold.
    from app.mcp.widgets.build import TEMPLATES_DIR

    html = (TEMPLATES_DIR / "performance.html").read_text(encoding="utf-8")
    assert f"var MIN_BASELINE = {MIN_BASELINE_ITEMS};" in html


def test_the_tool_names_the_held_history_start_beside_its_note():
    """``performance_ops._uncovered_previous`` sets ``previous.held_since`` —
    the structured fact the card reads — only when the period is uncovered."""
    from app.mcp import performance_ops

    def body(since, until):
        return {"totals": {"items": 4}, "previous": {
            "since": since, "until": until, "totals": {"items": 3, "views": 10, "engagement": 2},
            "averages": {"views": 3.3, "engagement": 0.7, "engagement_rate_pct": 20.0},
            "change_pct": {"items": 33.3, "views": 10.0, "engagement": 5.0, "engagement_rate": 1.0}}}

    held = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
    partly = body("2026-10-01T00:00:00+00:00", "2026-10-31T00:00:00+00:00")
    assert performance_ops._uncovered_previous(partly, "posts", held)
    assert partly["previous"]["held_since"] == "2026-10-12"
    assert all(v is None for v in partly["previous"]["change_pct"].values())
    covered = body("2026-10-15T00:00:00+00:00", "2026-11-14T00:00:00+00:00")
    assert performance_ops._uncovered_previous(covered, "posts", held) is None
    assert "held_since" not in covered["previous"]
    assert performance_ops._uncovered_previous(covered, "posts", None) is None


def test_the_post_face_carries_a_freshness_block_only_when_the_tool_does():
    stats = P.build_payload("get_post_stats", fx.post_stats_body(), {})
    assert "freshness" not in stats and stats["post"]["metrics_as_of"]
    with_block = {**fx.post_stats_body(), "freshness": {"stale": False,
                                                       "last_refreshed_at": "2026-11-21T14:32:00+00:00"}}
    assert P.build_payload("get_post_stats", with_block, {})["freshness"]["as_of"].startswith("2026-11-21")


# --------------------------------------------------------------------------- #
# The face
# --------------------------------------------------------------------------- #
def test_the_face_without_a_caller_is_acting_as_alone():
    assert payload_faces.account_face({"acting_as": ACTING}) == {"handle": "postory_demo", "platform": "x"}
    assert payload_faces.account_face({"acting_as": {"bluesky": "me.bsky.social"}}) == {
        "handle": "me.bsky.social", "platform": "bluesky"}
    assert payload_faces.account_face({}) == {}


def test_a_failing_lookup_costs_the_face_never_the_card(monkeypatch):
    def boom(*_a):
        raise RuntimeError("db down")

    monkeypatch.setattr(payload_faces, "connection_face", boom)
    payload = P.build_payload("list_posts", {"items": [], "acting_as": ACTING}, {})
    assert payload["account"] == {"handle": "postory_demo", "platform": "x"}
    assert widget_result("get_performance_summary", fx.summary_body(), {}) is not None


@pytest.fixture()
def caller(db, monkeypatch):
    from tests.factories import make_user, make_x_connection
    from tests.unit.mcp._caller import as_caller

    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="Me_Twin",
                             created_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    as_caller(monkeypatch, db, user)
    payload_faces._CACHE.clear()
    return user, conn


@pytest.mark.db
@pytest.mark.parametrize("url, kept", [
    ("https://pbs.twimg.com/profile_images/1/a_400x400.jpg", True),
    ("http://pbs.twimg.com/profile_images/1/a.jpg", False),
    ("https://pbs.twimg.com:8443/a.jpg", False),
    ("https://evil.example/a.jpg", False),
    ("https://evil.example\\@pbs.twimg.com/a.jpg", False),
])
def test_an_avatar_passes_only_on_a_card_origin(db, caller, url, kept):
    _user, conn = caller
    conn.platform_avatar_url, conn.platform_display_name = url, "  Me Twin  "
    db.flush()
    face = payload_faces.account_face({"acting_as": {"x": "me_twin"}}, {})
    assert face["name"] == "Me Twin" and face["handle"] == "me_twin"
    assert ("avatar_url" in face) is kept
    if kept:
        assert face["avatar_url"] == url


@pytest.mark.db
def test_another_users_account_and_a_twin_row_give_no_face(db, caller):
    from tests.factories import make_user, make_x_connection

    user, conn = caller
    stranger = make_user(db)
    make_x_connection(db, stranger, platform_user_id="9", platform_username="someone",
                      platform_display_name="Not Yours")
    assert payload_faces.account_face({"acting_as": {"x": "someone"}}) == {"handle": "someone", "platform": "x"}

    twin = make_x_connection(db, user, platform_user_id="2", platform_username="me_twin",
                             platform_display_name="Second")
    payload_faces._CACHE.clear()
    assert "name" not in payload_faces.account_face({"acting_as": {"x": "me_twin"}}, {})
    payload_faces._CACHE.clear()
    named = payload_faces.account_face({"acting_as": {"x": "me_twin"}}, {"connection_id": str(twin.id)})
    assert named["name"] == "Second"


# --------------------------------------------------------------------------- #
# Over the wire
# --------------------------------------------------------------------------- #
def _server() -> FastMCP:
    from app.mcp.server import register_tools

    server = FastMCP("widget-performance-test", middleware=[StructuredContentStrip()])
    register_tools(server)
    return server


@pytest.mark.db
async def test_get_performance_summary_over_the_wire(db, fake_redis, caller):
    from app.models.x_import import XImportedPost

    user, conn = caller
    conn.platform_avatar_url = "https://pbs.twimg.com/profile_images/1/a.jpg"
    now = datetime.now(timezone.utc)
    for n, (views, likes) in enumerate(((900, 30), (300, 4), (120, 1))):
        db.add(XImportedPost(user_id=user.id, social_connection_id=conn.id, platform_post_id=f"7{n}",
                             text=f"post {n}", posted_at=now - timedelta(days=n + 1), views=views,
                             likes=likes, replies=1, reposts=0, quotes=0,
                             permalink=f"https://x.com/Me_Twin/status/7{n}"))
    db.flush()
    async with Client(_server()) as client:
        result = await client.call_tool("get_performance_summary", {"days": 30})

    assert result.is_error is False and result.structured_content is None
    body = json.loads(result.content[0].text)
    payload = result.meta[PAYLOAD_KEY]
    assert payload["widget"] == "performance" and payload["kind"] == "summary"
    assert payload["totals"]["items"] == body["totals"]["items"] == 3
    assert [t["id"] for t in payload["top"]] == [t["id"] for t in body["top"]]
    assert payload["account"]["avatar_url"] == "https://pbs.twimg.com/profile_images/1/a.jpg"
    # The model's copy carries no card field.
    assert "avatar" not in result.content[0].text and "views_available" not in body
    assert user.email not in json.dumps(payload)


def test_the_chart_reads_the_periods_local_days_never_the_utc_date_of_its_instants():
    """A period starts at the user's LOCAL midnight (Warsaw: since 22:00Z is the
    next day) and the daily rows are local dates: the chart's axis takes the
    period's first and last day in ``period.tz`` (``zoneDay``), and a day label
    is the date itself, never shifted by the viewer's offset (a real
    card read "Oct 23 – Nov 21" for Oct 24 – Nov 22). The template has no JS
    runner here; the dev page's "period in UTC" / "period in Tokyo" states show it."""
    from app.mcp.widgets.build import TEMPLATES_DIR

    html = (TEMPLATES_DIR / "performance.html").read_text(encoding="utf-8")
    assert not re.search(r"\.(since|until)\.slice\(0, ?10\)", html), "a day cut from a UTC instant"
    assert "zoneDay(Date.parse(p.since))" in html and "zoneDay(Date.parse(p.until) - 1)" in html
    assert "(state.period || {}).tz, B.timeZone()" in html
    assert 'month: "short", day: "numeric", timeZone: "UTC"' in html  # shortDay: the date itself

    # The fixture's period is what resolve_period answers: local midnight in its zone.
    body = fx.summary_body(tz="Europe/Warsaw")
    since = datetime.fromisoformat(body["period"]["since"].replace("Z", "+00:00"))
    assert since.hour in (22, 23)
    assert body["daily"][0]["date"] == (since + timedelta(hours=2)).date().isoformat()
