"""Chat data questions refresh the channel by the phase-1 rule.

What each case pins (the account-data phase 2 plan, rules 1-2, stage S2):

* a chat read of data over an hour old starts ONE refresh as ``trigger="chat"``
  (1-credit hold) — even with AI apps paused and AI-app writes off; an AI app's
  read stays ``trigger="mcp"`` and a paused user's AI app starts nothing;
* ``gates.require_in_app_writer`` checks the user state and skips the AI-app
  switches; ``require_writer`` is unchanged;
* ``refresh_channel``: the hour's cache (0, no row), joining a live run (0, no
  row), a new run (``chat``), and its refusals as codes — ``refresh_not_supported``
  (LinkedIn), ``reconnect`` (a dead Threads login), ``credit_limit`` (Buy credits);
* a charge is stated once per run; the freshness facts read the block; the chip
  carries ``refreshed_at``; writing posts keeps the read-only principal.

No model is called. The tools open their own ``SessionLocal``; under the harness
that is a savepoint on this test's connection.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.agents.tools import account_data, data_tools
from app.mcp import auto_refresh, import_runs_ops
from app.mcp.auth import McpCaller
from app.mcp.errors import Denied
from app.mcp.gates import require_in_app_writer, require_writer
from app.mcp.scopes import SCOPE_DATA, SCOPE_IMPORT, SCOPE_READ
from app.models.x_import import XImportRun
from app.services.x_data import runs
from tests.factories import (
    make_credit_purchase,
    make_linkedin_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")

@pytest.fixture(autouse=True)
def _plan_reads_90_days(monkeypatch):
    monkeypatch.setattr(account_data, "_plan_days", lambda _user_id: 90)

NOW = datetime.now(timezone.utc)


@pytest.fixture()
def no_enqueue(monkeypatch):
    from app.tasks import x_import

    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)


@pytest.fixture()
def no_wait(monkeypatch):
    """No worker runs here: the reads and refresh_channel return at once."""
    monkeypatch.setattr(auto_refresh.settings, "mcp_auto_refresh_enabled", True)
    monkeypatch.setattr(auto_refresh.settings, "mcp_auto_refresh_wait_seconds", 0)
    monkeypatch.setattr(import_runs_ops, "MAX_WAIT_S", 0)


@pytest.fixture()
def owner(db, fake_redis):  # noqa: F811
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    return user, connection


def _state(user, connection, **extra):
    return {
        "_user_id": str(user.id), "social_connection_id": str(connection.id),
        "social_connection_platform": connection.platform,
        "social_connection_username": connection.platform_username, **extra,
    }


def _landed(db, connection, *, minutes_ago: int, trigger: str = "user") -> XImportRun:
    started = NOW - timedelta(minutes=minutes_ago)
    run = XImportRun(
        id=uuid.uuid4(), user_id=connection.user_id, social_connection_id=connection.id,
        kind="refresh", trigger=trigger, status="completed", progress_pct=100,
        requested_posts=0, requested_replies=0, requested_received_replies=0,
        credit_budget=Decimal(1), credits_charged=Decimal(1),
        created_at=started, started_at=started, completed_at=started + timedelta(minutes=1),
        result_json={"streams": ["posts"]},
    )
    db.add(run)
    db.commit()
    return run


def _runs(db, connection) -> list[XImportRun]:
    db.expire_all()
    return db.query(XImportRun).filter(XImportRun.social_connection_id == connection.id).all()


def _pause_ai_apps(db, user):
    user.mcp_access_paused_at = NOW
    db.commit()


def _ai_app(user):
    return McpCaller(user_id=user.id, is_admin=False, scopes=frozenset({SCOPE_READ, SCOPE_DATA, SCOPE_IMPORT}))


# --------------------------------------------------------------------------- #
# trigger=chat vs mcp, and the in-app gate
# --------------------------------------------------------------------------- #
@pytest.mark.db
async def test_an_ai_app_read_is_mcp_and_a_paused_users_app_starts_nothing(db, owner, no_enqueue, no_wait):
    user, connection = owner
    _landed(db, connection, minutes_ago=90)
    _pause_ai_apps(db, user)
    assert await auto_refresh.refresh_before_read(_ai_app(user), connection.id, ("posts",)) is None
    assert len(_runs(db, connection)) == 1

    user.mcp_access_paused_at = None
    db.commit()
    outcome = await auto_refresh.refresh_before_read(_ai_app(user), connection.id, ("posts",))
    assert outcome["running"] is True
    assert [r.trigger for r in _runs(db, connection) if r.status != "completed"] == ["mcp"]


@pytest.mark.db
def test_the_in_app_gate_skips_the_ai_app_switches_and_keeps_the_user_state(db, owner, monkeypatch):
    user, _connection = owner
    _pause_ai_apps(db, user)
    monkeypatch.setattr(auto_refresh.settings, "mcp_writes_enabled", False)
    paused_app = McpCaller(user_id=user.id, is_admin=False, grant_paused=True)

    assert require_in_app_writer(db, paused_app).id == user.id
    with pytest.raises(Denied) as raised:
        require_writer(db, paused_app)
    assert raised.value.code == "writes_disabled"
    monkeypatch.setattr(auto_refresh.settings, "mcp_writes_enabled", True)
    with pytest.raises(Denied) as raised:
        require_writer(db, paused_app)
    assert raised.value.code == "access_paused"

    user.is_email_verified = False
    db.commit()
    with pytest.raises(Denied) as raised:
        require_in_app_writer(db, paused_app)
    assert raised.value.code == "email_unverified"


# --------------------------------------------------------------------------- #
# refresh_channel: cache, join, new run, refusals
# --------------------------------------------------------------------------- #
@pytest.mark.db
async def test_refresh_channel_inside_the_hour_is_the_cache(db, owner, no_enqueue, no_wait):
    user, connection = owner
    _landed(db, connection, minutes_ago=10)
    result = await data_tools.refresh_channel(SimpleNamespace(state=_state(user, connection)))
    assert result["success"] and result["status"] == "cached" and result["credits_charged"] == 0.0
    assert result["refreshed_at_local"] and "refreshed_at" not in result
    assert len(_runs(db, connection)) == 1


@pytest.mark.db
async def test_refresh_channel_starts_one_chat_run_and_a_repeat_joins_it(db, owner, no_enqueue, no_wait):
    user, connection = owner
    _landed(db, connection, minutes_ago=90)
    state = _state(user, connection)

    first = await account_data.refresh_channel(state)
    assert first["status"] == "running" and first["charge_when_done"] == 1.0 and not first["joined"]
    again = await account_data.refresh_channel(state)
    assert again["status"] == "running" and again["joined"] and again["charge_when_done"] == 0.0
    live = [r for r in _runs(db, connection) if r.status != "completed"]
    assert len(live) == 1 and live[0].trigger == "chat"


@pytest.mark.db
async def test_refresh_channel_refuses_linkedin_without_a_charge(db, owner, no_enqueue, no_wait):
    user, _x = owner
    linkedin = make_linkedin_connection(db, user)
    db.commit()
    result = await data_tools.refresh_channel(SimpleNamespace(state=_state(user, linkedin)))
    assert result == {"success": False, "error": "refresh_not_supported", "account": result["account"],
                      "credits_charged": 0.0}
    assert _runs(db, linkedin) == []


@pytest.mark.db
async def test_refresh_channel_asks_for_a_reconnect_on_a_dead_threads_login(db, owner, no_enqueue, no_wait):
    user, _x = owner
    threads = make_threads_connection(db, user, token_status="expired")
    db.commit()
    result = await data_tools.refresh_channel(SimpleNamespace(state=_state(user, threads)))
    assert result["error"] == "reconnect" and result["credits_charged"] == 0.0
    assert _runs(db, threads) == []


# --------------------------------------------------------------------------- #
# The facts a reply states
# --------------------------------------------------------------------------- #
def test_a_runs_charge_is_stated_once():
    state: dict = {}
    assert account_data.charge_once(state, "run-1", 1) == 1.0
    assert account_data.charge_once(state, "run-1", 1) == 0.0
    assert account_data.charge_once(state, "run-2", 0) == 0.0


def test_freshness_facts_read_the_block():
    from zoneinfo import ZoneInfo

    warsaw = ZoneInfo("Europe/Warsaw")
    state: dict = {}
    landed = {"stale": False, "last_refreshed_at": "2026-11-21T13:32:00+00:00",
              "refreshed": {"run_id": "r1", "credits_charged": 1.0, "new": {"posts": 3}}}
    facts = account_data.freshness_facts(state, landed, warsaw)
    assert facts["refreshed_at_local"] == "2026-11-21 14:32"
    assert facts["credits_charged"] == 1.0 and facts["new"] == {"posts": 3}
    # The same run met again in the turn: no second charge.
    assert account_data.freshness_facts(state, landed, warsaw)["credits_charged"] == 0.0

    broke = {"stale": True, "posts": {"last_refresh_at": "2026-11-20T08:10:00+00:00"},
             "refresh_needs_credit": {"price": 1.0, "credits_available": 0.5, "buy_url": "https://x/billing"}}
    facts = account_data.freshness_facts(state, broke, warsaw, reconnect=False)
    assert facts["refreshed_at_local"] == "2026-11-20 09:10" and facts["credits_charged"] == 0.0
    assert facts["refresh_needs_credit"] == {
        "price": 1.0, "credits_available": 0.5, "buy_url": "/settings/billing?buy=credits&need=1"}

    running = {"stale": True, "posts": {"last_refresh_at": None}, "refreshing": {"run_id": "r2"}}
    assert account_data.freshness_facts(state, running)["refreshing"] is True


def _fake_ops(monkeypatch, calls, *, reconnect=False, block=None):
    async def run_op(name, caller, **kwargs):
        calls.append((name, caller, kwargs))
        if name == "get_performance_summary":
            return {"period": {"since": "2026-11-01T00:00:00+00:00"}, "totals": {"items": 0},
                    "freshness": block or {"stale": False, "last_refreshed_at": "2026-11-21T13:32:00+00:00"}}
        if name == "list_posts":
            return {"items": []}
        return {"items": [], "freshness": block or {"stale": False, "last_refreshed_at": "2026-11-21T13:32:00+00:00"}}

    monkeypatch.setattr(account_data, "run_op", run_op)
    monkeypatch.setattr(account_data, "_channel_facts", lambda *_a: {"zone": None, "reconnect": reconnect})


def _plain_state():
    return {"_user_id": str(uuid.uuid4()), "social_connection_id": str(uuid.uuid4()),
            "social_connection_platform": "x", "social_connection_username": "me"}


async def test_the_data_question_refreshes_and_the_chip_carries_the_stamp(monkeypatch):
    calls = []
    _fake_ops(monkeypatch, calls)
    tool_context = SimpleNamespace(state=_plain_state())

    result = await data_tools.get_my_performance(tool_context, days=7)

    (summary, listing) = calls
    assert summary[2]["refresh"] is True and summary[1].in_app
    assert listing[2]["refresh"] is False  # the posts list reads the copy the summary refreshed
    assert result["freshness"]["credits_charged"] == 0.0 and "refreshed_at" not in result["freshness"]
    sources = tool_context.state[account_data.SOURCES_LOG_KEY][-1]["sources"]
    assert {s["refreshed_at"] for s in sources} == {"2026-11-21T13:32:00+00:00"}

    await data_tools.get_received_replies(tool_context)
    assert calls[-1][2]["refresh"] is True and calls[-1][1].in_app


async def test_a_dead_login_reads_the_copy_and_says_reconnect(monkeypatch):
    calls = []
    _fake_ops(monkeypatch, calls, reconnect=True)
    result = await data_tools.get_my_performance(SimpleNamespace(state=_plain_state()))
    assert calls[0][2]["refresh"] is False
    assert result["freshness"]["reconnect"] is True and result["freshness"]["credits_charged"] == 0.0


async def test_writing_posts_reads_with_the_read_only_principal(monkeypatch):
    calls = []
    _fake_ops(monkeypatch, calls)
    await account_data.read_top(_plain_state())
    await account_data.read_received(_plain_state())
    assert all(kw["refresh"] is False for _n, _c, kw in calls)
    assert all(not getattr(c, "in_app", False) and SCOPE_IMPORT not in c.scopes for _n, c, _kw in calls)


def test_the_chip_binding_keeps_refreshed_at():
    from app.schemas.session import ChatMessage, MessageType
    from app.services.sessions.account_sources import attach_account_sources

    at = datetime(2026, 11, 21, 13, 40, tzinfo=timezone.utc)
    messages = [ChatMessage(type=MessageType.agent, content="x", timestamp=at)]
    state = {account_data.SOURCES_LOG_KEY: [{"ts": (at - timedelta(seconds=5)).timestamp(), "sources": [
        {"account_id": "c1", "platform": "x", "username": "me", "kind": "performance", "days": 7,
         "refreshed_at": "2026-11-21T13:32:00+00:00"},
    ]}]}
    (bound,) = attach_account_sources(messages, state)
    assert bound.account_sources[0].refreshed_at == "2026-11-21T13:32:00+00:00"


def test_the_consultant_has_refresh_channel_and_its_rules():
    from app.agents.graph.consultant import CONSULTANT_STATIC_INSTRUCTION, create_consultant_agent

    names = {getattr(t, "__name__", getattr(t, "name", "")) for t in create_consultant_agent().tools}
    assert "refresh_channel" in names
    assert "refresh_channel()" in CONSULTANT_STATIC_INSTRUCTION and "/analytics" in CONSULTANT_STATIC_INSTRUCTION


def test_the_reply_instruction_names_the_date_the_buy_link_and_the_charge():
    from app.agents.tools.data_tools import _tell_user

    no_credit = _tell_user({"refreshed_at_local": "2026-11-21 18:20",
                            "refresh_needs_credit": {"price": 1, "buy_url": "/settings/billing?buy=credits"}})
    assert "2026-11-21 18:20" in no_credit and "[Buy credits](/settings/billing?buy=credits)" in no_credit
    assert "reconnected on the Channels page" in _tell_user({"reconnect": True})
    failed = _tell_user({"refresh_failed": True})  # no "never refreshed, nothing charged" boilerplate
    assert "could not be read just now" in failed and "charged" not in failed and "never" not in failed
    assert "1 credit" in _tell_user({"credits_charged": 1.0})
    assert _tell_user({"credits_charged": 0.0, "refreshed_at_local": "2026-11-21 18:20"}) == ""


async def test_a_coded_web_refusal_is_a_refusal_not_a_crashed_turn(monkeypatch):
    from app.mcp.registry import TOOL_MANIFEST
    from app.services.coded_http_error import CodedHTTPException

    async def body(**_kw):
        raise CodedHTTPException(400, "LinkedIn has no posts to read", code="capability_unsupported")

    monkeypatch.setattr(account_data, "_TOOL_MODULES", ())
    monkeypatch.setitem(TOOL_MANIFEST, "t113_probe", SimpleNamespace(body=body))
    with pytest.raises(account_data.AccountDataError) as err:
        await account_data.run_op("t113_probe", account_data.studio_caller({"user_id": str(uuid.uuid4())}))
    assert err.value.code == "capability_unsupported"
