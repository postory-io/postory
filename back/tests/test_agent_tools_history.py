"""`get_my_posts` — argument validation, date parsing and result shaping.

§15 3.4, rows U148-U160. (Split from the wider 3.4 table for the 500-line cap:
`back/tests/test_agent_tools_state.py` holds web search + KB,
`back/tests/test_agent_tools_voice_playbook.py` holds voice matching + the account playbook.)

Every argument this tool receives is filled in by an LLM — `mode="wrong"`, `limit=0`,
`date_from="garbage"`, `query=None`. The contract is "a tool always returns a dict": an
exception escaping here aborts the chat turn, because the graph relays `error` to the
user verbatim and has no other failure path.

The tenant filter (`user_id` AND `social_connection_id`) is exercised against a real
database in the §15 3.7 integration tests; what is pinned here is everything that must
happen *before* the query — and, for `_fetch_recent_or_by_date`, the payload shape the
agent reads back.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.agents.tools import historical_posts_tools as htools
from app.agents.shared.consultant_blocks import GET_MY_POSTS_RULES
from app.agents.tools import account_data

UID = str(uuid.uuid4())
SCID = str(uuid.uuid4())


class _FakeSession:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.closed = False

    def query(self, *a, **kw):
        return _FakeQuery(self.rows)

    def close(self):
        self.closed = True


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **kw):
        return self

    def order_by(self, *a, **kw):
        return self

    def limit(self, n):
        self._rows = self._rows[:n]
        return self

    def count(self):
        return len(self._rows)

    def first(self):
        # `_fetch_recent_or_by_date` probes the connection first: None is a
        # connection this user does not own, which reads nothing.
        return None

    def all(self):
        return list(self._rows)


def _forbid_session(module):
    def _boom(*a, **kw):
        raise AssertionError(f"{module.__name__} must not open a database session here")

    return _boom


def _row(text="hello", posted_at=None, media_type="text"):
    return SimpleNamespace(post_text=text, media_type=media_type, posted_at=posted_at)


# --------------------------------------------------------------------------- #
# _parse_date_bound
# --------------------------------------------------------------------------- #
def test_bare_date_expands_to_the_whole_day_on_the_end_bound():
    """"posts from 2026-07-21" must include everything posted that day. A bare date
    parsed as midnight on BOTH bounds returns an empty range for a single-day query."""
    assert htools._parse_date_bound("2026-07-21", end_of_day=False) == datetime(
        2026, 7, 21, 0, 0, 0, tzinfo=timezone.utc
    )
    assert htools._parse_date_bound("2026-07-21", end_of_day=True) == datetime(
        2026, 7, 21, 23, 59, 59, 999999, tzinfo=timezone.utc
    )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2026-07-21T10:00:00Z", datetime(2026, 7, 21, 10, 0, tzinfo=timezone.utc)),
        ("2026-07-21T10:00:00", datetime(2026, 7, 21, 10, 0, tzinfo=timezone.utc)),
        ("2026-07-21T10:00:00+02:00", datetime(2026, 7, 21, 8, 0, tzinfo=timezone.utc)),
        ("21/07/2026", None),
        ("", None),
    ],
)
def test_iso_bounds_are_always_tz_aware_or_none(raw, expected):
    """``posted_at`` is a tz-aware column; comparing it against a naive datetime raises
    in psycopg. A garbage date must come back as None so the caller can name the field."""
    got = htools._parse_date_bound(raw, end_of_day=False)
    if expected is None:
        assert got is None
    else:
        assert got == expected
        assert got.tzinfo is not None


# --------------------------------------------------------------------------- #
# get_my_posts_impl argument validation and modes
# --------------------------------------------------------------------------- #
async def test_unknown_mode_is_rejected_before_any_database_access(monkeypatch):
    """The model picks ``mode`` from the docstring. A typo must not reach the query
    layer and must name the valid values so the model can retry."""
    monkeypatch.setattr(htools, "SessionLocal", _forbid_session(htools))

    result = await htools.get_my_posts_impl({"_user_id": UID, "social_connection_id": SCID}, mode="wrong")

    assert result["success"] is False
    for mode in ("recent", "search", "by_date"):
        assert mode in result["error"]


@pytest.mark.parametrize(
    "kwargs,needle",
    [
        ({"mode": "search", "query": "   "}, "requires a non-empty query"),
        ({"mode": "by_date"}, "at least one of date_from or date_to"),
        ({"mode": "by_date", "date_from": "garbage"}, "Could not parse date_from='garbage'"),
        ({"mode": "by_date", "date_from": "2026-07-21", "date_to": "2026-07-01"},
         "date_from must be on or before date_to"),
    ],
)
async def test_bad_arguments_return_an_actionable_error_dict(monkeypatch, kwargs, needle):
    """Each of these is a shape the LLM produces regularly. None may raise, and each
    must say which argument is wrong — the model's only retry signal."""
    monkeypatch.setattr(htools, "SessionLocal", _forbid_session(htools))

    result = await htools.get_my_posts_impl(
        {"_user_id": UID, "social_connection_id": SCID}, **kwargs
    )

    assert result["success"] is False
    assert needle in result["error"]


@pytest.mark.parametrize("given,effective", [(0, 1), (-3, 1), (500, 20), (7, 7)])
async def test_limit_is_clamped_before_the_query_runs(monkeypatch, given, effective):
    """``limit=500`` is 500 rows of post text into the model's context (and the bill);
    ``limit=0`` is a query that can only return nothing."""
    seen = {}

    def _fetch(user_id, sc_id, mode, limit, df, dt):
        seen["limit"] = limit
        return {"success": True, "mode": mode, "posts": [], "count": 0}

    monkeypatch.setattr(htools, "_fetch_recent_or_by_date", _fetch)

    await htools.get_my_posts_impl(
        {"_user_id": UID, "social_connection_id": SCID}, mode="recent", limit=given
    )

    assert seen["limit"] == effective


async def test_missing_user_id_wins_over_the_no_account_branch(monkeypatch):
    """``_no_account_error`` opens a session to decide between "select" and "connect".
    With no user id there is nothing to look up — reaching it is a wasted query at best
    and a ``UUID(None)`` crash at worst."""
    monkeypatch.setattr(htools, "_no_account_error", _forbid_session(htools))

    result = await htools.get_my_posts_impl({}, mode="recent")

    assert result == {"success": False, "error": "Unable to determine user."}


def _search_state(**kw):
    return {"_user_id": UID, "social_connection_id": SCID, **kw}


async def test_search_with_no_matches_is_a_success_not_an_error(monkeypatch):
    """"I found nothing" and "the search broke" lead to completely different replies.
    An empty result set reported as ``success: False`` makes the agent apologise for
    a failure that did not happen."""
    calls = []

    async def _run_op(name, caller, **kwargs):
        calls.append((name, caller, kwargs))
        return {"items": []}

    monkeypatch.setattr(account_data, "run_op", _run_op)

    result = await htools.get_my_posts_impl(_search_state(), mode="search", query="pricing")

    assert result["success"] is True
    assert result["count"] == 0
    assert result["message"] == "No posts found matching the query."
    assert result["metrics_available"] is False
    # The MCP body, read-only and never refreshing (S2 owns refreshing).
    [(name, caller, kwargs)] = calls
    assert name == "search_posts"
    assert kwargs == {"query": "pricing", "limit": 10, "connection_id": SCID, "refresh": False}
    assert str(caller.user_id) == UID and "postory:import" not in caller.scopes


async def test_search_posts_carry_dates_and_numbers(monkeypatch):
    """"which of my posts about X did best" needs each hit's date
    and counts; a hit without counts says so and carries none."""
    long_text = "pricing " * 60

    async def _run_op(name, caller, **kwargs):
        return {"items": [
            {"text": "pricing tiers", "timestamp": "2026-11-10T09:00:00+00:00", "media_type": "IMAGE",
             "likes": 12, "replies": 3, "reposts": 2, "quotes": 1, "views_available": False},
            {"text": long_text, "timestamp": "2026-11-12T09:00:00+00:00",
             "metrics_available": False},
        ], "limit_reached": True}

    monkeypatch.setattr(account_data, "run_op", _run_op)
    monkeypatch.setattr(htools, "_user_zone", lambda _uid: None)  # no zone known: UTC stays

    result = await htools.get_my_posts_impl(
        _search_state(social_connection_platform="bluesky"), mode="search", query="pricing", limit=2,
    )

    first, second = result["posts"]
    assert first == {
        "post_text": "pricing tiers", "media_type": "IMAGE", "posted_at": "2026-11-10T09:00:00+00:00",
        "metrics_available": True, "likes": 12, "replies": 3, "reposts": 2, "quotes": 1, "engagement": 18,
    }
    assert second["posted_at"] == "2026-11-12T09:00:00+00:00" and second["metrics_available"] is False
    assert "likes" not in second and "engagement" not in second
    assert len(second["post_text"]) <= account_data.TOP_TEXT
    assert result["metrics_available"] is False and result["limit_reached"] is True
    assert "message" not in result


async def test_search_on_a_network_with_no_archive_reads_nothing(monkeypatch):
    async def _run_op(*a, **kw):
        raise AssertionError("LinkedIn has no archive to search")

    monkeypatch.setattr(account_data, "run_op", _run_op)

    result = await htools.get_my_posts_impl(
        _search_state(social_connection_platform="linkedin"), mode="search", query="pricing",
    )

    assert result["success"] is True and result["posts"] == []
    assert result["history_kept"] is False and result["query"] == "pricing"
    assert result["message"].startswith("Postory keeps no post history for LinkedIn accounts")


def test_a_linkedin_channel_says_postory_keeps_no_history_and_records_no_check(monkeypatch):
    """"couldn't find your LinkedIn posts about X" read as a search that
    matched nothing; the tool says Postory keeps no LinkedIn history, and that is no
    "found 0" check for the next turn's digest."""
    class _Owned(_FakeQuery):
        def first(self):
            return SimpleNamespace(platform="linkedin")

    class _Session(_FakeSession):
        def query(self, *a, **kw):
            return _Owned(self.rows)

    monkeypatch.setattr(htools, "SessionLocal", lambda: _Session([_row()] * 3))
    # The paused-channel check reads the user's plan (db.get); this channel is not paused.
    monkeypatch.setattr("app.services.plan_limits.paused_connection_ids", lambda db, uid: set())
    for mode in ("recent", "by_date"):
        payload = htools._fetch_recent_or_by_date(UID, SCID, mode, 5, None, None)
        assert payload["posts"] == [] and payload["total_available"] == 0
        assert payload["history_kept"] is False and payload["mode"] == mode
        assert "no post history for LinkedIn" in payload["message"]

        state = _search_state(social_connection_platform="linkedin")
        htools.record_posts_check(state, mode, payload)
        assert "_last_posts_check" not in state


async def test_search_refusal_and_failure_are_error_dicts_not_raised(monkeypatch):
    """A refused read keeps the tool's error shape; anything else is wrapped —
    an exception here aborts the whole chat turn."""
    async def _refused(*a, **kw):
        raise account_data.AccountDataError("not_found", "No such account.")

    monkeypatch.setattr(account_data, "run_op", _refused)
    result = await htools.get_my_posts_impl(_search_state(), mode="search", query="pricing")
    assert result == {"success": False, "error": "No such account.", "code": "not_found"}

    async def _broken(*a, **kw):
        raise RuntimeError("search backend down")

    monkeypatch.setattr(account_data, "run_op", _broken)
    result = await htools.get_my_posts_impl(_search_state(), mode="search", query="pricing")
    assert result == {"success": False, "error": "Failed to fetch posts: search backend down"}


# --------------------------------------------------------------------------- #
# _fetch_recent_or_by_date payload shaping
# --------------------------------------------------------------------------- #
def test_archive_posts_return_actual_metrics_and_mark_provisional_rows_unavailable():
    dated = datetime(2026, 7, 21, 9, 0, tzinfo=timezone.utc)
    rows = [
        SimpleNamespace(platform_post_id="1890", media_urls=["https://pbs.twimg.com/a.jpg"],
                        text="first", media_type="TEXT", posted_at=dated,
                        likes=12, reposts=3, replies=2, quotes=1, views=900,
                        provisional=False),
        SimpleNamespace(platform_post_id="1891", media_urls=[], text="second", media_type="TEXT", posted_at=dated,
                        likes=0, reposts=0, replies=0, quotes=0, views=0,
                        provisional=True),
    ]

    payload = htools._fetch_x_archive(_FakeSession(rows), SCID, "recent", 5, None, None)

    assert payload["metrics_available"] is False
    assert payload["posts"][0]["metrics_available"] is True
    assert {key: payload["posts"][0][key] for key in ("likes", "reposts", "replies", "quotes", "views")} == {
        "likes": 12, "reposts": 3, "replies": 2, "quotes": 1, "views": 900,
    }
    assert payload["posts"][1]["metrics_available"] is False
    # The id and image count look_at_photo takes for a post's image.
    assert (payload["posts"][0]["id"], payload["posts"][0]["images"]) == ("1890", 1)
    assert "images" not in payload["posts"][1]


def test_an_account_with_no_archive_or_not_the_users_reads_nothing(monkeypatch):
    """
    A connection this user does not
    own (``first()`` is None) never reads any row, even when rows exist."""
    monkeypatch.setattr(htools, "SessionLocal", lambda: _FakeSession([_row()] * 3))

    for mode in ("recent", "by_date"):
        payload = htools._fetch_recent_or_by_date(UID, SCID, mode, 5, None, None)
        assert payload["posts"] == [] and payload["count"] == 0
        assert payload["total_available"] == 0 and payload["metrics_available"] is False
        assert payload["message"] == "No historical posts found for the active account."


def test_consultant_must_not_rank_without_metrics_or_guess_calendar_conversion():
    assert "Rank posts by performance only when the tool returns actual metrics" in GET_MY_POSTS_RULES
    assert "non-Gregorian calendar" in GET_MY_POSTS_RULES


def test_total_available_is_present_on_empty_and_archive_payloads(monkeypatch):
    monkeypatch.setattr(htools, "SessionLocal", lambda: _FakeSession([]))
    empty = htools._fetch_recent_or_by_date(UID, SCID, "by_date", 5, None, None)
    assert empty["count"] == 0 and empty["total_available"] == 0

    rows = [SimpleNamespace(platform_post_id="1", media_urls=None, text="t", media_type="TEXT", posted_at=None, likes=0, reposts=0,
                            replies=0, quotes=0, views=0, provisional=False)] * 25
    archive = htools._fetch_x_archive(_FakeSession(rows), SCID, "recent", 20, None, None, "x")
    assert archive["count"] == 20 and archive["total_available"] == 25
    assert archive["platform"] == "x"
    no_rows = htools._fetch_x_archive(_FakeSession([]), SCID, "by_date", 5, None, None, "x")
    assert no_rows["total_available"] == 0 and no_rows["platform"] == "x"


def test_consultant_answers_how_many_from_total_available():
    assert "answer from `total_available`" in GET_MY_POSTS_RULES
    assert "not necessarily the account's\n  whole history" in GET_MY_POSTS_RULES


async def test_posts_are_dated_in_the_users_local_time(monkeypatch):
    """A post at 23:05 UTC on 11-23 is 11-24 00:05 in Warsaw, the day get_my_performance names."""
    from zoneinfo import ZoneInfo

    async def _run_op(name, caller, **kwargs):
        return {"items": [{"text": "tea", "timestamp": "2026-11-23T23:05:29+00:00", "likes": 0, "replies": 0,
                           "reposts": 0, "quotes": 0}]}

    monkeypatch.setattr(account_data, "run_op", _run_op)
    monkeypatch.setattr(htools, "_user_zone", lambda _uid: ZoneInfo("Europe/Warsaw"))
    result = await htools.get_my_posts_impl(
        _search_state(social_connection_platform="bluesky"), mode="search", query="tea", limit=2,
    )
    assert result["posts"][0]["posted_at"] == "2026-11-24 00:05"
    assert account_data._day("2026-11-23T23:05:29+00:00", ZoneInfo("Europe/Warsaw")) == "2026-11-24"
