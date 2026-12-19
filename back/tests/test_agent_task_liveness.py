"""A blocking model call must keep its beat, and lost runs get one rescue."""

import time

import pytest

from app.services.agent_task_liveness import (
    queue_orphan_rescue,
    queue_slotless_orphan_rescue,
    stale_reason,
    start_agent_task_heartbeat,
)
from app.services.task_redis import get_session_task, renew_task_slot, try_acquire_user_task
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.unit


def test_heartbeat_keeps_running_until_stopped(fake_redis):
    stop = start_agent_task_heartbeat("blocked-model")
    try:
        deadline = time.monotonic() + 1
        while not fake_redis.exists("task:hb:blocked-model") and time.monotonic() < deadline:
            time.sleep(0.01)
        assert fake_redis.exists("task:hb:blocked-model")
        assert 0 < fake_redis.ttl("task:hb:blocked-model") <= 60
    finally:
        stop()
    assert 0 < fake_redis.ttl("task:hb:blocked-model") <= 60


def test_heartbeat_renews_only_its_own_session_slot(fake_redis):
    assert try_acquire_user_task("owner", "session", "task")
    fake_redis.expire("task:session:session", 1)
    stop = start_agent_task_heartbeat("task", "session", "owner")
    try:
        deadline = time.monotonic() + 1
        while fake_redis.ttl("task:session:session") < 100 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert fake_redis.ttl("task:session:session") > 100
        assert fake_redis.ttl("task:user:owner") > 100
    finally:
        stop()
    fake_redis.set("task:session:session", "replacement", ex=60)
    assert not renew_task_slot("owner", "session", "task")
    assert fake_redis.get("task:session:session") == "replacement"


def test_orphan_rescue_uses_the_default_worker_queue():
    from app.tasks.agent import rescue_orphaned_agent_task

    assert rescue_orphaned_agent_task.queue == "celery"
    assert rescue_orphaned_agent_task.max_retries == 3


def test_orphan_task_retries_only_a_queued_edit_flush_failure(monkeypatch):
    from app.services import agent_orphan_rescue
    from app.tasks.agent import rescue_orphaned_agent_task

    seen = []

    def failed(*args, **kwargs):
        seen.append((args, kwargs))
        raise agent_orphan_rescue.QueuedDeltaFlushFailure("s")

    class RetryScheduled(Exception):
        pass

    def retry(**kwargs):
        seen.append(kwargs)
        raise RetryScheduled()

    monkeypatch.setattr(agent_orphan_rescue, "rescue_orphaned_run", failed)
    monkeypatch.setattr(rescue_orphaned_agent_task, "retry", retry)
    with pytest.raises(RetryScheduled):
        rescue_orphaned_agent_task.run("s", "u", "old")

    assert seen[0] == (("s", "u", "old"), {"final_attempt": False})
    assert seen[1]["countdown"] == 60


def test_an_unrecorded_turn_is_stale_only_past_the_slot_age_bound(fake_redis):
    """A slot naming a turn with no record: the send may still be between taking the slot
    and the enqueue, so it is ``stale`` only once the slot is 540 s old."""
    fake_redis.set("task:session:s", "t", ex=300)  # 300 s old
    assert stale_reason("queued", "t", "s", unrecorded=True) is None
    fake_redis.set("task:session:s", "t", ex=30)  # 570 s old
    assert stale_reason("queued", "t", "s", unrecorded=True) == "stale"


def test_a_turn_worker_turn_is_never_orphaned_by_its_beat(fake_redis):
    """Only its dead worker's recovery may close it: it alone reads whether the turn merged."""
    fake_redis.set("task:session:s", "t", ex=100)
    fake_redis.set("task:hbseen:t", "1", ex=1200)
    assert stale_reason("running", "t", "s") is None


def test_orphan_is_enqueued_once_and_releases_only_its_slot(fake_redis, monkeypatch):
    assert try_acquire_user_task("u", "s", "old")
    rescued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: rescued.append(kw))

    assert queue_orphan_rescue("u", "s", "old") is True
    assert queue_orphan_rescue("u", "s", "old") is False
    assert rescued == [{"args": ["s", "u", "old"]}]
    assert get_session_task("s") is None
    assert fake_redis.get("task:rescue:s") == "old"
    assert fake_redis.ttl("task:rescue:s") > 60
    assert not try_acquire_user_task("u", "s", "new")

    from app.services.task_redis import release_rescue_hold

    release_rescue_hold("s", "old")
    assert try_acquire_user_task("u", "s", "new")
    assert queue_orphan_rescue("u", "s", "old") is False
    assert get_session_task("s") == "new"


def test_slotless_busy_orphan_is_claimed_once_with_heartbeat_age_proof(fake_redis, monkeypatch):
    calls = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: calls.append(kw))
    busy = "adk:session:busy:s"
    fake_redis.set(busy, "dead", ex=900)
    fake_redis.set("task:hbseen:dead", "1", ex=1200)
    assert not queue_slotless_orphan_rescue("u", "s")  # busy is too young
    fake_redis.expire(busy, 800)
    fake_redis.set("task:hb:dead", "1", ex=60)
    assert not queue_slotless_orphan_rescue("u", "s")  # beat still alive
    fake_redis.delete("task:hb:dead")
    assert queue_slotless_orphan_rescue("u", "s")
    assert not queue_slotless_orphan_rescue("u", "s")
    assert calls == [{"args": ["s", "u", "dead"]}]
    assert fake_redis.get("task:rescue:s") == "dead"
    assert get_session_task("s") is None


def test_slotless_rescue_refuses_unproven_sync_run(fake_redis, monkeypatch):
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: pytest.fail("queued"))
    busy = "adk:session:busy:s"
    fake_redis.set(busy, "dead", ex=800)
    assert not queue_slotless_orphan_rescue("u", "s")  # no prior beat
    fake_redis.set("task:hbseen:dead", "1", ex=1200)
    fake_redis.set("task:session:s", "replacement", ex=600)
    assert not queue_slotless_orphan_rescue("u", "s")
    fake_redis.delete("task:session:s")
    fake_redis.set(busy, "sync:live", ex=800)
    assert not queue_slotless_orphan_rescue("u", "s")


def test_slotless_dead_sync_run_is_rescued(fake_redis, monkeypatch):
    calls = []
    token = "sync:dead"
    fake_redis.set("adk:session:busy:s", token, ex=800)
    fake_redis.set(f"task:hbseen:{token}", "1", ex=1200)
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: calls.append(kw))
    assert queue_slotless_orphan_rescue("u", "s")
    assert calls == [{"args": ["s", "u", token]}]


def test_nonclaiming_observer_does_not_clear_the_orphan_slot(fake_redis):
    assert try_acquire_user_task("u", "s", "old")
    fake_redis.set("task:orphaned:old", "1", ex=120)

    assert queue_orphan_rescue("u", "s", "old") is False
    assert get_session_task("s") == "old"
    assert fake_redis.smembers("task:user:u") == {"s"}


def test_failed_enqueue_after_another_observer_keeps_a_retryable_slot(fake_redis, monkeypatch):
    assert try_acquire_user_task("u", "s", "old")
    observers = []

    def fail_enqueue(**kw):
        observers.append(queue_orphan_rescue("u", "s", "old"))
        raise RuntimeError("broker down")

    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", fail_enqueue)
    with pytest.raises(RuntimeError, match="broker down"):
        queue_orphan_rescue("u", "s", "old")

    assert observers == [False]
    assert get_session_task("s") == "old"
    assert fake_redis.get("task:orphaned:old") is None
    assert fake_redis.get("task:rescue:s") is None

    sent = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: sent.append(kw))
    assert queue_orphan_rescue("u", "s", "old") is True
    assert len(sent) == 1
    assert get_session_task("s") is None


# ── fix round 2: a lost queued turn ends only once its row is there ─────────────────────
def _lost_queued(fake_redis, monkeypatch, fails: int):
    from app.services import turn_finish
    from app.services import turn_queue as q

    calls = []

    def bill(task_id, user_id, session_id, **kw):
        calls.append(kw["status"])
        return len(calls) > fails

    monkeypatch.setattr(turn_finish, "bill_turn", bill)
    assert try_acquire_user_task("u1", "s1", "t1")
    raw = q.make_payload("t1", "s1", "u1", "hello", None)
    q.enqueue(raw)
    fake_redis.lrem(q.QUEUE_KEY, 0, raw)  # its payload lost: it can never run
    assert q.queued_turn_lost("t1")
    return calls


@pytest.mark.parametrize("reader", ["edit_lease", "status"])
def test_a_lost_queued_turn_whose_row_fails_keeps_its_slot_and_the_next_read_writes_it_once(
        fake_redis, monkeypatch, reader):
    from app.services import turn_queue as q
    from app.services.session_edit_lease import _reclaim_finished_slot
    from app.services.sessions.tasks import task_status

    calls = _lost_queued(fake_redis, monkeypatch, fails=1)

    def read():
        return _reclaim_finished_slot("u1", "s1") if reader == "edit_lease" else task_status("u1", "s1")

    read()
    assert q.status("t1").state == q.QUEUED  # not ended without its row
    assert get_session_task("s1") == "t1"  # the slot is the obligation's: kept
    read()
    assert q.status("t1").state == q.FAILED
    assert get_session_task("s1") is None
    assert calls == ["failed", "failed"]  # the second write is the one that landed
    read()
    assert calls == ["failed", "failed"]  # nothing written a third time


def test_a_send_never_releases_a_lost_queued_turn_whose_row_failed(fake_redis, monkeypatch):
    from app.services import turn_queue as q
    from app.services.sessions import chat

    _lost_queued(fake_redis, monkeypatch, fails=5)
    with pytest.raises(chat.ChatAlreadyGenerating):
        chat.reclaim_stale_slots("u1", "s1")
    assert q.status("t1").state == q.QUEUED and get_session_task("s1") == "t1"
