"""A stopped, timed-out or failed turn that read a chat photo bills once.

The turn worker records exactly one ``agent_requests`` row per turn
(``turn_finish.bill_turn``); when the rescue reports the turn's photo marker
(``photos_read``) that row is ``success`` — billed — and says why; otherwise it keeps
its own status. Run on the turn worker's own path, the rows and the
credit ledger in the real database; no model is called.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from app.models.agent_request import AgentRequest
from app.services import turn_queue as q
from app.services.task_redis import set_task_cancelled, try_acquire_user_task
from app.turn_worker import turn
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


@pytest.fixture()
def photos_read(monkeypatch, fake_redis):
    """The rescue reads the turn's marker from its state; here it reports one."""
    state = {"read": True}

    async def _rescue(session_id, user_id, reason, failure=None, **_kw):
        return {"rescued": True, "counts": {}, "message": "kept", "photos_read": state["read"]}

    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run", _rescue)
    # No merge committed before the Stop / timeout / error (the worker reads it first).
    monkeypatch.setattr("app.services.turn_recovery.read_turn_outcome", lambda *a, **k: None)
    monkeypatch.setattr("app.services.analytics.capture", lambda **kw: None)
    monkeypatch.setattr(turn, "CANCEL_POLL_S", 0.05)
    monkeypatch.setattr(turn, "TURN_TIMEOUT_S", 0.3)
    return state


def _ends(monkeypatch, how: str, task_id: str):
    async def run_agent(*a, **kw):
        if how == "failed":
            raise RuntimeError("boom")
        if how == "stopped":
            set_task_cancelled(task_id)
        await asyncio.sleep(30)

    monkeypatch.setattr("app.services.agent_runner.run_agent", run_agent)


async def _run(fake_redis, user_id, session_id: str, task_id: str) -> str:
    assert try_acquire_user_task(str(user_id), session_id, task_id)
    raw = q.make_payload(task_id, session_id, str(user_id), "describe this photo", "sonnet")
    q.enqueue(raw)
    fake_redis.lmove(q.QUEUE_KEY, q.processing_key("w1"), "RIGHT", "LEFT")
    assert q.claim_start(task_id, session_id, "w1") == "claimed"
    return await asyncio.wait_for(turn.run_turn(json.loads(raw), raw, "w1"), 10)


def _one_row(db, session_id: str) -> AgentRequest:
    db.expire_all()
    (row,) = db.query(AgentRequest).filter(AgentRequest.session_id == session_id).all()
    return row


@pytest.mark.parametrize("read, status", [(True, "success"), (False, "cancelled")])
async def test_a_stopped_turn_bills_once_only_when_it_read_a_photo(
    db, user, fake_redis, photos_read, monkeypatch, read, status,
):
    photos_read["read"] = read
    session_id, task_id = str(uuid.uuid4()), f"task-photo-{read}"
    _ends(monkeypatch, "stopped", task_id)
    assert await _run(fake_redis, user.id, session_id, task_id) == q.DONE
    row = _one_row(db, session_id)
    assert row.status == status and row.task_id == task_id
    assert (row.error_message or "").endswith("after reading a chat photo") is read


@pytest.mark.parametrize("how", ["timeout", "failed"])
async def test_a_failed_turn_that_read_a_photo_bills_once(db, user, fake_redis, photos_read, monkeypatch, how):
    session_id, task_id = str(uuid.uuid4()), f"task-{how}"
    _ends(monkeypatch, how, task_id)
    assert await _run(fake_redis, user.id, session_id, task_id) == q.FAILED
    row = _one_row(db, session_id)
    assert row.status == "success" and "after reading a chat photo" in row.error_message


