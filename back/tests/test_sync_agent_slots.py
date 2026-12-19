"""HTTP-bound agent slots (``sync:``) are neither queued turns nor Celery tasks and must not be reaped as such."""

from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.services.agent_task_liveness import stale_reason
from app.services.session_edit_lease import _reclaim_finished_slot
from app.services.sessions.chat import reclaim_stale_slots
from app.services.sessions.tasks import _stop_session_turn, task_status
from app.services.task_redis import clear_task_keys, get_session_task
from tests.factories.adk_sessions import fake_adk  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401


def test_sync_slot_never_uses_celery_pending_status(fake_redis):
    sid, owner, token = "sync-s", "owner", "sync:run-1"
    fake_redis.set(f"task:session:{sid}", token, ex=30)
    fake_redis.sadd(f"task:user:{owner}", sid)
    fake_redis.set(f"adk:session:busy:{sid}", token, ex=900)

    with patch("celery.result.AsyncResult", side_effect=AssertionError("sync is not Celery")):
        assert stale_reason("running", token, sid) is None
        assert task_status(owner, sid).status == "processing"
        reclaim_stale_slots(owner, "another-session")
        assert _reclaim_finished_slot(owner, sid) is False

    assert get_session_task(sid) == token
    assert fake_redis.get(f"adk:session:busy:{sid}") == token


def test_dead_sync_slot_queues_rescue_without_celery_status(fake_redis, monkeypatch):
    sid, owner, token = "sync-dead", "owner", "sync:dead"
    fake_redis.set(f"task:session:{sid}", token, ex=500)
    fake_redis.sadd(f"task:user:{owner}", sid)
    fake_redis.set(f"adk:session:busy:{sid}", token, ex=800)
    fake_redis.set(f"task:hbseen:{token}", "1", ex=1200)
    queued = []
    monkeypatch.setattr(
        "app.tasks.agent.rescue_orphaned_agent_task.apply_async",
        lambda **kw: queued.append(kw),
    )
    with patch("celery.result.AsyncResult", side_effect=AssertionError("sync is not Celery")):
        assert _reclaim_finished_slot(owner, sid) is False
    assert queued == [{"args": [sid, owner, token]}]
    assert get_session_task(sid) is None
    assert fake_redis.get(f"task:rescue:{sid}") == token


def test_new_send_reclaims_dead_sync_slot_before_global_cap(fake_redis, monkeypatch):
    owner, sid, token = "owner", "sync-dead-send", "sync:dead-send"
    fake_redis.set(f"task:session:{sid}", token, ex=500)
    fake_redis.sadd(f"task:user:{owner}", sid)
    fake_redis.set(f"adk:session:busy:{sid}", token, ex=800)
    fake_redis.set(f"task:hbseen:{token}", "1", ex=1200)
    queued = []
    monkeypatch.setattr(
        "app.tasks.agent.rescue_orphaned_agent_task.apply_async",
        lambda **kw: queued.append(kw),
    )
    with patch("celery.result.AsyncResult", side_effect=AssertionError("sync is not Celery")):
        reclaim_stale_slots(owner, "another-session")
    assert queued == [{"args": [sid, owner, token]}]
    assert get_session_task(sid) is None


def test_old_sync_cleanup_cannot_release_replacement_slot(fake_redis):
    sid, owner = "sync-s", "owner"
    fake_redis.set(f"task:session:{sid}", "new-task", ex=600)
    fake_redis.sadd(f"task:user:{owner}", sid)
    assert clear_task_keys(owner, sid, "sync:old") is False
    assert get_session_task(sid) == "new-task"


def test_stop_refuses_sync_run_without_revoke_slot_clear_or_cancel_row(fake_redis):
    sid, owner, token = "sync-stop", "owner", "sync:running"
    fake_redis.set(f"task:session:{sid}", token, ex=600)
    fake_redis.sadd(f"task:user:{owner}", sid)
    with patch("celery.result.AsyncResult", side_effect=AssertionError("not Celery")):
        with pytest.raises(HTTPException) as exc:
            _stop_session_turn(None, owner, sid)
    assert exc.value.status_code == 409
    assert get_session_task(sid) == token
    assert fake_redis.get(f"task:cancelled:{token}") is None
    assert fake_redis.get(f"task:rescue:{sid}") is None


def test_dead_sync_task_poll_reports_failure_and_queues_rescue(
    client, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    sid = fake_adk.seed(user.id, state={})
    token = "sync:dead-poll"
    fake_redis.set(f"task:session:{sid}", token, ex=500)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    fake_redis.set(f"task:hbseen:{token}", "1", ex=1200)
    queued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: queued.append(kw))
    with patch("celery.result.AsyncResult", side_effect=AssertionError("sync is not Celery")):
        response = client.get(f"/api/sessions/{sid}/task", headers=as_user)
    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert "timed out" in response.json()["error"]
    assert queued == [{"args": [sid, str(user.id), token]}]
    assert get_session_task(sid) is None


def test_dead_sync_stop_queues_rescue_without_false_cancel(
    client, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    sid = fake_adk.seed(user.id, state={})
    token = "sync:dead-stop"
    fake_redis.set(f"task:session:{sid}", token, ex=500)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    fake_redis.set(f"task:hbseen:{token}", "1", ex=1200)
    queued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: queued.append(kw))
    with patch("celery.result.AsyncResult", side_effect=AssertionError("sync is not Celery")):
        response = client.post(f"/api/sessions/{sid}/task/cancel", headers=as_user)
    assert response.status_code == 200
    assert response.json() == {"status": "no_task"}
    assert queued == [{"args": [sid, str(user.id), token]}]
    assert fake_redis.get(f"task:cancelled:{token}") is None
