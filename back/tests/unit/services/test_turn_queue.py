"""The turn queue's lifecycle in Redis: every transition one script."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from app.services import turn_queue as q
from app.services.task_redis import try_acquire_user_task
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.unit


def _enqueue(task="t1", session="s1", user="u1", **kw) -> str:
    assert try_acquire_user_task(user, session, task)
    raw = q.make_payload(task, session, user, "hello", "sonnet")
    q.enqueue(raw, **kw)
    return raw


def _take(r, worker="w1") -> str:
    return r.lmove(q.QUEUE_KEY, q.processing_key(worker), "RIGHT", "LEFT")


def test_enqueue_writes_the_state_before_the_push_so_a_fast_consumer_can_claim(fake_redis):
    raw = _enqueue()
    taken = _take(fake_redis)  # the worker's BLMOVE, as soon as the push lands
    assert taken == raw
    assert q.claim_start("t1", "s1", "w1") == "claimed"
    record = fake_redis.hgetall(q.state_key("t1"))
    assert record["state"] == "running" and record["worker"] == "w1"
    assert json.loads(record["payload"])["message"] == "hello"
    assert fake_redis.exists("task:begun:t1")


def test_the_queue_is_fifo(fake_redis):
    _enqueue("a", "sa")
    _enqueue("b", "sb")
    assert json.loads(_take(fake_redis))["task_id"] == "a"
    assert json.loads(_take(fake_redis))["task_id"] == "b"


def test_a_queued_turn_has_no_ttl_so_it_may_wait_past_an_hour(fake_redis):
    _enqueue()
    assert fake_redis.ttl(q.state_key("t1")) == -1
    fake_redis.hset(q.state_key("t1"), "enqueued_note", "an hour later")  # time passes; nothing expires
    assert q.status("t1").state == q.QUEUED
    assert q.queued_turn_lost("t1") is False  # still in the queue: never stale by age


def test_a_terminal_state_expires_after_an_hour(fake_redis):
    _enqueue()
    _take(fake_redis)
    q.claim_start("t1", "s1", "w1")
    assert q.finish("t1", q.FAILED, "boom") is True
    assert q.status("t1") == q.TurnStatus(q.FAILED, "boom", worker="w1")
    assert 0 < fake_redis.ttl(q.state_key("t1")) <= q.TERMINAL_TTL
    assert q.finish("t1", q.DONE) is False  # CAS: only from running


def test_a_full_queue_or_a_rollback_refuses_the_send(fake_redis, monkeypatch):
    monkeypatch.setattr(q, "TURN_QUEUE_MAX", 1)
    _enqueue("a", "sa")
    assert q.has_room() is False
    with pytest.raises(q.TurnQueueFull):
        _enqueue("b", "sb")
    assert not fake_redis.exists(q.state_key("b"))
    fake_redis.delete(q.QUEUE_KEY)
    fake_redis.set(q.REFUSE_KEY, "1")
    assert q.has_room() is False
    with pytest.raises(q.TurnQueueFull):
        q.enqueue(q.make_payload("c", "sc", "u1", "m", None))


def test_a_second_enqueue_of_the_same_turn_is_a_no_op(fake_redis):
    raw = _enqueue()
    q.enqueue(raw)
    assert fake_redis.llen(q.QUEUE_KEY) == 1


def test_the_sync_slot_passes_to_the_turn_in_the_enqueue(fake_redis):
    assert try_acquire_user_task("u1", "s1", "sync:prep")
    q.enqueue(q.make_payload("t1", "s1", "u1", "m", None), swap_slot_from="sync:prep")
    assert fake_redis.get("task:session:s1") == "t1"
    with pytest.raises(RuntimeError):
        q.enqueue(q.make_payload("t2", "s1", "u1", "m", None), swap_slot_from="sync:gone")
    assert not fake_redis.exists(q.state_key("t2"))


def test_a_stop_flag_set_before_the_claim_wins_the_race(fake_redis):
    """The Stop sets the flag first, then cancels: a claim between the two must not start."""
    _enqueue()
    _take(fake_redis)
    fake_redis.set("task:cancelled:t1", "1", ex=60)
    assert q.claim_start("t1", "s1", "w1") == "cancel_flag"
    assert q.cancel("t1", "s1", "u1") == "queued"
    assert q.status("t1").state == q.CANCELLED
    assert not fake_redis.exists("task:begun:t1")


def test_a_cancel_after_the_claim_finds_it_running(fake_redis):
    _enqueue()
    _take(fake_redis)
    assert q.claim_start("t1", "s1", "w1") == "claimed"
    assert q.cancel("t1", "s1", "u1") == "running"  # the worker stops it on its flag
    assert q.claim_start("t1", "s1", "w2") == "running"  # a second delivery never runs it


def test_cancelling_a_queued_turn_holds_the_session_and_leaves_the_payload_to_close(fake_redis):
    _enqueue()
    assert q.cancel("t1", "s1", "u1") == "queued"
    assert fake_redis.get("task:rescue:s1") == "t1"
    assert fake_redis.get("task:session:s1") is None
    assert "s1" not in fake_redis.smembers("task:user:u1")
    assert q.cancel_pending("t1")["task_id"] == "t1"
    assert q.pending_cancels() == ["t1"]
    assert q.start_cancel_claim("t1") is False  # the API's own claim still holds
    q.end_cancel("t1")
    assert q.pending_cancels() == []
    # the cancelled turn is still in the queue: the worker that takes it drops it
    _take(fake_redis)
    assert q.claim_start("t1", "s1", "w1") == "cancelled"


def test_a_claim_without_the_slot_does_not_start(fake_redis):
    _enqueue()
    fake_redis.delete("task:session:s1")
    assert q.claim_start("t1", "s1", "w1") == "not_owner"
    assert q.claim_start("nope", "s1", "w1") == "missing"


def test_a_queued_turn_is_lost_only_when_in_neither_the_queue_nor_a_worker_list(fake_redis):
    raw = _enqueue()
    assert q.queued_turn_lost("t1") is False
    _take(fake_redis, "w1")
    fake_redis.sadd(q.WORKERS_KEY, "w1")
    assert q.queued_turn_lost("t1") is False  # held by a worker that has not claimed it yet
    q.remove_processing("w1", raw)
    assert q.queued_turn_lost("t1") is True


def test_requeue_puts_a_never_claimed_turn_next_out(fake_redis):
    raw = _enqueue("a", "sa")
    _enqueue("b", "sb")
    taken = _take(fake_redis, "dead")
    assert taken == raw
    assert q.requeue("dead", taken) is True
    assert fake_redis.llen(q.processing_key("dead")) == 0
    assert json.loads(_take(fake_redis))["task_id"] == "a"


def test_a_turn_with_no_record_reads_queued_and_unrecorded(fake_redis):
    """The send takes the slot before it enqueues: a turn with no record is read
    ``queued`` (``stale_reason`` bounds it by the slot's age), never from Celery."""
    with patch("celery.result.AsyncResult", side_effect=AssertionError("not Celery")):
        assert q.status("not-yet-enqueued") == q.TurnStatus(q.QUEUED, unrecorded=True)
    assert q.status("sync:prep").state == q.RUNNING  # the API's own work


def test_running_count_holds_every_workers_turns_until_recovered(fake_redis):
    _enqueue("a", "sa")
    _enqueue("b", "sb")
    _take(fake_redis, "live")
    _take(fake_redis, "dead")
    fake_redis.sadd(q.WORKERS_KEY, "live", "dead")
    fake_redis.set(q.alive_key("live"), "1", ex=30)
    # a dead worker's turns count until the sweep recovers them
    assert q.running_count() == {"queued": 0, "cancels": 0, "live": 1, "dead:dead": 1}
