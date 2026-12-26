"""The turn worker: many turns on one loop, Stop, the time limit, the hard limit, the
turn's threads, the drain, liveness and the loop watchdog.
No model is called: ``run_agent`` is a stand-in coroutine."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time

import pytest

from app.services import turn_queue as q, turn_threads
from app.services.agent_error import AgentError
from app.services.task_redis import set_task_cancelled, try_acquire_user_task
from app.turn_worker import liveness, process, turn
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.unit

USER = "00000000-0000-0000-0000-000000000001"


@pytest.fixture()
def worker_env(fake_redis, monkeypatch):
    """The turn's collaborators that would reach the DB, product analytics or a model."""
    monkeypatch.setattr("app.services.agent_runner._turn_user", lambda user_id: None)
    seen = {"rows": [], "rescues": [], "events": [], "order": [], "outcome": None, "row_fails": False}

    def bill(task_id, user_id, session_id, **kw):
        if seen["row_fails"]:
            return False
        seen["rows"].append({"task_id": task_id, **kw})
        seen["order"].append("row")
        return True

    async def rescue(session_id, user_id, reason, failure=None, task_id=None):
        seen["rescues"].append(reason)
        seen["order"].append("rescue")
        return {}

    monkeypatch.setattr("app.services.turn_finish.bill_turn", bill)
    monkeypatch.setattr("app.services.agent_run_rescue.rescue_incomplete_run", rescue)
    # The session state's _turn_outcome, as run_agent's merge writes it (None: not merged).
    monkeypatch.setattr("app.services.turn_recovery.read_turn_outcome", lambda u, s: seen["outcome"])
    monkeypatch.setattr("app.agents.tools.in_progress.clear_in_progress", lambda s: None)
    monkeypatch.setattr(turn, "BILL_RETRY_S", (0.01,))
    monkeypatch.setattr("app.services.analytics.capture", lambda **kw: seen["events"].append(kw["event"]))
    monkeypatch.setattr("app.services.agent_turn_timing.capture_turn_timing", lambda **kw: None)
    return seen


def _claimed(r, task="t1", session="s1", worker="w1") -> tuple[dict, str]:
    assert try_acquire_user_task(USER, session, task)
    raw = q.make_payload(task, session, USER, "hello", "sonnet")
    q.enqueue(raw)
    r.lmove(q.QUEUE_KEY, q.processing_key(worker), "RIGHT", "LEFT")
    assert q.claim_start(task, session, worker) == "claimed"
    return json.loads(raw), raw


def _agent(monkeypatch, fn):
    monkeypatch.setattr("app.services.agent_runner.run_agent", fn)


async def test_turns_run_side_by_side_on_one_loop(fake_redis, worker_env, monkeypatch):
    async def run_agent(session_id, user_id, message, run_token=None, turn_outcome=None, *, acting_user=None):
        await asyncio.sleep(0.4)
        return {"billable": True, "answered_model": "gpt"}

    _agent(monkeypatch, run_agent)
    turns = [_claimed(fake_redis, f"t{i}", f"s{i}") for i in range(3)]  # one user's cap: 3
    started = time.monotonic()
    ended = await asyncio.gather(*(turn.run_turn(p, raw, "w1") for p, raw in turns))
    assert time.monotonic() - started < 0.9  # three 0.4 s turns, not 1.2 s in a row
    assert ended == [q.DONE] * 3
    assert {r["task_id"] for r in worker_env["rows"]} == {"t0", "t1", "t2"}
    assert all(r["status"] == "success" and r["model"] == "gpt" for r in worker_env["rows"])
    assert fake_redis.llen(q.processing_key("w1")) == 0
    assert fake_redis.get("task:session:s0") is None


async def test_a_turn_that_bills_nothing_is_recorded_noop(fake_redis, worker_env, monkeypatch):
    async def run_agent(*a, **kw):
        return {"billable": False}

    _agent(monkeypatch, run_agent)
    payload, raw = _claimed(fake_redis)
    assert await turn.run_turn(payload, raw, "w1") == q.DONE
    assert worker_env["rows"][0]["status"] == "noop" and worker_env["rows"][0]["model"] == "sonnet"


async def test_a_stop_ends_the_turn_within_a_poll_and_keeps_its_output(fake_redis, worker_env, monkeypatch):
    async def run_agent(*a, **kw):
        await asyncio.sleep(30)

    _agent(monkeypatch, run_agent)
    payload, raw = _claimed(fake_redis)
    fake_redis.set("task:rescue:s1", "t1", ex=60)
    task = asyncio.ensure_future(turn.run_turn(payload, raw, "w1"))
    await asyncio.sleep(0.1)
    set_task_cancelled("t1")
    started = time.monotonic()
    assert await asyncio.wait_for(task, 3) == q.DONE
    assert time.monotonic() - started < turn.CANCEL_POLL_S + 0.5
    assert worker_env["rescues"] == ["cancelled"]
    assert worker_env["rows"][0]["status"] == "cancelled"
    assert "agent_request_cancelled" in worker_env["events"]
    assert fake_redis.get("task:rescue:s1") is None
    assert fake_redis.get("task:session:s1") is None


async def test_the_time_limit_closes_the_turn_failed(fake_redis, worker_env, monkeypatch):
    async def run_agent(*a, **kw):
        await asyncio.sleep(30)

    _agent(monkeypatch, run_agent)
    monkeypatch.setattr(turn, "TURN_TIMEOUT_S", 0.3)
    payload, raw = _claimed(fake_redis)
    assert await asyncio.wait_for(turn.run_turn(payload, raw, "w1"), 3) == q.FAILED
    assert q.status("t1").error == turn.TIMEOUT_ERROR
    assert worker_env["rescues"] == ["timeout"]
    assert worker_env["rows"][0]["status"] == "failed"
    assert fake_redis.get("task:session:s1") == "t1"  # a failed turn's slot waits for the page's read


async def test_an_agent_error_shows_its_user_line(fake_redis, worker_env, monkeypatch):
    async def run_agent(*a, **kw):
        raise AgentError("provider 402", "Your model is out of credits.", code="credits")

    _agent(monkeypatch, run_agent)
    payload, raw = _claimed(fake_redis)
    assert await turn.run_turn(payload, raw, "w1") == q.FAILED
    assert q.status("t1").error == "Your model is out of credits."
    assert worker_env["rows"][0]["error_message"] == "provider 402"


async def test_a_turn_that_ignores_its_stop_keeps_its_keys_past_the_hard_limit(fake_redis, worker_env, monkeypatch):
    released = asyncio.Event()

    async def run_agent(*a, **kw):
        while not released.is_set():
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                continue  # a coroutine that swallows cancellation (until the test ends)

    _agent(monkeypatch, run_agent)
    monkeypatch.setattr(turn, "HARD_LIMIT_S", 0.3)
    payload, raw = _claimed(fake_redis)
    task = asyncio.ensure_future(turn.run_turn(payload, raw, "w1"))
    await asyncio.sleep(0.1)
    set_task_cancelled("t1")
    try:
        assert await asyncio.wait_for(task, 3) is None
    finally:
        released.set()
    assert q.status("t1").state == q.RUNNING
    assert fake_redis.get("task:session:s1") == "t1"
    assert fake_redis.llen(q.processing_key("w1")) == 1
    assert worker_env["rows"] == [] and worker_env["rescues"] == []


async def test_a_stopped_turns_thread_runs_no_new_op_and_ends_before_the_rescue(fake_redis, worker_env, monkeypatch):
    """``schedule_ops.run_plan``'s shape: a thread that checks the Stop before each op."""
    from app.agents.tools.in_progress import turn_stopped

    asyncio.get_running_loop().set_default_executor(turn_threads.TurnTrackingExecutor(4))
    monkeypatch.setattr(turn, "CANCEL_POLL_S", 0.01)  # the turn is cancelled mid-op
    ops: list[tuple[int, bool]] = []

    def run_plan():
        for n in range(20):
            if n and turn_stopped("t1"):
                break
            time.sleep(0.3)
            ops.append((n, turn_stopped("t1")))
        worker_env["order"].append("thread end")

    async def run_agent(*a, **kw):
        await asyncio.to_thread(run_plan)

    _agent(monkeypatch, run_agent)
    payload, raw = _claimed(fake_redis)
    task = asyncio.ensure_future(turn.run_turn(payload, raw, "w1"))
    await asyncio.sleep(0.45)
    set_task_cancelled("t1")
    assert await asyncio.wait_for(task, 5) == q.DONE
    assert len(ops) < 20
    assert [stopped for _, stopped in ops].count(True) <= 1  # at most the op in flight
    assert worker_env["order"][:2] == ["thread end", "rescue"]


async def test_run_off_loop_calls_join_the_turn(fake_redis):
    from app.services.loop_safe_locks import run_off_loop

    registry, token = turn_threads.begin()
    try:
        gate = threading.Event()
        call = asyncio.ensure_future(run_off_loop(gate.wait, 5))
        await asyncio.sleep(0.05)
        assert len(registry) == 1
        call.cancel()  # the awaiter goes; the thread does not
        await asyncio.sleep(0.05)
        assert await turn_threads.wait_all(registry, 0.1) is False
        gate.set()
        assert await turn_threads.wait_all(registry, 2) is True
    finally:
        turn_threads.end(token)


async def test_a_claim_that_loses_drops_the_delivery(fake_redis, worker_env):
    assert try_acquire_user_task(USER, "s1", "t1")
    raw = q.make_payload("t1", "s1", USER, "m", None)
    q.enqueue(raw)
    fake_redis.lmove(q.QUEUE_KEY, q.processing_key("w1"), "RIGHT", "LEFT")
    set_task_cancelled("t1")
    assert await turn.claim(json.loads(raw), raw, "w1") is False
    assert fake_redis.llen(q.processing_key("w1")) == 0
    assert q.status("t1").state == q.QUEUED  # the Stop's own cancel closes it


async def test_a_claimed_payload_with_no_state_is_closed_failed(fake_redis, worker_env):
    raw = q.make_payload("t1", "s1", USER, "m", None)
    fake_redis.lpush(q.processing_key("w1"), raw)
    assert await turn.claim(json.loads(raw), raw, "w1") is False
    assert worker_env["rescues"] == ["failed"]
    assert worker_env["rows"][0]["status"] == "failed"
    assert q.status("t1").state == q.FAILED


async def test_the_claim_loop_takes_only_what_it_can_run_and_drains(fake_redis, monkeypatch):
    from fakeredis import FakeAsyncRedis

    monkeypatch.setattr("redis.asyncio.from_url",
                        lambda *a, **kw: FakeAsyncRedis(server=fake_redis.fake_server, decode_responses=True))
    for i in range(3):
        assert try_acquire_user_task(USER, f"s{i}", f"t{i}")
        q.enqueue(q.make_payload(f"t{i}", f"s{i}", USER, "m", None))
    running, peak, queued_seen = set(), [0], []

    async def fake_turn(self, payload, raw, sem):
        running.add(payload["task_id"])
        peak[0] = max(peak[0], len(running))
        queued_seen.append(fake_redis.llen(q.QUEUE_KEY))
        await asyncio.sleep(0.3)
        running.discard(payload["task_id"])
        q.remove_processing(self.id, raw)
        sem.release()

    monkeypatch.setattr(process.TurnWorker, "_turn", fake_turn)
    monkeypatch.setattr(process, "BLMOVE_TIMEOUT_S", 0.1)
    worker = process.TurnWorker(2, worker_id="w1")
    loop_task = asyncio.ensure_future(worker._claim_loop(asyncio.Semaphore(2)))
    await asyncio.sleep(0.15)
    assert peak[0] == 2 and queued_seen[:2] == [1, 1]  # the third waits in the queue, not here
    worker.drain("SIGTERM")
    await asyncio.wait_for(loop_task, 2)
    if worker.tasks:
        await asyncio.wait(worker.tasks, timeout=2)
    assert fake_redis.llen(q.QUEUE_KEY) == 1  # never claimed: the next worker's
    assert fake_redis.llen(q.processing_key("w1")) == 0


def test_liveness_renews_only_what_each_turn_still_owns(fake_redis):
    fake_redis.set("task:session:s1", "t1", ex=5)
    fake_redis.sadd(f"task:user:{USER}", "s1")
    fake_redis.set("adk:session:busy:s1", "t1", ex=5)
    fake_redis.set("task:cancelled:t1", "1", ex=5)
    fake_redis.set("task:session:s2", "someone-else", ex=5)
    beats = []
    live = liveness.Liveness("w1", lambda: [liveness.HeldTurn("t1", "s1", USER),
                                            liveness.HeldTurn("t2", "s2", USER)],
                             on_beat=lambda: beats.append(1))
    live.beat_once()
    assert fake_redis.ttl(q.alive_key("w1")) == liveness.ALIVE_TTL
    assert fake_redis.ttl("task:session:s1") > 500
    assert fake_redis.ttl("adk:session:busy:s1") > 500
    assert fake_redis.ttl("task:cancelled:t1") > 5
    assert fake_redis.ttl("task:session:s2") <= 5  # not this turn's slot
    assert fake_redis.exists("task:hb:t1") and beats == [1]


def test_liveness_ends_the_process_when_redis_refuses_too_long(monkeypatch):
    monkeypatch.setattr(liveness, "BEAT_S", 0.01)
    monkeypatch.setattr(liveness, "RENEW_FAIL_EXIT_S", 0.1)

    def down():
        raise ConnectionError("redis down")

    monkeypatch.setattr("app.services.task_redis.get_redis", down)
    exits = []
    live = liveness.Liveness("w1", lambda: [], exit_fn=exits.append)
    live.start()
    live.join(timeout=3)
    assert exits and "not renewed" in exits[0]


async def test_the_watchdog_names_the_turn_that_blocks_the_loop(caplog, monkeypatch):
    exits = []
    dog = liveness.Watchdog(asyncio.get_running_loop(), exit_fn=exits.append)
    ticker = asyncio.ensure_future(dog.ticker())
    dog.start()

    async def blocking_turn():
        liveness.CURRENT_TURN.set("t-blocker")
        await asyncio.sleep(0.1)
        time.sleep(0.5)  # sync work on the loop

    try:
        with caplog.at_level(logging.WARNING, logger="turn_worker.loop_lag"):
            await asyncio.ensure_future(blocking_turn())
            await asyncio.sleep(0.1)
    finally:
        dog.stop()
        ticker.cancel()
    warned = [r.getMessage() for r in caplog.records if "event loop blocked" in r.getMessage()]
    assert warned and "t-blocker" in warned[0] and "blocking_turn" in warned[0]
    assert exits == []


# ── Fix round 1 ─────────────────────────────────────


@pytest.mark.parametrize("ending", ["stop", "error", "timeout"])
async def test_a_turn_that_merged_before_its_stop_timeout_or_error_bills_its_outcome(
        fake_redis, worker_env, monkeypatch, ending):
    """The merge committed (its _turn_outcome), then a Stop, the time limit or the
    thread-shadow sync's error landed: the saved posts are billed, never a failed row."""
    async def run_agent(*a, **kw):
        worker_env["outcome"] = {"task_id": "t1", "status": "done", "model": "sonnet",
                                 "billed_status": "success", "enriched": True}
        if ending == "error":
            raise RuntimeError("thread shadow sync failed")
        await asyncio.sleep(30)

    _agent(monkeypatch, run_agent)
    monkeypatch.setattr(turn, "TURN_TIMEOUT_S", 0.3 if ending == "timeout" else 30)
    payload, raw = _claimed(fake_redis)
    task = asyncio.ensure_future(turn.run_turn(payload, raw, "w1"))
    await asyncio.sleep(0.1)
    if ending == "stop":
        set_task_cancelled("t1")
    assert await asyncio.wait_for(task, 3) == q.DONE
    assert [(r["status"], r["enriched"]) for r in worker_env["rows"]] == [("success", True)]
    assert worker_env["rescues"] == []  # its posts are saved: no closing line
    assert fake_redis.llen(q.processing_key("w1")) == 0


async def test_an_earlier_turns_outcome_never_bills_this_one(fake_redis, worker_env, monkeypatch):
    async def run_agent(*a, **kw):
        raise RuntimeError("boom")

    _agent(monkeypatch, run_agent)
    worker_env["outcome"] = {"task_id": "an-earlier-turn", "billed_status": "success"}
    payload, raw = _claimed(fake_redis)
    assert await turn.run_turn(payload, raw, "w1") == q.FAILED
    assert worker_env["rows"][0]["status"] == "failed"


async def test_a_row_that_cannot_be_written_leaves_the_turn_for_the_recovery(fake_redis, worker_env, monkeypatch):
    """A failed insert keeps the processing entry and the turn's state; the worker
    drains, so the recovery settles it once this process is gone."""
    from app.services.turn_finish import TurnNotSettled

    async def run_agent(*a, **kw):
        return {"billable": True}

    _agent(monkeypatch, run_agent)
    worker_env["row_fails"] = True
    payload, raw = _claimed(fake_redis)
    with pytest.raises(TurnNotSettled):
        await turn.run_turn(payload, raw, "w1")
    assert fake_redis.llen(q.processing_key("w1")) == 1
    assert q.status("t1").state == q.RUNNING

    worker = process.TurnWorker(1, worker_id="w1")
    worker.known.add(raw)
    sem = asyncio.Semaphore(0)
    monkeypatch.setattr("app.turn_worker.turn.claim", _always_claimed)
    await worker._turn(payload, raw, sem)
    assert worker.draining.is_set() and raw in worker.known  # left: never re-run, never dropped
    assert [h.task_id for h in worker.held_turns()] == ["t1"]  # its keys stay renewed until exit
    assert fake_redis.llen(q.processing_key("w1")) == 1


async def _always_claimed(payload, raw, worker_id):
    return True


async def test_a_claim_whose_answer_was_lost_runs_the_turn_it_moved(fake_redis, monkeypatch):
    """BLMOVE moved the turn and its answer was lost (a timeout): the worker reads
    its own processing list before the next claim and runs the turn it does not know."""
    from fakeredis import FakeAsyncRedis

    real = FakeAsyncRedis(server=fake_redis.fake_server, decode_responses=True)

    class LosesFirstAnswer:
        lost = False

        async def blmove(self, *a, **kw):
            raw = await real.blmove(*a, **kw)
            if raw is not None and not self.lost:
                self.lost = True
                raise TimeoutError("answer lost after the move")
            return raw

        def __getattr__(self, name):
            return getattr(real, name)

    monkeypatch.setattr("redis.asyncio.from_url", lambda *a, **kw: LosesFirstAnswer())
    for task in ("t1", "t2"):  # t2: the next claim's, so no claim waits on an empty queue
        assert try_acquire_user_task(USER, f"s-{task}", task)
        q.enqueue(q.make_payload(task, f"s-{task}", USER, "m", None))
    ran = []

    async def fake_turn(self, payload, raw, sem):
        ran.append(payload["task_id"])
        q.remove_processing(self.id, raw)
        self.known.discard(raw)
        sem.release()
        if len(ran) == 2:
            self.drain("test")

    monkeypatch.setattr(process.TurnWorker, "_turn", fake_turn)
    monkeypatch.setattr(process, "BLMOVE_TIMEOUT_S", 0.1)
    worker = process.TurnWorker(2, worker_id="w1")
    await asyncio.wait_for(worker._claim_loop(asyncio.Semaphore(2)), 3)
    if worker.tasks:
        await asyncio.wait(worker.tasks, timeout=2)
    assert ran == ["t1", "t2"] and fake_redis.llen(q.processing_key("w1")) == 0


def test_liveness_keeps_a_waiting_turns_slot_while_beat_is_down(fake_redis):
    """A deploy stops celery-beat (the sweep) for its worker swaps; the turn
    workers' own beat keeps every queued turn's slot, and only a slot still that turn's."""
    assert try_acquire_user_task(USER, "s1", "t1")
    q.enqueue(q.make_payload("t1", "s1", USER, "m", None))
    fake_redis.expire("task:session:s1", 5)
    q.enqueue(q.make_payload("t2", "s2", USER, "m", None))
    fake_redis.set("task:session:s2", "a-newer-turn", ex=5)
    liveness.Liveness("w1", lambda: []).beat_once()
    assert fake_redis.ttl("task:session:s1") > 500
    assert fake_redis.ttl("task:session:s2") <= 5


def test_the_boot_warm_up_builds_what_a_first_turn_compiled_on_the_loop(monkeypatch):
    """X's link pattern (prod 0.7-0.9 s) and the chat's graph are built before the loop; nothing it
    warms stops the worker, and no Runner or session service is left behind."""
    import sys

    from app.services import adk_session, agent_runner, post_length
    from app.turn_worker import process

    monkeypatch.setattr(process, "_warm_adk_session_query", lambda: (_ for _ in ()).throw(RuntimeError("no db")))
    # Start from no session service: an earlier test on this xdist worker may have built the process's one
    # (GitHub CI); the warm-up must not build one.
    monkeypatch.setattr(adk_session, "_session_service", None)
    post_length._url_re.cache_clear()
    runners = dict(agent_runner._runners)
    process.warm_caches()
    assert post_length._url_re.cache_info().currsize == 1
    assert "app.agents.graph.agent_v2.workflow" in sys.modules
    assert agent_runner._runners == runners and adk_session._session_service is None


@pytest.mark.usefixtures("fake_redis")
async def test_subscription_failure_passes_structured_fields_to_rescue(monkeypatch):
    from app.services.agent_error import AgentError
    from app.services.llm.local_ai import SubscriptionError
    from app.services import agent_run_rescue

    seen = []
    async def rescue(*a, **kw):
        seen.append(kw)
        return {}
    monkeypatch.setattr(agent_run_rescue, 'rescue_incomplete_run', rescue)
    exc = AgentError.from_exception(SubscriptionError('codex', 'limited', resets_at='2026-12-03T14:00:00Z'))
    await turn._rescue('s', USER, 'failed', 't', failure=exc.code, failure_line=exc.user_message,
                       subscription_failure=exc.subscription_failure)
    assert seen[0]['subscription_failure'] == {'provider': 'codex', 'code': 'limited',
                                              'resets_at': '2026-12-03T14:00:00Z'}


@pytest.mark.parametrize("ending", ["error", "cancelled"])
async def test_parent_turn_keeps_answered_subscription_calls_when_child_exits_without_checkpoint(
    fake_redis, worker_env, monkeypatch, _no_unmocked_http, ending,  # noqa: F811
):
    from types import SimpleNamespace
    from app.plans import SUBSCRIPTION_PART
    from app.services.llm import local_ai
    from app.services.llm.local_ai_access import permissions
    from tests.support.local_ai_bridge import turn_on
    turn_on(monkeypatch, _no_unmocked_http)
    user = SimpleNamespace(agent_preferences={"local_subscriptions": {"codex": True}})
    monkeypatch.setattr("app.services.agent_runner._turn_user", lambda user_id: user)
    started = asyncio.Event()
    async def agent(*args, **kwargs):
        # The real run_agent enters a nested turn then executes in a child task.
        with local_ai.turn():
            local_ai.rebind({"models": {"slug": "codex-subscription"}})
            __import__("local_ai.runtime", fromlist=["_answered"])._answered("codex", "opaque-answer", "proof")
            started.set()
            if ending == "error":
                raise RuntimeError("crashed before checkpoint")
            await asyncio.sleep(30)
    _agent(monkeypatch, agent)
    # Rescue has no durable billing checkpoint (Redis loss / failure before first persisted answer).
    # Only the outer parent's shared in-memory holder can retain the answered call.
    async def rescue(*args, **kwargs):
        return {}
    monkeypatch.setattr(turn, "_rescue", rescue)
    payload, raw = _claimed(fake_redis)
    with permissions({}):  # worker begins without an authenticated HTTP request
        task = asyncio.create_task(turn.run_turn(payload, raw, "w1"))
        await started.wait()
        if ending == "cancelled":
            set_task_cancelled("t1")
        assert await asyncio.wait_for(task, 3) == (q.DONE if ending == "cancelled" else q.FAILED)
        assert local_ai.turn_usage() == {}
    assert worker_env["rows"][0]["parts"][SUBSCRIPTION_PART]["calls"] == {"opaque-answer": 1}


@pytest.mark.parametrize('ending', ['error', 'cancelled'])
async def test_parent_rescue_helpers_inherit_childs_shared_subscription_base(
    fake_redis, worker_env, monkeypatch, _no_unmocked_http, ending,  # noqa: F811
):
    from types import SimpleNamespace
    from app.services.llm import local_ai
    from app.services.llm.local_ai_access import permissions
    from tests.support.local_ai_bridge import turn_on
    turn_on(monkeypatch, _no_unmocked_http)
    monkeypatch.setattr('app.services.agent_runner._turn_user', lambda uid: SimpleNamespace(
        agent_preferences={'local_subscriptions': {'codex': True}}))
    started = asyncio.Event()
    async def agent(*args, **kwargs):
        local_ai.rebind({'models': {'slug': 'codex-subscription'}})
        started.set()
        if ending == 'error':
            raise RuntimeError('failed')
        await asyncio.sleep(30)
    _agent(monkeypatch, agent)
    seen = []
    async def rescue(*args, **kwargs):
        seen.append(await local_ai.engine_for_call())
        return {}
    monkeypatch.setattr(turn, '_rescue', rescue)
    payload, raw = _claimed(fake_redis)
    with permissions({}):
        task = asyncio.create_task(turn.run_turn(payload, raw, 'w1'))
        await started.wait()
        if ending == 'cancelled':
            set_task_cancelled('t1')
        await asyncio.wait_for(task, 3)
    assert seen == ['codex']


async def test_provider_disabled_after_queue_retains_settings_refusal_and_no_model_call(
    fake_redis, worker_env, monkeypatch, _no_unmocked_http,  # noqa: F811
):
    from types import SimpleNamespace
    from app.services.llm import local_ai
    from app.services.llm.local_ai_access import permissions
    from tests.support.local_ai_bridge import turn_on
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    monkeypatch.setattr('app.services.agent_runner._turn_user', lambda uid: SimpleNamespace(agent_preferences={}))
    async def agent(*args, **kwargs):
        local_ai.rebind({'models': {'slug': 'codex-subscription'}})
        pytest.fail('Disabled queued source must fail before model execution')
    _agent(monkeypatch, agent)
    seen = []
    async def rescue(*args, **kwargs):
        seen.append(kwargs)
        return {}
    monkeypatch.setattr(turn, '_rescue', rescue)
    payload, raw = _claimed(fake_redis)
    with permissions({}):
        assert await turn.run_turn(payload, raw, 'w1') == q.FAILED
    assert seen[0]['failure'] == 'local_subscription_disabled'
    assert 'Settings > General' in seen[0]['failure_line']
    assert q.status('t1').error == seen[0]['failure_line']
    assert worker_env['rows'][0]['status'] == 'failed' and bridge.requests == []


@pytest.mark.parametrize("ending", ["timeout", "stop", "error"])
async def test_user_snapshot_is_protected_by_stop_deadline_and_cleanup(
    fake_redis, worker_env, monkeypatch, ending,
):
    from types import SimpleNamespace
    from app.services.llm import local_ai
    from app.services.llm.local_ai_access import allowed_providers

    user_read_started, user_read_done = threading.Event(), threading.Event()
    def user_snapshot(uid):
        user_read_started.set()
        time.sleep(1.0 if ending == "timeout" else 0.10)
        user_read_done.set()
        if ending == "error":
            raise RuntimeError("user snapshot unavailable")
        return SimpleNamespace(agent_preferences={})
    monkeypatch.setattr("app.services.agent_runner._turn_user", user_snapshot)
    # The deadline and the Stop land while the read runs: a read no thread has taken yet never runs at all.
    monkeypatch.setattr(turn, "TURN_TIMEOUT_S", 0.5 if ending == "timeout" else 30)
    monkeypatch.setattr(turn, "CANCEL_POLL_S", 0.005)
    async def forbidden_agent(*args, **kwargs):
        pytest.fail("A stopped, timed-out or failed user read must never start its agent")
    _agent(monkeypatch, forbidden_agent)
    payload, raw = _claimed(fake_redis)
    async def stop():
        async with asyncio.timeout(10):
            while not user_read_started.is_set():
                await asyncio.sleep(0.005)
        set_task_cancelled("t1")
    if ending == "stop":
        await asyncio.gather(stop(), turn.run_turn(payload, raw, "w1"))
    else:
        assert await turn.run_turn(payload, raw, "w1") == q.FAILED
    assert worker_env["rescues"] == [{"timeout": "timeout", "stop": "cancelled", "error": "failed"}[ending]]
    assert user_read_done.is_set(), "The user-read thread must finish before the rescue"
    assert turn_threads.current() is None and allowed_providers() == ()
    assert local_ai.turn_usage() == {}
    assert len(worker_env["rows"]) == 1


async def test_user_snapshot_consumes_the_same_whole_turn_deadline(fake_redis, worker_env, monkeypatch):
    def user_snapshot(uid):
        time.sleep(0.06)
        return None
    monkeypatch.setattr("app.services.agent_runner._turn_user", user_snapshot)
    monkeypatch.setattr(turn, "TURN_TIMEOUT_S", 0.10)
    monkeypatch.setattr(turn, "CANCEL_POLL_S", 0.005)
    async def agent(*args, **kwargs):
        await asyncio.sleep(0.06)
        return {"billable": True}
    _agent(monkeypatch, agent)
    payload, raw = _claimed(fake_redis)
    assert await turn.run_turn(payload, raw, "w1") == q.FAILED
    assert worker_env["rescues"] == ["timeout"]
