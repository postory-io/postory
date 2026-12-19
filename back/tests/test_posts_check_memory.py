"""Only the latest same-account get_my_posts metadata survives into a later chat turn."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.summaries import (
    build_consultant_payload,
    build_posts_check_digest,
    build_posts_consult_payload,
)
from app.agents.tools import historical_posts_tools

pytestmark = pytest.mark.unit


def _state(**extra):
    state = {
        "social_connection_id": "connection-1",
        "social_connection_platform": "threads",
        "social_connection_username": "user_demo42",
        "_turn_tail": "Assistant: I found no imported posts.",
        "_turn_message": "Are you sure?",
    }
    state.update(extra)
    return state


def _check(**extra):
    check = {
        "connection_id": "connection-1", "platform": "threads",
        "username": "user_demo42", "mode": "recent", "query": "",
        "date_from": "", "date_to": "", "limit": 10, "count": 0,
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    check.update(extra)
    return check


async def test_successful_empty_posts_check_records_only_bounded_metadata(monkeypatch):
    async def empty(_state, _mode, **_kwargs):
        return {"success": True, "posts": [], "count": 0, "mode": "recent"}

    monkeypatch.setattr(historical_posts_tools, "get_my_posts_impl", empty)
    state = _state()
    result = await historical_posts_tools.get_my_posts(
        "recent", SimpleNamespace(state=state), limit=10,
    )

    assert result["count"] == 0
    fact = state["_last_posts_check"]
    assert (fact["connection_id"], fact["mode"], fact["limit"], fact["count"]) == (
        "connection-1", "recent", 10, 0,
    )
    assert datetime.fromisoformat(fact["ts"]).tzinfo is not None
    assert "posts" not in fact and "post_text" not in str(fact)


async def test_posts_check_does_not_copy_fetched_post_text_into_state(monkeypatch):
    async def found(_state, _mode, **_kwargs):
        return {"success": True, "posts": [{"post_text": "private imported post"}], "count": 1}

    monkeypatch.setattr(historical_posts_tools, "get_my_posts_impl", found)
    state = _state()
    await historical_posts_tools.get_my_posts("recent", SimpleNamespace(state=state))

    assert state["_last_posts_check"]["count"] == 1
    assert "private imported post" not in str(state["_last_posts_check"])


def test_recent_same_account_check_is_scoped_to_saved_posts():
    state = _state(_last_posts_check=_check())
    payload = build_posts_consult_payload(state)

    assert "Threads (@user_demo42)" in payload
    assert "up to 10 most recent saved posts" in payload
    assert "found 0" in payload
    assert "get_my_posts(" not in payload
    assert "mode=" not in payload
    assert "limit=" not in payload
    assert "the posts Postory has saved for that account" in payload
    assert "not everything on the platform" in payload


@pytest.mark.parametrize("change,fragment", [
    ({"mode": "search", "query": "onboarding"}, "about 'onboarding'"),
    ({"mode": "by_date", "date_from": "2026-10-01"}, "from 2026-10-01"),
    ({"mode": "by_date", "date_from": "2026-10-01", "date_to": "2026-10-20"}, "from 2026-10-01 to 2026-10-20"),
])
def test_earlier_check_scope_uses_plain_language(change, fragment):
    digest = build_posts_check_digest(_state(_last_posts_check=_check(**change)))
    assert fragment in digest
    assert "up to 10 saved posts" in digest
    assert "get_my_posts(" not in digest and "mode=" not in digest


@pytest.mark.parametrize("change", [
    {"social_connection_id": "connection-2"},
    {"social_connection_id": None},
    {"_last_posts_check": _check(ts=(datetime.now(timezone.utc) - timedelta(hours=25)).isoformat())},
])
def test_other_account_or_expired_check_is_hidden(change):
    state = _state(_last_posts_check=_check())
    state.update(change)
    assert build_posts_check_digest(state) == ""
    assert "Earlier own-post check" not in build_consultant_payload(state)


def test_no_prior_check_keeps_consultant_payload_exactly_as_before():
    state = _state()
    assert build_consultant_payload(state) == (
        "Recent conversation:\nAssistant: I found no imported posts.\n\nUser message: Are you sure?"
    )


def test_failed_check_keeps_earlier_fact_and_successful_pipeline_check_records_no_content():
    state = _state(_last_posts_check=_check(count=3))
    historical_posts_tools.record_posts_check(state, "recent", {"success": False}, limit=10)
    assert state["_last_posts_check"]["count"] == 3

    historical_posts_tools.record_posts_check(
        state, "search",
        {"success": True, "count": 1, "posts": [{"post_text": "private example"}]},
        query="onboarding", limit=40,
    )
    fact = state["_last_posts_check"]
    assert (fact["mode"], fact["query"], fact["limit"], fact["count"]) == (
        "search", "onboarding", 20, 1,
    )
    assert "private example" not in str(fact)


async def test_total_available_and_platform_survive_into_the_digest(monkeypatch):
    async def capped(_state, _mode, **_kwargs):
        return {"success": True, "posts": [{"post_text": "p"}] * 20, "count": 20,
                "total_available": 57, "platform": "x"}

    monkeypatch.setattr(historical_posts_tools, "get_my_posts_impl", capped)
    state = _state()
    await historical_posts_tools.get_my_posts(
        "by_date", SimpleNamespace(state=state), limit=20, date_from="2026-09-01",
    )

    fact = state["_last_posts_check"]
    assert (fact["count"], fact["total_available"], fact["platform"]) == (20, 57, "x")
    digest = build_posts_check_digest(state)
    assert "found 20 (of 57 stored posts in total that match)" in digest


def test_digest_without_a_total_keeps_its_old_wording():
    digest = build_posts_check_digest(_state(_last_posts_check=_check(count=4)))
    assert "found 4. " in digest and "in total" not in digest
