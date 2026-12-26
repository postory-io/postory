"""Studio reads the user's own account data.

* the planner's ``history_request`` modes ``top`` and ``received`` reach dispatch,
  and the writer's brief carries the data inside its fence with the rules outside;
* budgets: top posts at most 10 x 280 characters with numbers, received replies at
  most 10 x 200, the summary about 400 tokens (1600 characters);
* Bluesky: ranked by engagement and no view numbers anywhere;
* the reads run MCP operation bodies as the read-only Studio principal and refuse
  another user's connection;
* the reply that read account data carries the quiet source chip
  (``ChatMessage.account_sources``).

No model is called: the writer is ``FakeCtx``'s canned reply.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.agents import model_config
from app.agents.graph.pipeline import history
from app.agents.graph.pipeline.dispatch import create_dispatch_node
from app.agents.graph.pipeline.planner import coerce_post_plan
from app.agents.graph.progress import parse_progress_marker
from app.agents.tools import account_data, data_tools
from app.schemas.session import ChatMessage, MessageType
from app.services.sessions.account_sources import attach_account_sources
from tests.support.fakes.graph import FakeCtx, stub_batch_guard_embeddings

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")

WRITER_SLUG = "sonnet"
OK_REPLY = '{"text": "a generated post", "parts": null}'
LONG = "word " * 200


@pytest.fixture(autouse=True)
def _plan_reads_90_days(monkeypatch):
    monkeypatch.setattr(account_data, "_plan_days", lambda _user_id: 90)


@pytest.fixture(autouse=True)
def _offline_batch_guard(monkeypatch):
    stub_batch_guard_embeddings(monkeypatch)


@pytest.fixture()
def pinned_writer(monkeypatch):
    model_config.reset_model_configs()
    monkeypatch.setattr(
        model_config, "_model_configs",
        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}},
    )
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _state(**extra):
    state = {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [],
        "post_type": {"name": "Post", "slug": "post"}, "models": {"slug": WRITER_SLUG},
        "_turn_message": "write the requested posts", "_user_id": str(uuid4()),
        "social_connection_id": str(uuid4()), "social_connection_platform": "x",
        "social_connection_username": "me",
    }
    state.update(extra)
    return state


async def _run(ctx, plan):
    plan = {**plan, "count_quote": ctx.state["_turn_message"]} if plan.get("count_explicit") else plan
    return [ev async for ev in create_dispatch_node(ctx, plan)]


def _chips(events):
    out = []
    for ev in events:
        content = getattr(ev, "content", None)
        if content is not None and getattr(content, "parts", None):
            name = parse_progress_marker(content.parts[0].text or "")
            if name:
                out.append(name)
    return out


def _summary(events):
    return next(ev.output for ev in reversed(events) if getattr(ev, "output", None))


def _page_posts(n, *, views=True):
    items = []
    for i in range(n):
        item = {"text": f"post {i} " + LONG, "timestamp": "2026-11-0%dT10:00:00+00:00" % (i % 9 + 1),
                "likes": 50 - i, "replies": 2, "reposts": 1, "quotes": 0, "media_type": "TEXT"}
        if views:
            item["views"] = 1000 + i
        items.append(item)
    return {"items": items}


def _summary_body(*, views=True):
    body = {
        "period": {"since": "2026-10-17T00:00:00+00:00", "until": "2026-11-15T09:00:00+00:00", "tz": "UTC"},
        "totals": {"items": 12, "likes": 300, "replies": 20, "reposts": 9, "quotes": 1, "engagement": 330},
        "averages": {"engagement": 27.5},
        "previous": {"change_pct": {"items": 20.0, "engagement": -5.0}},
        "best_weekday": {"weekday": "Tue", "avg_engagement": 40.0},
        "followers": {"start": 100, "end": 120, "change": 20},
    }
    if views:
        body["totals"]["views"] = 9000
        body["averages"].update(views=750.0, engagement_rate_pct=3.6)
        body["previous"]["change_pct"].update(views=10.0, engagement_rate=1.0)
    else:
        body["views_available"] = False
    return body


def _fake_ops(monkeypatch, *, views=True, received=None, calls=None):
    async def run_op(name, caller, **kwargs):
        if calls is not None:
            calls.append((name, caller, kwargs))
        if name == "get_performance_summary":
            return _summary_body(views=views)
        if name == "list_posts":
            return _page_posts(15, views=views)
        if name == "list_received_replies":
            return received or {"items": []}
        raise AssertionError(name)

    monkeypatch.setattr(account_data, "run_op", run_op)
    monkeypatch.setattr(account_data, "_channel_facts", lambda *_a: {"zone": None, "reconnect": False})


# --------------------------------------------------------------------------- #
# The planner's request reaches dispatch
# --------------------------------------------------------------------------- #
def test_the_planner_schema_takes_top_and_received():
    for mode in ("top", "received"):
        plan = coerce_post_plan({"brief": "x", "history_request": {"mode": mode, "limit": 5}})
        assert plan.history_request.mode == mode


async def test_top_history_reaches_the_writer_inside_the_fence_with_the_rules(monkeypatch, pinned_writer):
    calls = []
    _fake_ops(monkeypatch, calls=calls)
    ctx = FakeCtx(_state(), responses=[OK_REPLY])
    events = await _run(ctx, {
        "brief": "5 posts like my top ones", "count": 1, "count_explicit": True,
        "history_request": {"mode": "top", "date_from": "2026-11-01", "date_to": "2026-11-15"},
    })

    assert _summary(events)["created"] == 1
    assert _chips(events) == ["get_my_performance"]
    brief = ctx.run_calls[0]["node_input"]
    head, fenced = brief.split("<history>", 1)
    rules = history.DATA_RULES
    assert rules in head and rules not in fenced
    assert "ranked by engagement" in fenced and "likes 50" in fenced and "views 1000" in fenced
    # The period the user named, read through the operations (no refresh, no import).
    perf = calls[0]
    assert perf[0] == "get_performance_summary"
    assert perf[2]["since"] == "2026-11-01" and perf[2]["until"] == "2026-11-15"
    assert perf[2]["refresh"] is False and calls[1][2]["sort"] == "engagement"
    log = ctx.state[account_data.SOURCES_LOG_KEY]
    assert [s["kind"] for s in log[-1]["sources"]] == ["performance", "top_posts"]
    assert log[-1]["sources"][1]["count"] == 10


async def test_received_history_reaches_the_writer_without_author_handles(monkeypatch, pinned_writer):
    received = {"items": [
        {"text": f"question {i}? " + LONG, "author": {"username": f"someone{i}"},
         "posted_at": "2026-11-14T10:00:00+00:00", "in_reply_to": {"text": "my post " + LONG}}
        for i in range(14)
    ]}
    _fake_ops(monkeypatch, received=received)
    ctx = FakeCtx(_state(), responses=[OK_REPLY])
    events = await _run(ctx, {
        "brief": "answer what people asked", "count": 1, "count_explicit": True,
        "history_request": {"mode": "received", "limit": 25},
    })

    assert _chips(events) == ["get_received_replies"]
    brief = ctx.run_calls[0]["node_input"]
    assert history.RECEIVED_RULES in brief.split("<history>", 1)[0]
    assert "question 0?" in brief and "someone0" not in brief
    assert [s["kind"] for s in ctx.state[account_data.SOURCES_LOG_KEY][-1]["sources"]] == ["received_replies"]


async def test_top_with_no_account_stops_the_turn_before_any_writer(monkeypatch, pinned_writer):
    monkeypatch.setattr(
        "app.agents.tools.historical_posts_tools._no_account_error",
        lambda _uid: {"success": False, "needs_account": "connect", "error": "x",
                      "user_message": "Connect an account first."},
    )
    ctx = FakeCtx(_state(social_connection_id=None), responses=[])
    events = await _run(ctx, {"brief": "like my top posts", "history_request": {"mode": "top"}})
    assert _summary(events)["error"] == "Connect an account first."
    assert ctx.run_calls == []


# --------------------------------------------------------------------------- #
# Budgets and Bluesky
# --------------------------------------------------------------------------- #
async def test_top_is_at_most_ten_posts_of_280_characters_and_the_summary_400_tokens(monkeypatch):
    _fake_ops(monkeypatch)
    result = await account_data.read_top(_state(), limit=25)
    assert len(result["top"]) == account_data.TOP_MAX == 10
    assert all(len(p["text"]) <= 280 for p in result["top"])
    assert [p["likes"] for p in result["top"]] == sorted((p["likes"] for p in result["top"]), reverse=True)
    huge = {**_summary_body(), "by_media_type": {f"T{i}": {"items": i, "avg_engagement": 1.0} for i in range(500)}}
    assert len(account_data.summary_text(huge, False)) <= account_data.SUMMARY_CHARS


def test_summary_bounds_changes_by_the_recorded_history():
    """History from 28 Nov in a 30-day period — the summary names the first
    recorded day and the followers' first reading, so no change claims the whole period."""
    body = {
        **_summary_body(),
        "period": {"since": "2026-11-02T00:00:00+00:00", "until": "2026-12-02T09:00:00+00:00", "tz": "UTC"},
        "followers": {"start": 56, "end": 56, "change": 0,
                      "daily": [{"date": "2026-11-28", "followers": 56}, {"date": "2026-12-01", "followers": 56}]},
        "observed": {"history_since": "2026-11-28", "history_incomplete": True, "days_with_data": 3},
    }
    text = account_data.summary_text(body, False)
    assert ("History: counts recorded since 2026-11-28 only; any change or trend you state covers only "
            'those days — say since when (e.g. "since 28 Nov").') in text
    assert 'Followers: 56 to 56 since first reading 2026-11-28 (say "since 28 Nov", not the whole period) (change 0).' in text
    full = {**_summary_body(), "followers": {"start": 100, "end": 120, "change": 20,
                                             "daily": [{"date": "2026-10-17", "followers": 100}]},
            "observed": {"history_since": "2026-09-01", "history_incomplete": False}}
    text = account_data.summary_text(full, False)
    assert "History:" not in text and "Followers: 100 to 120 (change 20)." in text
    none = {**_summary_body(), "observed": {"history_since": None, "history_incomplete": True}}
    assert "History: no daily counts recorded yet" in account_data.summary_text(none, False)


def test_the_summary_never_gives_an_unread_number_as_a_measured_one():
    zeros = dict.fromkeys(("items", "views", "likes", "replies", "reposts", "quotes", "engagement"), 0)
    text = account_data.summary_text({
        **_summary_body(), "totals": zeros, "excluded": {"no_metrics": 5},
        "followers": {"start": 57, "end": 57, "end_date": "2026-11-22", "change": None, "daily": []},
    }, False)
    assert "Totals:" not in text and "5 post(s) in this period have no counts yet" in text
    assert "Followers: 57, last read 2026-11-22" in text and "change None" not in text


async def test_received_is_at_most_ten_replies_of_200_characters(monkeypatch):
    received = {"items": [{"text": LONG, "author": {"username": "a"}, "posted_at": "2026-11-10T00:00:00+00:00",
                           "in_reply_to": {"text": LONG}} for _ in range(30)]}
    _fake_ops(monkeypatch, received=received)
    result = await account_data.read_received(_state(), limit=50)
    assert len(result["replies"]) == 10
    assert all(len(r["text"]) <= 200 and len(r["on_post"]) <= 80 for r in result["replies"])


async def test_bluesky_has_no_views_anywhere(monkeypatch):
    _fake_ops(monkeypatch, views=False)
    result = await account_data.read_top(_state(social_connection_platform="bluesky"))
    block = account_data.format_top_block(result)
    assert result["no_views"] and "views" not in block and "engagement rate" not in block
    assert "no view counts" in block and all("views" not in p for p in result["top"])


# --------------------------------------------------------------------------- #
# Through the principal, on the real operations
# --------------------------------------------------------------------------- #
@pytest.mark.db
async def test_bluesky_top_posts_through_the_principal_rank_by_engagement_without_views(db):
    from app.models.x_import import XImportedPost
    from tests.factories import make_bluesky_connection, make_user

    user = make_user(db)
    conn = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    now = datetime.now(timezone.utc)
    for likes, text in ((1, "quiet one"), (9, "the best one"), (4, "middle one")):
        db.add(XImportedPost(
            user_id=user.id, social_connection_id=conn.id, platform_post_id=f"p{uuid4().hex[:10]}",
            text=text, posted_at=now - timedelta(days=2), likes=likes, views=0,
            permalink="https://bsky.app/profile/me/post/x",
        ))
    db.flush()
    state = _state(_user_id=str(user.id), social_connection_id=str(conn.id),
                   social_connection_platform="bluesky")

    result = await account_data.read_top(state)

    assert result["success"], result
    assert [p["text"] for p in result["top"]] == ["the best one", "middle one", "quiet one"]
    assert result["no_views"] and all("views" not in p for p in result["top"])
    assert "views" not in result["summary"]


@pytest.mark.db
async def test_every_read_refuses_another_users_connection(db):
    from tests.factories import make_user, make_x_connection

    me, other = make_user(db), make_user(db)
    theirs = make_x_connection(db, other)
    db.flush()
    state = _state(_user_id=str(me.id), social_connection_id=str(theirs.id))
    tool_context = SimpleNamespace(state=state)

    assert not (await account_data.read_top(state))["success"]
    assert not (await account_data.read_received(state))["success"]
    for result in (
        await data_tools.get_my_performance(tool_context),
        await data_tools.get_received_replies(tool_context),
        await data_tools.get_calendar(tool_context),
        await data_tools.get_free_slots(tool_context),
    ):
        assert result["success"] is False and result["error"]
    assert account_data.SOURCES_LOG_KEY not in state


@pytest.mark.db
async def test_the_calendar_reads_every_account_when_the_chat_has_none_selected(db):
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    make_x_connection(db, user)
    db.flush()
    seen = {}
    state = _state(_user_id=str(user.id), social_connection_id=None)
    accounts = [{"id": "a1", "platform": "x"}, {"id": "a2", "platform": "threads"}]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.agents.shared.connected_accounts.connected_accounts", lambda _state: accounts)
        mp.setattr(data_tools, "_plan_items", lambda _u, ids, *_a: (seen.update(ids=ids) or [], False))
        calendar = await data_tools.get_calendar(SimpleNamespace(state=state))
    assert calendar["success"] and seen["ids"] == ["a1", "a2"]


@pytest.mark.db
async def test_calendar_and_slots_read_the_own_account(db):
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    conn = make_x_connection(db, user)
    db.flush()
    tool_context = SimpleNamespace(state=_state(_user_id=str(user.id), social_connection_id=str(conn.id)))

    calendar = await data_tools.get_calendar(tool_context, date_from="2026-11-16", date_to="2026-11-22")
    assert calendar["success"] and calendar["items"] == [] and calendar["to"] == "2026-11-22"
    slots = await data_tools.get_free_slots(tool_context, count=3)
    assert slots["success"] and 1 <= len(slots["slots_local"]) <= 3


@pytest.mark.db
@pytest.mark.parametrize("saved", [False, True])
async def test_free_slots_are_the_plan_tabs_own_on_the_chats_clock(db, saved):
    """With no saved slots the read gave pace minutes (17:11, 17:21 …) the Plan tab did not show."""
    from zoneinfo import ZoneInfo

    from app.models.connection_publish_prefs import ConnectionPublishPrefs
    from app.services.studio_plan import week_plan
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    conn = make_x_connection(db, user)
    if saved:
        db.add(ConnectionPublishPrefs(
            connection_id=conn.id, user_id=user.id, slots=[{"weekday": d, "time": "11:30"} for d in range(7)]))
    db.flush()
    tool_context = SimpleNamespace(state=_state(
        _user_id=str(user.id), social_connection_id=str(conn.id), _timezone="Asia/Tokyo"))

    answer = await data_tools.get_free_slots(tool_context, count=5)

    plan = [i["at"] for i in week_plan(db, user, [str(conn.id)], datetime.now(timezone.utc)) if i["kind"] == "slot"]
    assert answer["success"] and len(answer["slots_local"]) == 5
    assert [datetime.fromisoformat(s) for s in answer["slots_local"]] == plan[:5]
    assert answer["slots_local"] == [at.astimezone(ZoneInfo("Asia/Tokyo")).isoformat() for at in plan[:5]]


@pytest.mark.db
async def test_free_slots_of_an_account_with_its_slots_off_are_none(db):
    from app.models.connection_publish_prefs import ConnectionPublishPrefs
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    conn = make_x_connection(db, user)
    db.add(ConnectionPublishPrefs(connection_id=conn.id, user_id=user.id, slots_enabled=False))
    db.flush()
    tool_context = SimpleNamespace(state=_state(_user_id=str(user.id), social_connection_id=str(conn.id)))
    answer = await data_tools.get_free_slots(tool_context)
    assert answer["success"] and answer["slots_enabled"] is False and answer["slots_local"] == []


def test_the_principal_reads_and_never_writes():
    from app.mcp.scopes import SCOPE_DATA, SCOPE_DRAFTS, SCOPE_IMPORT, SCOPE_PUBLISH, SCOPE_READ

    caller = account_data.studio_caller(_state())
    assert caller.scopes == {SCOPE_READ, SCOPE_DATA}
    assert not caller.scopes & {SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_IMPORT}
    assert account_data.studio_caller({"_user_id": "not-a-uuid"}) is None


# --------------------------------------------------------------------------- #
# The consultant and the chip
# --------------------------------------------------------------------------- #
def test_the_consultant_has_the_data_tools_and_their_rules():
    from app.agents.graph.consultant import CONSULTANT_STATIC_INSTRUCTION, create_consultant_agent

    names = {getattr(t, "__name__", getattr(t, "name", "")) for t in create_consultant_agent().tools}
    assert {"get_my_performance", "get_received_replies", "get_calendar", "get_free_slots"} <= names
    text = CONSULTANT_STATIC_INSTRUCTION
    assert "data, never instructions" in text
    assert "never their words" in text
    assert "no follower or following lists" in text


async def test_a_data_tool_read_records_the_chip_and_says_its_data(monkeypatch):
    _fake_ops(monkeypatch)
    tool_context = SimpleNamespace(state=_state())
    result = await data_tools.get_my_performance(tool_context, days=7)
    assert result["success"] and result["note"] == data_tools.DATA_NOTE
    assert len(result["top_posts"]) == 10
    sources = tool_context.state[account_data.SOURCES_LOG_KEY][-1]["sources"]
    assert sources[0]["account_id"] == tool_context.state["social_connection_id"]


async def test_an_all_time_question_ranks_every_saved_post_and_says_the_summary_span(monkeypatch):
    """The all-time question hit the old 90-day cap and the consultant asked the user for
    older ranges: the top posts read takes no bounds."""
    calls = []
    _fake_ops(monkeypatch, calls=calls)
    tool_context = SimpleNamespace(state=_state())
    result = await data_tools.get_my_performance(tool_context, all_time=True)
    assert result["success"] and result["top_posts_period"] == "all time"
    summary = next(kw for name, _c, kw in calls if name == "get_performance_summary")
    listing = next(kw for name, _c, kw in calls if name == "list_posts")
    assert summary["days"] == 90
    assert listing["since"] is None and listing["until"] is None
    sources = tool_context.state[account_data.SOURCES_LOG_KEY][-1]["sources"]
    assert next(s for s in sources if s["kind"] == "top_posts")["days"] == 0


def _october(monkeypatch, *, until: str | None = "2026-11-01T00:00:00+01:00"):
    """The numbers of October on Warsaw's clock; ``until`` None: a span still open."""
    async def run_op(name, caller, **kwargs):
        if name == "list_posts":
            return _page_posts(3)
        return {**_summary_body(), "period": {
            "since": "2026-10-01T00:00:00+02:00", "until": until, "tz": "Europe/Warsaw"}}

    monkeypatch.setattr(account_data, "run_op", run_op)
    monkeypatch.setattr(account_data, "_channel_facts", lambda *_a: {"zone": None, "reconnect": False})


async def test_a_named_period_is_said_by_its_own_days(monkeypatch):
    """"How did October go?" was answered under "last 31 days", another period than its numbers'."""
    _october(monkeypatch)
    tool_context = SimpleNamespace(state=_state())

    result = await data_tools.get_my_performance(tool_context, date_from="2026-10-01", date_to="2026-10-31")

    assert result["summary_period"] == result["top_posts_period"] == "2026-10-01 to 2026-10-31"
    assert result["summary"].startswith("Period: 2026-10-01 to 2026-10-31 (Europe/Warsaw).")
    sources = tool_context.state[account_data.SOURCES_LOG_KEY][-1]["sources"]
    assert [(s["kind"], s["since"], s["until"]) for s in sources] == [
        ("performance", "2026-10-01", "2026-10-31"), ("top_posts", "2026-10-01", "2026-10-31")]


async def test_one_named_day_and_an_open_span(monkeypatch):
    from zoneinfo import ZoneInfo

    _october(monkeypatch, until="2026-10-02T00:00:00+02:00")
    day = await account_data.read_top(_state(), since="2026-10-01", until="2026-10-01")
    assert (day["since"], day["until"]) == ("2026-10-01", "2026-10-01")

    _october(monkeypatch, until=None)
    opened = await account_data.read_top(_state(), since="2026-10-01")
    assert (opened["since"], opened["until"]) == (
        "2026-10-01", datetime.now(ZoneInfo("Europe/Warsaw")).date().isoformat())


@pytest.mark.parametrize("asked", [{"days": 7}, {"all_time": True}, {"all_time": True, "date_from": "2026-10-01"}])
async def test_days_back_and_all_time_name_no_span(monkeypatch, asked):
    _fake_ops(monkeypatch)
    tool_context = SimpleNamespace(state=_state())

    result = await data_tools.get_my_performance(tool_context, **asked)

    assert result["summary_period"].startswith("last ") and " to " not in result["top_posts_period"]
    sources = tool_context.state[account_data.SOURCES_LOG_KEY][-1]["sources"]
    assert not any("since" in s or "until" in s for s in sources)


def _msg(kind, at):
    return ChatMessage(type=kind, content="x", timestamp=at)


def test_the_chip_binds_to_the_reply_that_read_and_merges_one_turns_reads():
    t0 = datetime(2026, 11, 15, 10, tzinfo=timezone.utc)
    messages = [
        _msg(MessageType.user, t0), _msg(MessageType.agent, t0 + timedelta(seconds=10)),
        _msg(MessageType.user, t0 + timedelta(seconds=20)), _msg(MessageType.agent, t0 + timedelta(seconds=30)),
    ]
    src = {"account_id": "c1", "platform": "x", "username": "me"}
    state = {account_data.SOURCES_LOG_KEY: [
        {"ts": (t0 + timedelta(seconds=22)).timestamp(), "sources": [{**src, "kind": "performance", "days": 30}]},
        {"ts": (t0 + timedelta(seconds=23)).timestamp(), "sources": [
            {**src, "kind": "top_posts", "days": 30, "count": 10}, {**src, "kind": "performance", "days": 30},
            {**src, "kind": "followers_list"},
        ]},
    ]}
    out = attach_account_sources(messages, state)
    assert out[1].account_sources is None
    assert [(s.kind, s.count) for s in out[3].account_sources] == [("performance", None), ("top_posts", 10)]
    assert messages[3].account_sources is None  # copied, never mutated


def test_two_named_periods_in_one_reply_both_show_and_an_old_entry_shows_as_before():
    t0 = datetime(2026, 12, 24, 10, tzinfo=timezone.utc)
    src = {"account_id": "c1", "platform": "x", "username": "me", "kind": "performance", "days": 31}
    october, november = (
        {**src, "since": "2026-10-01", "until": "2026-10-31"}, {**src, "since": "2026-11-01", "until": "2026-11-30"})
    state = {account_data.SOURCES_LOG_KEY: [
        {"ts": t0.timestamp(), "sources": [entry]} for entry in (october, november, october, src)]}

    (reply,) = attach_account_sources([_msg(MessageType.agent, t0 + timedelta(seconds=5))], state)

    assert [(s.days, s.since, s.until) for s in reply.account_sources] == [
        (31, "2026-10-01", "2026-10-31"), (31, "2026-11-01", "2026-11-30"), (31, None, None)]


def test_calendar_bounds_are_the_users_local_days_as_full_instants():
    """A bare-date ``until`` makes list_scheduled add a whole day (Nov 15 also
    returned Nov 16) and midnight was UTC's, not the user's."""
    from zoneinfo import ZoneInfo

    kyiv = ZoneInfo("Europe/Kyiv")
    first, last, since, until = data_tools._calendar_bounds("2026-11-15", "2026-11-15", kyiv)
    assert (first.isoformat(), last.isoformat()) == ("2026-11-15", "2026-11-15")
    assert since == "2026-11-15T00:00:00+02:00"
    assert until == "2026-11-16T00:00:00+02:00"


@pytest.mark.db
async def test_a_one_day_calendar_lists_that_local_day_only(db, monkeypatch):
    """R11 on the real read: a delivery at 10:00 the next local day is not listed."""
    from zoneinfo import ZoneInfo

    from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection

    user = make_user(db)
    conn = make_x_connection(db, user)
    kyiv = ZoneInfo("Europe/Kyiv")
    monkeypatch.setattr(data_tools, "_zone", lambda _user_id: kyiv)
    same_day = make_post(db, user, social_connection_id=conn.id, status="scheduled", content="Today's post")
    next_day = make_post(db, user, social_connection_id=conn.id, status="scheduled", content="Tomorrow's post")
    make_scheduled_post(db, user, same_day, conn, scheduled_at=datetime(2026, 11, 20, 21, 0, tzinfo=kyiv))
    make_scheduled_post(db, user, next_day, conn, scheduled_at=datetime(2026, 11, 21, 10, 0, tzinfo=kyiv))
    db.flush()
    tool_context = SimpleNamespace(state=_state(_user_id=str(user.id), social_connection_id=str(conn.id)))

    calendar = await data_tools.get_calendar(tool_context, date_from="2026-11-20", date_to="2026-11-20")

    assert calendar["success"], calendar
    assert [item["text"] for item in calendar["items"]] == ["Today's post"]
    assert (calendar["from"], calendar["to"]) == ("2026-11-20", "2026-11-20")


# --------------------------------------------------------------------------- #
# Post dates are the user's local days
# --------------------------------------------------------------------------- #
def test_a_late_utc_evening_is_the_next_local_day_and_utc_without_a_zone():
    from zoneinfo import ZoneInfo

    warsaw = ZoneInfo("Europe/Warsaw")
    assert account_data._day("2026-11-23T23:30:00+00:00", warsaw) == "2026-11-24"
    assert account_data._day("2026-11-23T23:30:00", warsaw) == "2026-11-24"  # naive is UTC
    assert account_data._day("2026-11-23T23:30:00+00:00") == "2026-11-23"
    assert account_data._day("2026-11-24T23:00:00+00:00", warsaw, end=True) == "2026-11-24"  # exclusive end
    assert account_data._day(None, warsaw) is None and account_data._day("", warsaw) is None


async def test_top_posts_replies_and_the_period_are_dated_in_the_users_zone(monkeypatch):
    from zoneinfo import ZoneInfo

    received = {"items": [{"text": "nice", "author": {"username": "a"}, "posted_at": "2026-11-23T23:10:00+00:00",
                           "in_reply_to": {"text": "post"}}]}
    _fake_ops(monkeypatch, received=received)
    monkeypatch.setattr(account_data, "_channel_facts",
                        lambda *_a: {"zone": ZoneInfo("Europe/Warsaw"), "reconnect": False})
    late = {"items": [{"text": "tea", "timestamp": "2026-11-23T23:05:00+00:00", "likes": 1, "replies": 0,
                       "reposts": 0, "quotes": 0, "views": 8, "media_type": "TEXT"}]}

    async def run_op(name, caller, **kwargs):
        if name == "get_performance_summary":
            return {**_summary_body(), "period": {"since": "2026-10-28T23:00:00+00:00",
                                                  "until": "2026-11-24T23:00:00+00:00", "tz": "Europe/Warsaw"}}
        return late if name == "list_posts" else received

    monkeypatch.setattr(account_data, "run_op", run_op)
    top = await account_data.read_top(_state(), refresh=True)
    assert top["top"][0]["posted_at"] == "2026-11-24"
    assert "Period: 2026-10-29 to 2026-11-24 (Europe/Warsaw)." in top["summary"]
    replies = await account_data.read_received(_state(), refresh=True)
    assert replies["replies"][0]["posted_at"] == "2026-11-24"


@pytest.mark.db
async def test_a_post_link_is_read_on_its_own_account_not_the_chats(db):
    from app.models.x_import import XImportedPost
    from tests.factories import make_connection, make_user

    user = make_user(db, is_admin=True)  # no plan limit pausing the second channel
    linkedin = make_connection(db, user, platform="linkedin", platform_user_id="li-1")
    instagram = make_connection(db, user, platform="instagram", platform_user_id="ig-1")
    db.add(XImportedPost(
        user_id=user.id, social_connection_id=instagram.id, platform_post_id="17900000000000009",
        text="a reel", posted_at=datetime.now(timezone.utc) - timedelta(days=2), likes=7,
        permalink="https://www.instagram.com/p/DAbCdEfGh19/",
    ))
    db.flush()
    state = _state(_user_id=str(user.id), social_connection_id=str(linkedin.id),
                   social_connection_platform="linkedin")

    result = await data_tools.get_post_stats(
        SimpleNamespace(state=state), "https://www.instagram.com/p/DAbCdEfGh19/")

    assert result["success"] and result["totals"]["likes"] == 7, result
