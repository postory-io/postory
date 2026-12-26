"""A post generation's turn from its dispatch to its end: ``dispatch_turn`` with its
claim, the worker, the sweep and the orphan rescue, and what stays as it was for the web chat, the feeds.
``run_agent`` is a stand-in; no model."""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest

from app.models.agent_request import AgentRequest
from app.models.post import Post
from app.models.post_generation import PostGeneration
from app.plans import turn_total
from app.schemas.session import SendMessageRequest
from app.services import generation_scope, post_generations as pg, turn_queue as q
from app.services.task_redis import get_session_task, set_task_cancelled, try_acquire_user_task
from app.services.sessions.chat import dispatch_turn
from app.services.studio_placement import place
from app.turn_worker import turn
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.generations import act, board_post, make_generation, receipts_of, running, text_row
from tests.support.session_drafts import session_table
from tests.support.turns import record_turns

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _env(fake_redis, monkeypatch):  # noqa: F811
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", False)
    monkeypatch.setattr("app.services.analytics.capture", lambda **kw: None)
    monkeypatch.setattr("app.services.agent_turn_timing.capture_turn_timing", lambda **kw: None)
    monkeypatch.setattr(turn, "CANCEL_POLL_S", 0.05)
    monkeypatch.setattr(turn, "TURN_TIMEOUT_S", 0.5)

    async def rescue(session_id, user_id, reason, **_kw):
        return {"rescued": True, "counts": {}, "message": "kept", "photos_read": 1}

    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run", rescue)
    monkeypatch.setattr("app.services.turn_recovery.read_turn_outcome", lambda *a, **k: None)
    return fake_redis


@pytest.fixture()
def user(db):
    funded = make_user(db)
    make_credit_purchase(db, funded, credits=200)
    db.commit()
    return funded


@pytest.fixture()
def conn(db, user):
    return make_x_connection(db, user, platform_user_id="1", platform_username="me")


def _claim(db, user, **kw):
    return pg.claim(db, user.id, created_via="mcp", payload={"request": "one post"}, **kw)


async def _dispatch(db, user, adk, claim=None, session_id=None, **kw):
    sid = adk.seed(user.id, session_id=session_id, state=make_session_state())
    session = SimpleNamespace(state=adk.raw_state(user.id, sid))
    task = await dispatch_turn(db, user, sid, session, SendMessageRequest(message="write"), **kw,
                               **({"claim": claim} if claim is not None else {}))
    return sid, task


# ── The dispatch ─────────────────────────────────────────────────────────────


async def test_the_turn_is_the_claims_own_and_carries_its_id(db, user, fake_adk, monkeypatch):  # noqa: F811
    queued = record_turns(monkeypatch)
    claim = _claim(db, user, client_key="k")
    sid, task = await _dispatch(db, user, fake_adk, claim, mcp_run=True)
    (call,) = queued
    assert task == call["task_id"] == claim.generation.task_id
    assert call["payload"]["generation_id"] == str(claim.generation.id)
    state = fake_adk.raw_state(user.id, sid)
    assert state["_turn"]["generation_id"] == str(claim.generation.id) and state["_turn"]["mcp_run"] is True
    db.refresh(claim.generation)
    assert (claim.generation.status, claim.generation.session_id) == ("queued", sid)
    assert not _claim(db, user, client_key="k").owned  # a replay dispatches nothing


async def test_a_dispatch_that_queued_nothing_gives_the_claim_back(db, user, fake_adk, monkeypatch):  # noqa: F811
    def full(payload, **kw):
        raise q.TurnQueueFull()

    record_turns(monkeypatch, full)
    claim = _claim(db, user)
    with pytest.raises(Exception):  # noqa: B017 — TurnQueueBusy
        await _dispatch(db, user, fake_adk, claim)
    db.refresh(claim.generation)
    assert claim.generation.status == "claimed"
    queued = record_turns(monkeypatch)
    await _dispatch(db, user, fake_adk, claim)  # the same caller tries again
    assert len(queued) == 1


async def test_a_claim_taken_over_dispatches_nothing(db, user, fake_adk, monkeypatch):  # noqa: F811
    queued = record_turns(monkeypatch)
    claim = _claim(db, user)
    db.query(PostGeneration).filter(PostGeneration.id == claim.generation.id).update({"status": "failed"})
    db.commit()
    with pytest.raises(pg.NotDispatchable):
        await _dispatch(db, user, fake_adk, claim)
    assert queued == []


@pytest.mark.parametrize("kw", [{}, {"elements": False}, {"mcp_run": True}])  # the web chat, a feed, write_posts
async def test_every_other_dispatch_is_as_it_was(db, user, fake_adk, monkeypatch, kw):  # noqa: F811
    queued = record_turns(monkeypatch)
    sid, task = await _dispatch(db, user, fake_adk, **kw)
    (call,) = queued
    assert call["task_id"] == task and "generation_id" not in call["payload"]
    assert "generation_id" not in fake_adk.raw_state(user.id, sid)["_turn"]
    assert db.query(PostGeneration).count() == 0


# ── The worker ───────────────────────────────────────────────────────────────


def _agent(monkeypatch, user, conn, how, saves, acts, seen=None):
    """A run that does ``acts``, saves a post (``saves``) and ends as ``how``."""
    async def run_agent(session_id, user_id, message, run_token=None, turn_outcome=None, acting_user=None):
        from app.database import SessionLocal
        from app.models.user import User
        from app.services import turn_credits as tc

        state: dict = {}
        with tc.metered(user_id):
            await act(state, acts)
            if seen is not None:
                seen.append(generation_scope.current())
            if saves:
                s = SessionLocal()
                try:
                    place(s, s.get(User, uuid.UUID(user_id)), {"social_connection_id": str(conn.id), "posts": []},
                          [board_post(1, conn)], {"kind": "drafts"})
                finally:
                    s.close()
        if how == "failed":
            raise RuntimeError("boom")
        if how == "stopped":
            set_task_cancelled(run_token)
        if how in ("stopped", "timeout"):
            await asyncio.sleep(30)
        return {"billable": True, "parts": tc.parts_of(tc.charged(state))}

    monkeypatch.setattr("app.services.agent_runner.run_agent", run_agent)


def _queue(redis, user, row) -> tuple[dict, str]:
    assert try_acquire_user_task(str(user.id), row.session_id, row.task_id)
    raw = q.make_payload(row.task_id, row.session_id, str(user.id), "write", "sonnet", row.id)
    q.enqueue(raw)
    redis.lmove(q.QUEUE_KEY, q.processing_key("w1"), "RIGHT", "LEFT")
    assert q.claim_start(row.task_id, row.session_id, "w1") == "claimed"
    return json.loads(raw), raw


async def _run(redis, user, row) -> str:
    payload, raw = _queue(redis, user, row)
    return await asyncio.wait_for(turn.run_turn(payload, raw, "w1"), 10)


@pytest.mark.parametrize("how, status", [
    ("done", "succeeded"), ("stopped", "partial"), ("failed", "partial"), ("timeout", "partial")])
async def test_a_run_that_saved_is_billed_once_however_it_ended(
    db, user, conn, fake_redis, monkeypatch, how, status,  # noqa: F811
):
    row, seen = make_generation(db, user, session_id=str(uuid.uuid4())), []
    acts = {"post:1": {"part": "posts"}, "photo:1": {"part": "photos"}}
    _agent(monkeypatch, user, conn, how, True, acts, seen)
    await _run(fake_redis, user, row)
    assert seen == [row.id] and generation_scope.current() is None
    billed = text_row(db, row)
    assert billed.status == "success" and float(billed.credits) == turn_total({"posts": 1, "photos": 1})
    assert db.get(PostGeneration, row.id).status == status
    assert len(receipts_of(db, row)) == 1


@pytest.mark.parametrize("how, status", [
    ("done", "needs_input"), ("stopped", "failed"), ("failed", "failed"), ("timeout", "failed")])
async def test_a_run_that_read_a_photo_and_saved_nothing_is_free(
    db, user, conn, fake_redis, monkeypatch, how, status,  # noqa: F811
):
    row = make_generation(db, user, session_id=str(uuid.uuid4()))
    _agent(monkeypatch, user, conn, how, False, {"photo:1": {"part": "photos"}})
    await _run(fake_redis, user, row)
    assert text_row(db, row).status != "success"
    assert pg.credits(db, row)["total"] == 0 and db.get(PostGeneration, row.id).status == status


async def test_the_web_chats_stopped_photo_turn_is_still_billed(db, user, conn, fake_redis, monkeypatch):  # noqa: F811
    task, sid = str(uuid.uuid4()), str(uuid.uuid4())
    _agent(monkeypatch, user, conn, "stopped", False, {"photo:1": {"part": "photos"}})
    assert try_acquire_user_task(str(user.id), sid, task)
    raw = q.make_payload(task, sid, str(user.id), "write", "sonnet")
    q.enqueue(raw)
    fake_redis.lmove(q.QUEUE_KEY, q.processing_key("w1"), "RIGHT", "LEFT")
    q.claim_start(task, sid, "w1")
    await asyncio.wait_for(turn.run_turn(json.loads(raw), raw, "w1"), 10)
    db.expire_all()
    (row,) = db.query(AgentRequest).filter(AgentRequest.task_id == task).all()
    assert row.status == "success" and float(row.credits) == turn_total({"photos": 1, "model": "sonnet"})


# ── A worker that died ───────────────────────────────────────────────────────


def _died(db, user, conn, row, *, saved):
    """The state a killed worker leaves: its acts reserved, its post saved or not, nothing billed."""
    async def run():
        from app.services import turn_credits as tc

        with generation_scope.bound(row.id), tc.metered(user.id):
            await act({}, {"post:1": {"part": "posts"}, "photo:1": {"part": "photos"}})
            if saved:
                place(db, user, {"social_connection_id": str(conn.id), "posts": []}, [board_post(1, conn)],
                      {"kind": "drafts"})

    return run()


@pytest.mark.parametrize("saved", [True, False])
@pytest.mark.parametrize("path", ["orphan rescue", "state lost", "queued turn lost"])
async def test_a_dead_workers_turn_is_billed_once_for_what_it_saved(
    db, user, conn, fake_redis, monkeypatch, path, saved,  # noqa: F811
):
    from app.services import agent_orphan_rescue, turn_recovery
    from app.services.agent_task_liveness import settle_lost_queued

    session_table(db)  # ADK's table: a fresh test DB has none, and the lost turn's bill reads it
    monkeypatch.setattr(turn_recovery, "task_photos_read", lambda *a: 1)
    row = make_generation(db, user, session_id=str(uuid.uuid4()))
    await _died(db, user, conn, row, saved=saved)
    for _ in range(2):  # every sweep finds it again
        if path == "orphan rescue":
            agent_orphan_rescue._record_lost_run(row.session_id, str(user.id), row.task_id)
        elif path == "queued turn lost":
            assert settle_lost_queued(str(user.id), row.session_id, row.task_id)
        else:
            payload = json.loads(q.make_payload(row.task_id, row.session_id, str(user.id), "write", "sonnet", row.id))
            turn_recovery.recover_turn("dead", json.dumps(payload))
    billed = text_row(db, row)
    assert (billed.status == "success") is saved
    assert pg.credits(db, row)["total"] == (turn_total({"posts": 1, "photos": 1}) if saved else 0)
    assert db.get(PostGeneration, row.id).status == ("partial" if saved else "failed")
    assert db.query(Post).filter(Post.user_id == user.id, Post.status == "draft").count() == int(saved)


async def test_a_death_between_the_merge_and_the_row_bills_the_merge(db, user, conn, fake_redis, monkeypatch):  # noqa: F811
    from app.services.turn_finish import bill_outcome

    row = make_generation(db, user, session_id=str(uuid.uuid4()))
    await _died(db, user, conn, row, saved=True)
    outcome = {"task_id": row.task_id, "status": "success", "billable": True, "parts": {"posts": 1}}
    assert bill_outcome(outcome, str(user.id), row.session_id)
    assert bill_outcome(outcome, str(user.id), row.session_id)
    assert db.get(PostGeneration, row.id) and pg.credits(db, row)["total"] == turn_total({"posts": 1})
    db.expire_all()
    assert db.get(PostGeneration, row.id).status == "succeeded"


async def test_a_bill_whose_generation_cannot_be_read_writes_nothing_and_is_tried_again(
    db, user, fake_redis, monkeypatch,  # noqa: F811
):
    from app.services.turn_finish import bill_turn

    row = make_generation(db, user)
    real = pg.for_task
    monkeypatch.setattr(pg, "for_task", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    assert bill_turn(row.task_id, str(user.id), "s1", status="success", parts={"photos": 1}) is False
    assert db.query(AgentRequest).filter(AgentRequest.task_id == row.task_id).count() == 0
    monkeypatch.setattr(pg, "for_task", real)
    assert bill_turn(row.task_id, str(user.id), "s1", status="success", parts={"photos": 1})
    assert text_row(db, row).status == "noop"


# ── A refusal before anything ────────────────────────────────────────────────


def test_a_dead_workers_refused_turn_is_closed_the_same_way(db, user, fake_redis, monkeypatch):  # noqa: F811
    from app.services import turn_recovery

    removed = []

    async def get_session(user_id, session_id, with_events=False):
        return SimpleNamespace(state={}, last_update_time=0.0)

    async def delete_session(user_id, session_id):
        removed.append(session_id)
        return True

    monkeypatch.setattr("app.services.adk_session.get_session", get_session)
    monkeypatch.setattr("app.services.adk_session.delete_session", delete_session)
    row = make_generation(db, user, client_key="k", max_credits=1)
    row.session_id = str(row.id)
    db.commit()
    row_id, task_id = row.id, row.task_id
    with running(user, row):
        pg.note_refusal("budget_exceeded", 12, 1)
    monkeypatch.setattr(turn_recovery, "read_turn_outcome", lambda *a: {"task_id": task_id, "status": "noop"})
    payload = json.loads(q.make_payload(task_id, row.session_id, str(user.id), "write", "sonnet", row_id))
    assert turn_recovery.recover_turn("dead", json.dumps(payload)) == "merged"
    db.expire_all()
    ended = db.get(PostGeneration, row_id)
    assert pg.undone(ended) and ended.client_key is None and removed == [str(row_id)]


# ── The dev stub ─────────────────────────────────────────────────────────────


async def test_the_dev_stub_ends_a_generation_as_the_worker_does(db, user, conn, fake_adk, monkeypatch):  # noqa: F811
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", True)
    claim = _claim(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state(
        social_connection_id=str(conn.id), studio_origin="mcp", placement_default={"kind": "drafts", "count": 1}))
    session = SimpleNamespace(state=fake_adk.raw_state(user.id, sid))
    await dispatch_turn(db, user, sid, session, SendMessageRequest(message="tea"), mcp_run=True, claim=claim)
    row = claim.generation
    billed = text_row(db, row)
    assert len(receipts_of(db, row)) == 1 and billed.status == "success"
    assert float(billed.credits) == turn_total({"posts": 1})
    assert db.get(PostGeneration, row.id).status == "succeeded"
