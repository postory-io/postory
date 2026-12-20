"""A chat turn's database and Redis reads stay off the event loop: the turn worker
runs many turns on one loop, so a sync query there freezes every turn. Each moved call site is
run here under a guard that fails the test when ``SessionLocal`` is opened on the loop's thread;
the hand-offs a cancel must never skip (a credit settle, its log row) run whatever happens to
their caller."""

from __future__ import annotations

import asyncio
import logging
import threading
from types import SimpleNamespace

import pytest

from app.agents.shared import turn_skills
from app.services import loop_safe_locks
from app.services.loop_safe_locks import run_soon_off_loop as REAL_RUN_SOON
from app.plans import CREDIT_COST_POST_ASSISTANT
from tests.factories import make_connection, make_credit_purchase, make_user, make_x_connection
from tests.support.fakes.graph import FakeCtx, text_event
from tests.support.fakes.redis import fake_redis  # noqa: F401 — fixture import


@pytest.fixture()
def off_loop(db):
    """Every ``SessionLocal()`` the test's code opens: on the loop's thread it is recorded and
    refused (a caller's ``except`` may swallow the error, the list never does)."""
    from tests.conftest import _SESSION_PROXY

    inner = _SESSION_PROXY._target
    loop_thread = threading.main_thread().ident
    seen = SimpleNamespace(on_loop=[], threads=[])

    def guarded(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            running = True
        except RuntimeError:
            running = False
        if running and threading.get_ident() == loop_thread:
            seen.on_loop.append("SessionLocal() on the event loop's thread")
            raise AssertionError(seen.on_loop[-1])
        seen.threads.append(threading.get_ident())
        return inner(*args, **kwargs)

    _SESSION_PROXY._set(guarded)
    yield seen
    assert seen.on_loop == []


def _when_done(monkeypatch, module, name):
    """``module.name`` wrapped to set an event once it has run (a hand-off's end)."""
    done = threading.Event()
    real = getattr(module, name)

    def wrapped(*args, **kwargs):
        try:
            return real(*args, **kwargs)
        finally:
            done.set()

    monkeypatch.setattr(module, name, wrapped)
    return done


# --- the turn's entry and the router's picks ------------------------------------------------
async def test_the_entry_reads_the_accounts_in_a_thread_with_an_x_accounts_limit(db, off_loop, fake_redis):  # noqa: F811
    from app.agents.graph.routing import domain_entry
    from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
    from app.agents.tools import post_limits

    user = make_user(db)
    x = make_x_connection(db, user)
    db.commit()
    state = {"_user_id": str(user.id), "posts": [], "_session_id": None}
    await domain_entry(FakeCtx(state, [text_event("user", "hi")]), "hi")

    [account] = state[CONNECTED_ACCOUNTS_KEY]
    assert account["id"] == str(x.id) and isinstance(account["text_limit"], int)
    assert off_loop.threads  # read, and in a thread
    # The limit is on the entry: no database read for it later in the turn.
    assert post_limits._connected_text_limit(state, account) == account["text_limit"]


async def test_the_router_picks_load_and_stamp_off_the_loop(db, off_loop, monkeypatch):
    from app.agents.graph.routing import route_mapper_node
    from app.services import skills as svc
    from tests.factories.skills import make_skills

    monkeypatch.setattr(loop_safe_locks, "run_soon_off_loop", REAL_RUN_SOON)
    stamped = _when_done(monkeypatch, turn_skills, "_stamp_used")
    user = make_user(db)
    svc.list_user_skills(db, user.id)
    make_skills(db, user.id)
    hook = svc.get_user_skill(db, user.id, "hook-first")
    state = {
        "_user_id": str(user.id), "_turn_message": "make the hook stronger",
        turn_skills.SKILL_CATALOG_KEY: [{"id": str(hook.id), "slug": "hook-first", "description": hook.description}],
    }
    await route_mapper_node(FakeCtx(state), {"intent": "CONSULT", "skill_names": ["hook-first"]})
    assert await asyncio.to_thread(stamped.wait, 5)

    assert [(s["slug"], s["auto"]) for s in state[turn_skills.ACTIVE_SKILLS_KEY]] == [("hook-first", True)]
    db.refresh(hook)
    assert hook.last_used_at is not None


def test_a_direct_call_off_any_loop_still_loads_the_picks(db):
    from app.services import skills as svc
    from tests.factories.skills import make_skills

    user = make_user(db)
    svc.list_user_skills(db, user.id)
    make_skills(db, user.id)
    hook = svc.get_user_skill(db, user.id, "hook-first")
    state = {"_user_id": str(user.id),
             turn_skills.SKILL_CATALOG_KEY: [{"id": str(hook.id), "slug": "hook-first", "description": ""}]}
    turn_skills.apply_router_skills(state, {"skill_names": ["hook-first"]}, "CONSULT")
    assert [s["slug"] for s in state[turn_skills.ACTIVE_SKILLS_KEY]] == ["hook-first"]


# --- the tools: a save, a board list --------------------------------------
async def test_a_save_to_drafts_writes_in_a_thread_and_records_the_draft(db, off_loop):
    from app.agents.tools.post_core_manage import save_to_drafts_core
    from app.models.post import Post

    user = make_user(db)
    x = make_x_connection(db, user)
    db.commit()
    post = {"id": "p1", "post": "Hello there", "content_platform": "x", "social_connection_id": str(x.id)}
    state = {"_user_id": str(user.id), "_session_id": None, "posts": [post], "archived_posts": [],
             "selected_post_id": None, "social_connection_id": str(x.id)}

    result = await save_to_drafts_core(state, post_id="p1")

    assert result["success"] is True and result["connection_ids"]
    [saved] = state["posts"]
    db.expire_all()
    assert db.get(Post, __import__("uuid").UUID(saved["saved_draft_id"])).content == "Hello there"
    assert off_loop.threads


async def test_a_save_for_a_gone_user_says_so(db, off_loop):
    from app.agents.tools.post_core_manage import save_to_drafts_core

    state = {"_user_id": "33333333-3333-4333-8333-333333333333", "_session_id": None,
             "posts": [], "archived_posts": [], "selected_post_id": None}
    assert await save_to_drafts_core(state, content="hello") == {"success": False,
                                                                 "error": "Unable to determine user."}


async def test_a_board_list_holds_its_session_in_a_thread_across_the_pinterest_call(db, off_loop, monkeypatch):
    from app.agents.graph.pipeline import schedule_settings
    from app.services.connectors import pinterest

    user = make_user(db)
    pin = make_connection(db, user, platform="pinterest")
    db.commit()
    seen = []

    async def list_boards(session, conn):
        seen.append(threading.get_ident())
        return [{"value": "b1", "label": "Ideas"}]

    monkeypatch.setattr(pinterest, "list_boards", list_boards)
    boards = await schedule_settings.read_account_choices(user.id, [str(pin.id), "00000000-0000-4000-8000-000000000000"])

    assert boards == {str(pin.id): [{"value": "b1", "label": "Ideas"}],
                      "00000000-0000-4000-8000-000000000000": None}
    assert seen and seen[0] != threading.main_thread().ident
    # The sync caller (a worker thread) still reads it on a loop of its own.
    assert await asyncio.to_thread(schedule_settings.choices_of, {"_user_id": str(user.id)}, str(pin.id)) == [
        {"value": "b1", "label": "Ideas"}]


# --- a Stop's credit release ------------------------------------------------------------------
async def test_a_stops_bill_release_runs_in_a_thread_and_settles(db, off_loop, monkeypatch):
    from app.agents.graph import format_turn
    from app.models.assistant_request import AssistantRequest
    from app.services import assistant_credit

    monkeypatch.setattr(loop_safe_locks, "run_soon_off_loop", REAL_RUN_SOON)
    settled = _when_done(monkeypatch, format_turn, "_settle_and_log")
    user = make_user(db, plan="free")
    make_credit_purchase(db, user, credits=int(CREDIT_COST_POST_ASSISTANT * 2))
    reservation = assistant_credit.reserve(db, user)
    db.commit()
    state = {"_user_id": str(user.id), "_session_id": None,
             format_turn.BILL_KEY: {"turn": "t", "id": str(reservation), "changed": 0, "failed": 0,
                                    "before": [], "after": []}}

    format_turn.close_bill_now(state)  # returns at once: the settle is the thread's
    assert state[format_turn.BILL_KEY] is None
    assert await asyncio.to_thread(settled.wait, 5)
    db.expire_all()
    assert db.get(AssistantRequest, reservation).status == "failed"


# --- the hand-offs themselves -----------------------------------------------------------------
async def test_a_started_call_runs_to_its_end_when_its_waiter_is_cancelled():
    gate, ran = threading.Event(), threading.Event()

    def work():
        gate.wait(5)
        ran.set()
        return 7

    async def caller():
        return await loop_safe_locks.finish_off_loop(loop_safe_locks.start_off_loop(work))

    task = asyncio.ensure_future(caller())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    gate.set()
    assert await asyncio.to_thread(ran.wait, 5)


async def test_a_finished_wait_raises_the_calls_error():
    def boom():
        raise ValueError("x")

    with pytest.raises(ValueError):
        await loop_safe_locks.finish_off_loop(None, loop_safe_locks.start_off_loop(boom))


async def test_a_hand_off_on_a_loop_returns_at_once_and_logs_its_error(caplog):
    gate, ran = threading.Event(), threading.Event()

    def work():
        gate.wait(5)
        ran.set()
        raise RuntimeError("settle failed")

    with caplog.at_level(logging.ERROR, logger=loop_safe_locks.__name__):
        REAL_RUN_SOON(work)  # never blocks the loop, never raises here
        assert not ran.is_set()
        gate.set()
        assert await asyncio.to_thread(ran.wait, 5)
        for _ in range(50):
            if "off-loop call failed" in caplog.text:
                break
            await asyncio.sleep(0.02)
    assert "off-loop call failed" in caplog.text


def test_a_hand_off_with_no_loop_runs_inline_and_raises():
    def boom():
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        REAL_RUN_SOON(boom)


# --- the hot reads: the internal-user set (the cloud's key state: test_off_loop_t271_cloud) ----
