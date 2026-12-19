"""A dead runner's turn state must not strand its busy flag or drafts."""

import pytest

from app.services.adk_session import mark_session_idle
from app.services.task_redis import (
    acquire_edit_lease,
    release_edit_lease,
    release_rescue_hold,
    try_acquire_user_task,
)
from tests.factories.adk_sessions import fake_adk  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.support.turns import set_turn_state

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("observer", ["poll", "chat", "edit_lease"])
def test_revoked_observers_release_slot_without_orphan_rescue(
    client, fake_adk, user, as_user, fake_redis, monkeypatch, observer,
):
    sid = fake_adk.seed(user.id, state={})
    task_id = "stopping-worker"
    fake_redis.set(f"task:session:{sid}", task_id, ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    fake_redis.set(f"adk:session:busy:{sid}", task_id, ex=900)
    fake_redis.set(f"task:rescue:{sid}", task_id, ex=60)
    queued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async",
                        lambda **kwargs: queued.append(kwargs))
    set_turn_state(fake_redis, task_id, "cancelled")

    if observer == "poll":
        assert client.get(f"/api/sessions/{sid}/task", headers=as_user).status_code == 200
    elif observer == "chat":
        from app.services.sessions.chat import reclaim_stale_slots
        reclaim_stale_slots(user.id, "other-session")
    else:
        from app.services.session_edit_lease import _reclaim_finished_slot
        assert _reclaim_finished_slot(str(user.id), sid)

    assert queued == []
    assert fake_redis.get(f"task:orphaned:{task_id}") is None
    assert fake_redis.get(f"task:rescue:{sid}") == task_id
    assert 0 < fake_redis.ttl(f"task:rescue:{sid}") <= 60
    assert fake_redis.get(f"adk:session:busy:{sid}") == task_id
    assert fake_redis.get(f"task:session:{sid}") is None


def test_failed_worker_with_busy_draft_queues_rescue_before_releasing_slot(
    client, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    sid = fake_adk.seed(user.id, state={})
    task_id = "lost-worker"
    fake_redis.set(f"task:session:{sid}", task_id, ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    fake_redis.set(f"adk:session:busy:{sid}", task_id, ex=900)
    rescued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: rescued.append(kw))

    set_turn_state(fake_redis, task_id, "failed", "worker vanished")
    response = client.get(f"/api/sessions/{sid}/task", headers=as_user)

    assert response.json()["status"] == "failed"
    assert rescued == [{"args": [sid, str(user.id), task_id]}]
    assert fake_redis.get(f"task:session:{sid}") is None
    assert fake_redis.get(f"task:rescue:{sid}") == task_id
    assert not try_acquire_user_task(str(user.id), sid, "replacement")
    mark_session_idle(sid, task_id)
    release_rescue_hold(sid, task_id)
    assert acquire_edit_lease(sid, "edit") == 1
    assert release_edit_lease(sid, "edit")
    assert try_acquire_user_task(str(user.id), sid, "replacement")


def test_stale_pending_quick_action_with_busy_draft_queues_rescue(
    client, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    sid = fake_adk.seed(user.id, state={})
    task_id = "dead-sync-action"
    fake_redis.set(f"task:session:{sid}", task_id, ex=30)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    fake_redis.set(f"adk:session:busy:{sid}", task_id, ex=900)
    rescued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: rescued.append(kw))
    # No record: an unrecorded turn past the 540 s bound.
    response = client.get(f"/api/sessions/{sid}/task", headers=as_user)

    assert response.json()["status"] == "failed"
    assert rescued == [{"args": [sid, str(user.id), task_id]}]
    assert fake_redis.get(f"task:rescue:{sid}") == task_id
