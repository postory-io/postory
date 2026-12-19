"""The sweep's recovery of a dead turn worker's turns, each branch by what the turn reached,
and the one idempotent row-and-settle path every branch ends in."""

from __future__ import annotations

import json

import pytest

from app.services import turn_finish, turn_queue as q, turn_recovery
from app.services.task_redis import try_acquire_user_task
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.unit

USER = "00000000-0000-0000-0000-000000000001"


@pytest.fixture()
def billed(monkeypatch):
    """Rows by task id, as the unique ``agent_requests.task_id`` keeps them, and every settle."""
    rows: dict[str, dict] = {}
    settles: list[str] = []
    fails: list[bool] = []  # one True per write that fails (a DB blip), first first

    def record(db, user_id, session_id, *, task_id=None, **values):
        if fails and fails.pop(0):
            return None
        if task_id in rows:
            return False
        rows[task_id] = values
        return True

    class _Db:
        def rollback(self):
            pass

        def close(self):
            pass

        def get(self, *a):
            return None

    monkeypatch.setattr("app.database.SessionLocal", lambda: _Db())
    monkeypatch.setattr("app.services.post_generations.for_task", lambda db, task_id: None)
    monkeypatch.setattr("app.services.agent_requests.record_agent_request", record)
    monkeypatch.setattr("app.services.plan_limits.settle_extra_credits_for_user_id",
                        lambda db, uid: settles.append(str(uid)))
    # The session state, as read_state_value reads it from the row (no DB here).
    state: dict = {}
    monkeypatch.setattr(turn_recovery, "read_state_value", lambda u, sid, key: state.get(key))
    return _Billed(rows, settles, state, fails)


class _Billed(tuple):
    """``(rows, settles)``, with the session ``state`` the recovery reads and the write
    ``fails`` to inject."""

    def __new__(cls, rows, settles, state, fails):
        made = super().__new__(cls, (rows, settles))
        made.state, made.fails = state, fails
        return made


def _held(r, task="t1", session="s1", worker="dead", claim=True) -> str:
    assert try_acquire_user_task(USER, session, task)
    raw = q.make_payload(task, session, USER, "m", "sonnet")
    q.enqueue(raw)
    r.lmove(q.QUEUE_KEY, q.processing_key(worker), "RIGHT", "LEFT")
    r.sadd(q.WORKERS_KEY, worker)
    if claim:
        assert q.claim_start(task, session, worker) == "claimed"
    return raw


def test_bill_turn_writes_one_row_and_settles_every_time(billed):
    rows, settles = billed
    assert turn_finish.bill_turn("t1", USER, "s1", status="success") is True
    # a recovery after death between the row and the settle runs it again: no second row,
    # and the row is there (True)
    assert turn_finish.bill_turn("t1", USER, "s1", status="success") is True
    assert list(rows) == ["t1"] and settles == [USER, USER]
    billed.fails.append(True)  # A failed write is no row, and says so
    assert turn_finish.bill_turn("t2", USER, "s1", status="success") is False
    assert "t2" not in rows


def test_a_live_worker_is_never_recovered(fake_redis, billed):
    _held(fake_redis, worker="live")
    fake_redis.set(q.alive_key("live"), "1", ex=30)
    assert turn_recovery.recover_dead_workers() == 0
    assert q.status("t1").state == q.RUNNING


def test_a_never_claimed_turn_goes_back_to_the_head_of_the_queue(fake_redis, billed):
    _held(fake_redis, claim=False)
    assert turn_recovery.recover_dead_workers() == 1
    assert json.loads(fake_redis.lindex(q.QUEUE_KEY, -1))["task_id"] == "t1"
    assert q.status("t1").state == q.QUEUED
    assert "dead" not in fake_redis.smembers(q.WORKERS_KEY)
    assert billed[0] == {}


def test_death_between_the_merge_and_the_row_bills_from_the_outcome(fake_redis, billed, monkeypatch):
    rows, settles = billed
    _held(fake_redis)
    fake_redis.set("adk:session:busy:s1", "t1", ex=900)
    outcome = {"task_id": "t1", "status": "done", "model": "sonnet", "billed_status": "success",
               "external_apis": ["exa"], "enriched": True, "network_versions": 2}
    monkeypatch.setattr(turn_recovery, "read_turn_outcome", lambda u, s: outcome)
    monkeypatch.setattr("app.services.agent_orphan_rescue._flush_queued_deltas", lambda s, u: None)
    monkeypatch.setattr("app.agents.tools.in_progress.clear_in_progress", lambda s: None)
    assert turn_recovery.recover_turn("dead", fake_redis.lindex(q.processing_key("dead"), 0)) == "merged"
    assert rows["t1"]["status"] == "success" and rows["t1"]["enriched"] is True
    assert settles == [USER]
    assert q.status("t1").state == q.DONE
    assert fake_redis.get("task:session:s1") is None
    assert fake_redis.get("adk:session:busy:s1") is None
    assert fake_redis.llen(q.processing_key("dead")) == 0


def test_death_after_the_row_bills_nothing_twice_and_still_finalizes(fake_redis, billed, monkeypatch):
    rows, settles = billed
    raw = _held(fake_redis)
    turn_finish.bill_turn("t1", USER, "s1", status="success")  # the worker's own row, then death
    monkeypatch.setattr(turn_recovery, "read_turn_outcome",
                        lambda u, s: {"task_id": "t1", "billed_status": "success"})
    assert turn_recovery.recover_turn("dead", raw) == "merged"
    assert list(rows) == ["t1"] and settles == [USER, USER]
    assert q.status("t1").state == q.DONE


def test_death_after_the_settle_only_runs_the_finalizer(fake_redis, billed):
    rows, _ = billed
    raw = _held(fake_redis)
    q.finish("t1", q.DONE)  # the finalizer's state write landed; its LREM did not
    assert turn_recovery.recover_turn("dead", raw) == "ended"
    assert rows == {} and fake_redis.llen(q.processing_key("dead")) == 0


@pytest.fixture()
def rescues(monkeypatch):
    """The orphan rescue's transcript and session steps, faked: what it was asked to close."""
    closed: list[str] = []

    def rescue_sync(session_id, user_id, reason, language=None, failure=None, task_id=None):
        closed.append(task_id)
        return {"counts": {}}

    monkeypatch.setattr("app.services.agent_orphan_rescue.rescue_incomplete_run_sync", rescue_sync)
    monkeypatch.setattr("app.services.agent_orphan_rescue._flush_queued_deltas", lambda s, u: None)
    monkeypatch.setattr("app.services.agent_orphan_rescue.mark_session_idle", lambda s, t: None)
    monkeypatch.setattr(turn_recovery, "read_turn_outcome", lambda u, s: None)
    return closed


def test_a_running_turn_that_never_merged_is_rescued_here_with_its_row(fake_redis, billed, rescues, monkeypatch):
    rows, _ = billed
    raw = _held(fake_redis)
    monkeypatch.setattr(turn_recovery, "read_turn_outcome",
                        lambda u, s: {"task_id": "an-earlier-turn", "billed_status": "success"})
    assert turn_recovery.recover_turn("dead", raw) == "rescued"
    assert rescues == ["t1"] and rows["t1"]["status"] == "failed"
    assert fake_redis.get("task:rescue:s1") is None  # the rescue released its hold
    assert q.status("t1") == q.TurnStatus(q.FAILED, turn_recovery.LOST_ERROR, worker="dead")
    assert fake_redis.llen(q.processing_key("dead")) == 0


def test_a_lost_turn_whose_session_moved_on_gets_its_row_and_no_rescue(fake_redis, billed, rescues):
    rows, _ = billed
    raw = _held(fake_redis)
    fake_redis.set("task:session:s1", "a-newer-turn", ex=600)
    assert turn_recovery.recover_turn("dead", raw) == "rescued"
    assert rescues == [] and rows["t1"]["status"] == "failed"
    assert fake_redis.get("task:session:s1") == "a-newer-turn"


def test_a_held_turn_with_no_state_ends_failed_with_its_row(fake_redis, billed, rescues):
    rows, _ = billed
    raw = _held(fake_redis)
    fake_redis.delete(q.state_key("t1"))
    assert turn_recovery.recover_turn("dead", raw) == "missing"
    assert q.status("t1").state == q.FAILED
    assert rows["t1"]["status"] == "failed" and rows["t1"]["error_message"] == "turn state missing"


def test_a_held_turn_with_no_state_that_read_a_photo_is_billed_once(fake_redis, billed, rescues):
    """The photo marker lives in the session state, so it outlives the lost state key."""
    rows, _ = billed
    raw = _held(fake_redis)
    fake_redis.delete(q.state_key("t1"))
    billed.state["_photos_read"] = {"turn": "t1"}
    assert turn_recovery.recover_turn("dead", raw) == "missing"
    assert q.status("t1").state == q.FAILED
    assert rows["t1"]["status"] == "success"
    assert "after reading a chat photo" in rows["t1"]["error_message"]


# ── Fix round 1 ──


def test_a_lost_state_key_after_the_merge_bills_the_outcome(fake_redis, billed, rescues, monkeypatch):
    """The state key is gone but the merge committed: billed from its outcome."""
    rows, _ = billed
    raw = _held(fake_redis)
    fake_redis.delete(q.state_key("t1"))
    monkeypatch.setattr(turn_recovery, "read_turn_outcome",
                        lambda u, s: {"task_id": "t1", "billed_status": "success"})
    monkeypatch.setattr("app.agents.tools.in_progress.clear_in_progress", lambda s: None)
    assert turn_recovery.recover_turn("dead", raw) == "merged"
    assert rows["t1"]["status"] == "success"
    assert fake_redis.llen(q.processing_key("dead")) == 0


@pytest.mark.parametrize("branch", ["merged", "missing", "rescued"])
def test_a_row_that_fails_keeps_the_turn_for_the_next_sweep(fake_redis, billed, rescues, monkeypatch, branch):
    """The processing entry goes only once the row is there."""
    rows, _ = billed
    _held(fake_redis)
    if branch == "merged":
        monkeypatch.setattr(turn_recovery, "read_turn_outcome",
                            lambda u, s: {"task_id": "t1", "billed_status": "success"})
        monkeypatch.setattr("app.agents.tools.in_progress.clear_in_progress", lambda s: None)
    if branch == "missing":
        fake_redis.delete(q.state_key("t1"))
    billed.fails.append(True)  # this sweep's write fails
    assert turn_recovery.recover_dead_workers() == 0
    assert fake_redis.llen(q.processing_key("dead")) == 1 and "t1" not in rows
    assert "dead" in fake_redis.smembers(q.WORKERS_KEY)
    assert turn_recovery.recover_dead_workers() == 1  # the next sweep, the DB back
    assert "t1" in rows and fake_redis.llen(q.processing_key("dead")) == 0


def test_a_rescue_already_written_by_the_dead_worker_still_gets_its_row(fake_redis, billed, rescues):
    """The worker wrote the closing line and its marker, then died before its row."""
    rows, _ = billed
    raw = _held(fake_redis)
    fake_redis.set("task:rescued:t1", "1", ex=600)
    assert turn_recovery.recover_turn("dead", raw) == "rescued"
    assert rescues == []  # no second closing line
    assert rows["t1"]["status"] == "failed"


def test_a_lost_turn_that_read_a_photo_is_billed_once(fake_redis, billed, rescues):
    """Its task's photo marker in the state bills it, as the live worker does."""
    rows, _ = billed
    raw = _held(fake_redis)
    billed.state["_photos_read"] = {"turn": "t1"}
    assert turn_recovery.recover_turn("dead", raw) == "rescued"
    assert rows["t1"]["status"] == "success"
    assert "after reading a chat photo" in rows["t1"]["error_message"]


def test_another_turns_photo_marker_bills_nothing(fake_redis, billed, rescues):
    rows, _ = billed
    raw = _held(fake_redis)
    billed.state["_photos_read"] = {"turn": "an-earlier-turn"}
    turn_recovery.recover_turn("dead", raw)
    assert rows["t1"]["status"] == "failed"


def test_a_rescue_that_fails_is_run_again_by_the_next_sweep(fake_redis, billed, rescues, monkeypatch):
    """A claimed rescue that failed is retried, its hold kept — never closed as
    claimed elsewhere and its hold released."""
    from app.services import agent_orphan_rescue

    rows, _ = billed
    _held(fake_redis)
    real = agent_orphan_rescue.rescue_orphaned_run
    calls = []

    def flaky(session_id, user_id, task_id, *, final_attempt=False):
        calls.append(final_attempt)
        if len(calls) == 1:
            fake_redis.delete("task:session:s1")  # as the first pass had cleared the slot
            raise agent_orphan_rescue.QueuedDeltaFlushFailure(session_id)
        return real(session_id, user_id, task_id, final_attempt=final_attempt)

    monkeypatch.setattr(agent_orphan_rescue, "rescue_orphaned_run", flaky)
    assert turn_recovery.recover_dead_workers() == 0
    assert fake_redis.get("task:rescue:s1") == "t1" and "t1" not in rows
    assert fake_redis.llen(q.processing_key("dead")) == 1
    assert turn_recovery.recover_dead_workers() == 1
    assert calls == [False, False] and rescues == ["t1"] and rows["t1"]["status"] == "failed"
    assert fake_redis.get("task:rescue:s1") is None


def test_a_stop_closed_twice_writes_its_closing_line_once(fake_redis, billed, monkeypatch):
    """The request died after the closing line, before its Redis marker: the
    sweep's close finds the task's marker the line carried and writes nothing more."""
    from app.services import agent_run_rescue

    rows, _ = billed
    assert try_acquire_user_task(USER, "s1", "t1")
    q.enqueue(q.make_payload("t1", "s1", USER, "m", None))
    assert q.cancel("t1", "s1", USER) == "queued"
    session_state: dict = {}
    appended = []

    class _Session:
        state = session_state

    class _Service:
        async def get_session(self, **kw):
            return _Session()

    async def append(user_id, session_id, message, delta, **_kw):
        appended.append(message)
        session_state.update(delta)
        return True

    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: _Service())
    monkeypatch.setattr(agent_run_rescue, "append_assistant_message", append)
    monkeypatch.setattr(agent_run_rescue, "read_in_progress", lambda s: ([], [], []))
    monkeypatch.setattr(agent_run_rescue, "clear_in_progress", lambda s: None)
    monkeypatch.setattr(agent_run_rescue, "build_rescue_delta", lambda *a: ({}, {}))
    monkeypatch.setattr(agent_run_rescue, "_restore_turn_message", _no_restore)
    monkeypatch.setattr(agent_run_rescue, "_rescue_image", _nothing)
    monkeypatch.setattr(agent_run_rescue, "_rescue_draws", _nothing)
    monkeypatch.setattr("app.services.agent_rescue_actions.rescue_actions", lambda *a: None)
    monkeypatch.setattr("app.services.sessions.messages.reply_meta_delta", lambda state: {})
    monkeypatch.setattr("app.services.adk_session.reset_session_service", lambda: None)
    monkeypatch.setattr("app.services.adk_session.close_session_service", _nothing_async)

    agent_run_rescue.rescue_incomplete_run_sync("s1", USER, "cancelled", task_id="t1")  # the request's
    # ... it died before mark_task_rescued: the sweep closes the Stop
    fake_redis.delete(q.CANCEL_CLAIM_PREFIX + "t1")
    assert turn_recovery.finish_pending_cancels() == 1
    assert len(appended) == 1 and session_state[agent_run_rescue.RESCUED_TURN_KEY] == "t1"
    assert rows["t1"]["status"] == "cancelled" and q.pending_cancels() == []


async def _no_restore(*a, **kw):
    return False


async def _nothing(*a, **kw):
    return None


async def _nothing_async(*a, **kw):
    return None


def test_the_cancel_claim_is_renewed_while_its_closer_runs(fake_redis, monkeypatch):
    """A slow close keeps its claim, so the sweep never starts a second one."""
    import time as _time

    monkeypatch.setattr(q, "CANCEL_CLAIM_TTL", 1)
    fake_redis.set(q.CANCEL_CLAIM_PREFIX + "t1", q.CANCEL_CLAIM_API, ex=1)
    with q.cancel_claim_held("t1", q.CANCEL_CLAIM_API):
        _time.sleep(1.6)
        assert not q.start_cancel_claim("t1")  # still the API's
    fake_redis.set(q.CANCEL_CLAIM_PREFIX + "t2", "sweep", ex=60)
    fake_redis.expire(q.CANCEL_CLAIM_PREFIX + "t2", 1)
    with q.cancel_claim_held("t2", q.CANCEL_CLAIM_API):  # not its claim: never renewed
        _time.sleep(0.5)
    assert fake_redis.ttl(q.CANCEL_CLAIM_PREFIX + "t2") <= 1


async def test_a_stops_close_that_fails_keeps_its_record_for_the_sweep(fake_redis, billed, monkeypatch):
    """The closing line's write failed: the pending record and the session's hold
    stay, and the sweep closes the turn."""
    rows, _ = billed
    assert try_acquire_user_task(USER, "s1", "t1")
    q.enqueue(q.make_payload("t1", "s1", USER, "m", None))
    assert q.cancel("t1", "s1", USER) == "queued"

    async def failing(session_id, user_id, reason, task_id=None, **_kw):
        raise RuntimeError("db blip")

    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run", failing)
    await turn_finish.close_cancelled("t1")
    assert q.pending_cancels() == ["t1"] and fake_redis.get("task:rescue:s1") == "t1"
    assert "t1" not in rows

    closed = []
    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run_sync",
                        lambda s, u, reason, task_id=None, **_kw: closed.append(task_id))
    fake_redis.delete(q.CANCEL_CLAIM_PREFIX + "t1", "task:rescue:s1")  # the claim and the hold lapsed
    assert turn_recovery.finish_pending_cancels() == 1
    assert closed == ["t1"] and rows["t1"]["status"] == "cancelled" and q.pending_cancels() == []


async def test_a_stops_close_whose_row_fails_keeps_its_record(fake_redis, billed, monkeypatch):
    rows, _ = billed
    assert try_acquire_user_task(USER, "s1", "t1")
    q.enqueue(q.make_payload("t1", "s1", USER, "m", None))
    assert q.cancel("t1", "s1", USER) == "queued"

    async def rescue(session_id, user_id, reason, task_id=None, **_kw):
        return {}

    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run", rescue)
    billed.fails.append(True)
    await turn_finish.close_cancelled("t1")
    assert q.pending_cancels() == ["t1"] and "t1" not in rows


def test_a_newer_turn_keeps_the_retry_from_writing_into_it(fake_redis, billed, monkeypatch):
    rows, _ = billed
    assert try_acquire_user_task(USER, "s1", "t1")
    q.enqueue(q.make_payload("t1", "s1", USER, "m", None))
    assert q.cancel("t1", "s1", USER) == "queued"
    fake_redis.delete(q.CANCEL_CLAIM_PREFIX + "t1", "task:rescue:s1")
    fake_redis.set("task:session:s1", "a-newer-turn", ex=600)
    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run_sync",
                        lambda *a, **kw: pytest.fail("a closing line into a newer turn"))
    assert turn_recovery.finish_pending_cancels() == 1
    assert rows["t1"]["status"] == "cancelled"


def test_the_drain_count_holds_dead_workers_turns_and_half_closed_stops(fake_redis):
    """An empty queue with a dead worker's unrecovered turn, or a Stop not yet
    closed, is not drained."""
    from scripts import turn_deploy

    _held(fake_redis)  # a dead worker's running turn
    assert turn_deploy.counts()[:2] == (0, 1)
    fake_redis.delete(q.processing_key("dead"))
    assert try_acquire_user_task(USER, "s2", "t2")
    q.enqueue(q.make_payload("t2", "s2", USER, "m", None))
    assert q.cancel("t2", "s2", USER) == "queued"
    queued, owed, line = turn_deploy.counts()
    assert (queued, owed) == (1, 1) and "cancels=1" in line  # t2's payload is still in the queue list



def test_the_sweep_keeps_a_queued_turns_slot(fake_redis):
    assert try_acquire_user_task(USER, "s1", "t1")
    q.enqueue(q.make_payload("t1", "s1", USER, "m", None))
    fake_redis.expire("task:session:s1", 5)
    assert turn_recovery.renew_queued_slots() == 1
    assert fake_redis.ttl("task:session:s1") > 500


def test_the_sweep_closes_a_stop_whose_request_died_after_the_cancel(fake_redis, billed, monkeypatch):
    rows, _ = billed
    assert try_acquire_user_task(USER, "s1", "t1")
    q.enqueue(q.make_payload("t1", "s1", USER, "m", "sonnet"))
    assert q.cancel("t1", "s1", USER) == "queued"  # ... and the request died here
    rescued = []
    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run_sync",
                        lambda s, u, reason, task_id=None, **_kw: rescued.append((s, reason)))
    assert turn_recovery.finish_pending_cancels() == 0  # the API's own claim has not lapsed
    fake_redis.delete(q.CANCEL_CLAIM_PREFIX + "t1")
    assert turn_recovery.finish_pending_cancels() == 1
    assert rescued == [("s1", "cancelled")]
    assert rows["t1"]["status"] == "cancelled"
    assert fake_redis.get("task:rescue:s1") is None
    assert q.pending_cancels() == []


async def test_the_stops_own_request_closes_a_queued_turn(fake_redis, billed, monkeypatch):
    rows, _ = billed
    assert try_acquire_user_task(USER, "s1", "t1")
    q.enqueue(q.make_payload("t1", "s1", USER, "m", None))
    assert q.cancel("t1", "s1", USER) == "queued"
    closed = []

    async def rescue(session_id, user_id, reason, task_id=None, **_kw):
        closed.append(reason)
        return {}

    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run", rescue)
    await turn_finish.close_cancelled("t1")
    await turn_finish.close_cancelled("t1")  # a retry after it closed: nothing twice
    assert closed == ["cancelled"] and list(rows) == ["t1"]
    assert fake_redis.get("task:rescue:s1") is None


# ── fix round 2: a terminal failed turn still in a dead worker's list gets its row ─────
def test_a_failed_turn_left_in_a_dead_workers_list_has_its_row_before_the_entry_goes(fake_redis, billed):
    rows, _ = billed
    raw = _held(fake_redis, claim=False)
    q.finish("t1", q.FAILED, "lost", from_states=(q.QUEUED,))  # ended, its row never written
    billed.fails.append(True)
    with pytest.raises(turn_finish.TurnNotSettled):
        turn_recovery.recover_turn("dead", raw)
    assert fake_redis.llen(q.processing_key("dead")) == 1  # kept for the next sweep
    assert turn_recovery.recover_turn("dead", raw) == "ended"
    assert rows["t1"]["status"] == "failed" and fake_redis.llen(q.processing_key("dead")) == 0


def test_a_slotless_queued_turn_a_worker_could_not_bill_is_settled_never_requeued(fake_redis, billed):
    """The claim's ``not_owner`` (its slot gone) whose row failed: the worker drained with
    the entry kept; the sweep writes the row and ends it, never hands it to another worker."""
    rows, _ = billed
    raw = _held(fake_redis, claim=False)
    fake_redis.delete("task:session:s1")
    assert turn_recovery.recover_turn("dead", raw) == "lost"
    assert rows["t1"]["status"] == "failed" and q.status("t1").state == q.FAILED
    assert fake_redis.llen(q.QUEUE_KEY) == 0 and fake_redis.llen(q.processing_key("dead")) == 0


# ── fix round 2: a transcript append that fails keeps the turn until it is closed ─────
def test_a_transcript_append_that_fails_once_keeps_the_turn_and_the_retry_closes_it(
        fake_redis, billed, rescues, monkeypatch):
    rows, _ = billed
    _held(fake_redis)
    lines: list[str] = []

    def rescue_sync(session_id, user_id, reason, language=None, failure=None, task_id=None):
        if not lines and not getattr(rescue_sync, "failed", False):
            rescue_sync.failed = True
            raise ConnectionError("the append's DB connection dropped")
        lines.append(task_id)
        return {"counts": {}}

    monkeypatch.setattr("app.services.agent_orphan_rescue.rescue_incomplete_run_sync", rescue_sync)
    assert turn_recovery.recover_dead_workers() == 0  # the first pass fails
    assert fake_redis.llen(q.processing_key("dead")) == 1  # its entry kept
    assert fake_redis.get("task:rescue:s1") == "t1"  # and its hold
    assert "t1" not in rows  # no row ahead of its closing line
    assert turn_recovery.recover_dead_workers() == 1
    assert lines == ["t1"] and rows["t1"]["status"] == "failed"
    assert fake_redis.llen(q.processing_key("dead")) == 0


def test_a_deleted_session_counts_as_closed(fake_redis, billed, rescues, monkeypatch):
    rows, _ = billed
    raw = _held(fake_redis)
    monkeypatch.setattr("app.services.agent_orphan_rescue.rescue_incomplete_run_sync",
                        lambda *a, **k: {"rescued": False, "counts": {}, "message": None})
    assert turn_recovery.recover_turn("dead", raw) == "rescued"
    assert rows["t1"]["status"] == "failed" and fake_redis.llen(q.processing_key("dead")) == 0


def test_the_last_attempt_closes_the_turn_even_when_its_transcript_cannot_be_written(
        fake_redis, billed, rescues, monkeypatch):
    rows, _ = billed
    raw = _held(fake_redis)

    def broken(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr("app.services.agent_orphan_rescue.rescue_incomplete_run_sync", broken)
    for _ in range(turn_recovery.RESCUE_ATTEMPTS - 1):
        with pytest.raises(Exception):
            turn_recovery.recover_turn("dead", raw)
    assert turn_recovery.recover_turn("dead", raw) == "rescued"  # never retried forever
    assert rows["t1"]["status"] == "failed" and fake_redis.llen(q.processing_key("dead")) == 0


# ── fix round 2: one sweep's lease is never deleted by another ─────────────────────────
def test_two_overlapping_sweeps_never_delete_each_others_lease(fake_redis, billed, rescues, monkeypatch):
    """Sweep 1 stalls in a rescue past its lease and sweep 2 takes it: sweep 1 settles no
    further turn (the fence) and its release leaves sweep 2's lease alone."""
    lock = turn_recovery.RECOVER_LOCK_PREFIX + "dead"
    _held(fake_redis, "t1", "s1")
    _held(fake_redis, "t2", "s2")
    seen = []

    def stalled(worker_id, raw):
        seen.append(json.loads(raw)["task_id"])
        fake_redis.set(lock, "sweep-2", ex=120)  # sweep 1's lease lapsed; sweep 2 holds it now
        return "rescued"

    monkeypatch.setattr(turn_recovery, "recover_turn", stalled)
    assert turn_recovery.recover_dead_workers() == 1
    assert len(seen) == 1  # the second turn is sweep 2's
    assert fake_redis.get(lock) == "sweep-2"
    assert "dead" in fake_redis.smembers(q.WORKERS_KEY)


def test_a_sweep_renews_its_lease_while_a_rescue_blocks(fake_redis, billed, rescues, monkeypatch):
    import time as _time

    lock = turn_recovery.RECOVER_LOCK_PREFIX + "dead"
    _held(fake_redis)
    monkeypatch.setattr(turn_recovery, "RECOVER_LOCK_TTL", 2)
    ttls = []

    def slow(worker_id, raw):
        _time.sleep(1.2)  # past half the lease: the renewal keeps it
        ttls.append(fake_redis.ttl(lock))
        return "rescued"

    monkeypatch.setattr(turn_recovery, "recover_turn", slow)
    turn_recovery.recover_dead_workers()
    assert ttls and ttls[0] >= 1
    assert fake_redis.get(lock) is None  # released: it was still this sweep's


# ── fix round 2: a late close of an older Stop carries that turn's own message ─────────
def test_a_stops_late_close_after_a_newer_turn_ran_hands_the_rescue_its_own_turn(fake_redis, billed, monkeypatch):
    """A's close failed, its hold expired, B ran and ended (no slot left): the sweep's
    retry may take the hold, and the rescue gets A's own message and send time, which it
    restores instead of reading B's session state (agent_run_rescue._close_superseded)."""
    rows, _ = billed
    assert try_acquire_user_task(USER, "s1", "A")
    q.enqueue(q.make_payload("A", "s1", USER, "A: write about tea", "sonnet"))
    assert q.cancel("A", "s1", USER) == "queued"
    fake_redis.delete(q.CANCEL_CLAIM_PREFIX + "A", "task:rescue:s1", "task:session:s1")  # B came and went
    seen = []
    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run_sync",
                        lambda s, u, reason, task_id=None, own_turn=None, **_kw: seen.append((task_id, own_turn)))
    assert turn_recovery.finish_pending_cancels() == 1
    [(task_id, own)] = seen
    assert task_id == "A" and own["message"] == "A: write about tea" and own["sent_at"] > 0
    assert rows["A"]["status"] == "cancelled"


@pytest.mark.parametrize('paid_chat', [False, True])
def test_terminal_failed_turn_recovers_checkpoint_photos_model_and_calls(fake_redis, billed, paid_chat):
    from app.services.turn_subscription import checkpoint
    from app.plans import SUBSCRIPTION_PART

    raw = _held(fake_redis)
    facts = {'task_id': 't1', 'sequence': 1, 'model_slug': 'codex-subscription',
             'chat_provider': 'codex', 'paid_chat': paid_chat, 'calls': {'opaque': 1},
             'call_providers': {'codex': {'opaque': 1}}}
    assert checkpoint(facts, USER, 's1')
    billed.state.update({'models': {'slug': 'sonnet'}, '_photos_read': {'turn': 't1'},
                         '_turn_charges': {'photo:1': {'part': 'photos', 'sub': 'codex'}}})
    q.finish('t1', q.FAILED)
    assert turn_recovery.recover_turn('dead', raw) == 'ended'
    row = billed[0]['t1']
    assert row['model'] == 'codex-subscription' and row['status'] == 'failed'
    assert row['parts'][SUBSCRIPTION_PART]['calls'] == {'opaque': 1}
    assert set(row['parts']) == {SUBSCRIPTION_PART}
    assert row['status'] == 'failed'  # record_agent_request never bills this status


def test_terminal_failed_api_photo_read_keeps_free_failed_row_and_queued_model(fake_redis, billed):
    raw = _held(fake_redis)
    billed.state.update({"models": {"slug": "gpt"}, "_photos_read": {"turn": "t1"},
                         "_turn_charges": {"photo:1": {"part": "photos"}}})
    q.finish("t1", q.FAILED, "worker lost")
    assert turn_recovery.recover_turn("dead", raw) == "ended"
    row = billed[0]["t1"]
    assert row["status"] == "failed" and row["parts"] is None
    assert row["model"] == "sonnet" and row["error_message"] == "worker lost"


def test_api_recovery_model_fallback_preserves_queue_and_orphan_metadata(fake_redis, billed):
    billed.state["models"] = {"slug": "gpt"}
    assert turn_recovery.lost_turn_model(USER, "s1", "t1", "sonnet") == "sonnet"
    assert turn_recovery.lost_turn_model(USER, "s1", "t1", "sonnet", api_fallback=False) is None
    assert turn_recovery.lost_turn_model(USER, "s1", "t1") is None


@pytest.mark.parametrize("subscription", [False, True])
def test_terminal_failed_recovery_stores_zero_credits_and_keeps_historical_calls(
    fake_redis, db, user, monkeypatch, subscription,
):
    from app.models.agent_request import AgentRequest
    from app.plans import SUBSCRIPTION_PART
    from app.services.turn_subscription import checkpoint

    def no_adapter():
        pytest.fail("Historical recovery must not import the optional adapter")
    monkeypatch.setattr("app.services.llm.local_ai_loader._import_adapter", no_adapter)
    task_id, session_id, user_id = "failed-photo", "failed-photo-session", str(user.id)
    assert try_acquire_user_task(user_id, session_id, task_id)
    raw = q.make_payload(task_id, session_id, user_id, "hello", "sonnet")
    q.enqueue(raw)
    fake_redis.lmove(q.QUEUE_KEY, q.processing_key("dead"), "RIGHT", "LEFT")
    assert q.claim_start(task_id, session_id, "dead") == "claimed"
    state = {"models": {"slug": "gpt"}, "_photos_read": {"turn": task_id},
             "_turn_charges": {"photo:1": {"part": "photos", **({"sub": "codex"} if subscription else {})}}}
    monkeypatch.setattr(turn_recovery, "read_state_value", lambda u, s, key: state.get(key))
    if subscription:
        assert checkpoint({"task_id": task_id, "sequence": 1, "model_slug": "codex-subscription",
                           "chat_provider": "codex", "calls": {"opaque": 1},
                           "call_providers": {"codex": {"opaque": 1}}}, user_id, session_id)
    q.finish(task_id, q.FAILED, "worker lost")
    assert turn_recovery.recover_turn("dead", raw) == "ended"
    row = db.query(AgentRequest).filter(AgentRequest.task_id == task_id).one()
    assert row.status == "failed" and row.credits == 0
    assert row.model == ("codex-subscription" if subscription else "sonnet")
    if subscription:
        assert row.charges == {SUBSCRIPTION_PART: {"provider": "codex", "chat": 1, "photos": 1,
                                                  "calls": {"opaque": 1}}}
    else:
        assert row.charges is None
