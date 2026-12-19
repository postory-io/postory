"""Studio edit leases refuse before side effects and recover terminal task slots."""

from unittest.mock import patch
import asyncio

import anyio
import pytest
from fastapi import HTTPException

from app.services import session_edit_lease, task_redis
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.support.turns import set_turn_state


def test_live_slot_and_rescue_hold_refuse_before_body(fake_redis):
    sid = "sid-lease-live"
    assert task_redis.try_acquire_user_task("owner", sid, "task-live")
    set_turn_state(fake_redis, "task-live", "running", worker="w1")
    entered = False
    with pytest.raises(HTTPException) as exc:
        with session_edit_lease.session_edit_lease("owner", sid):
            entered = True
    assert exc.value.status_code == 409
    assert not entered

    task_redis.clear_task_keys("owner", sid, "task-live")
    fake_redis.set(f"task:rescue:{sid}", "old", ex=60)
    with pytest.raises(HTTPException) as exc:
        with session_edit_lease.session_edit_lease("owner", sid):
            entered = True
    assert exc.value.status_code == 409
    assert not entered


def test_terminal_task_slot_reclaimed_and_edit_succeeds(fake_redis):
    sid = "sid-lease-failed"
    assert task_redis.try_acquire_user_task("owner", sid, "task-failed")
    set_turn_state(fake_redis, "task-failed", "failed", "boom")
    with session_edit_lease.session_edit_lease("owner", sid) as token:
        assert task_redis.edit_lease_owned(sid, token)
        assert fake_redis.get(f"task:session:{sid}") is None
    assert fake_redis.get(f"task:edit:{sid}") is None


def test_redis_outage_fails_closed(fake_redis):
    with patch.object(session_edit_lease, "acquire_edit_lease", side_effect=RuntimeError("down")):
        with pytest.raises(HTTPException) as exc:
            with session_edit_lease.session_edit_lease("owner", "sid-down"):
                pytest.fail("entered edit body")
    assert exc.value.status_code == 503


def test_release_is_token_scoped(fake_redis):
    sid = "sid-lease-token"
    with session_edit_lease.session_edit_lease("owner", sid) as token:
        assert not task_redis.release_edit_lease(sid, "other")
        assert task_redis.edit_lease_owned(sid, token)
    assert fake_redis.get(f"task:edit:{sid}") is None


def test_live_busy_run_blocks_edit_after_task_slot_is_gone(fake_redis):
    sid = "sid-lease-busy"
    fake_redis.set(f"adk:session:busy:{sid}", "run-token", ex=900)
    with pytest.raises(HTTPException) as exc:
        with session_edit_lease.session_edit_lease("owner", sid):
            pytest.fail("entered during active runner")
    assert exc.value.status_code == 409


def test_expired_slot_busy_orphan_queues_rescue_before_edit(fake_redis, monkeypatch):
    sid = "sid-slotless-orphan"
    fake_redis.set(f"adk:session:busy:{sid}", "dead", ex=800)
    fake_redis.set("task:hbseen:dead", "1", ex=1200)
    calls = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: calls.append(kw))

    with pytest.raises(HTTPException) as exc:
        with session_edit_lease.session_edit_lease("owner", sid):
            pytest.fail("entered while orphan rescue pending")

    assert exc.value.status_code == 409
    assert calls == [{"args": [sid, "owner", "dead"]}]
    assert fake_redis.get(f"task:rescue:{sid}") == "dead"


def test_dead_sync_runner_queues_rescue_before_edit_even_with_slot(fake_redis, monkeypatch):
    sid, task_id = "sid-started-orphan", "sync:dead-worker"
    assert task_redis.try_acquire_user_task("owner", sid, task_id)
    fake_redis.expire(f"task:session:{sid}", 500)
    fake_redis.set(f"task:hbseen:{task_id}", "1", ex=1200)
    calls = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: calls.append(kw))

    with pytest.raises(HTTPException) as exc:
        with session_edit_lease.session_edit_lease("owner", sid):
            pytest.fail("entered while dead-run rescue pending")

    assert exc.value.status_code == 409
    assert calls == [{"args": [sid, "owner", task_id]}]
    assert fake_redis.get(f"task:rescue:{sid}") == task_id


@pytest.mark.asyncio
async def test_waiting_async_lease_does_not_block_event_loop(fake_redis, monkeypatch):
    sid = "sid-lease-async-wait"
    monkeypatch.setattr(session_edit_lease, "_WAIT_SECONDS", 0.2)
    async with session_edit_lease.async_session_edit_lease("owner", sid):
        async def contender():
            with pytest.raises(HTTPException) as exc:
                async with session_edit_lease.async_session_edit_lease("owner", sid):
                    pytest.fail("entered second editor")
            assert exc.value.status_code == 409

        task = asyncio.create_task(contender())
        await asyncio.sleep(0.05)
        assert not task.done()
        await task


@pytest.mark.asyncio
async def test_cancelled_async_edit_releases_owned_lease_and_stops_renewal(fake_redis, monkeypatch):
    sid = "sid-cancelled-edit"
    renewed = []
    real_renew = session_edit_lease.renew_edit_lease

    def track_renew(session_id, token):
        renewed.append((session_id, token))
        return real_renew(session_id, token)

    monkeypatch.setattr(session_edit_lease, "renew_edit_lease", track_renew)
    with anyio.CancelScope() as scope:
        async with session_edit_lease.async_session_edit_lease("owner", sid) as token:
            assert task_redis.edit_lease_owned(sid, token)
            scope.cancel()
            await anyio.sleep(0)
    assert fake_redis.get(f"task:edit:{sid}") is None
    before = len(renewed)
    await anyio.sleep(0.05)
    assert len(renewed) == before
