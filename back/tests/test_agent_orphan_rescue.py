"""A queued orphan rescue must honor task ownership before touching ADK state."""

import pytest

from app.services import agent_orphan_rescue, agent_queued_deltas
from app.services.adk_session import _busy_key, mark_session_busy, peek_pending_deltas, queue_state_delta
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def rows(monkeypatch):
    """The rescue's request row, keyed by task (no DB here); no photo was read."""
    written: dict = {}

    def bill(task_id, user_id, session_id, **kw):
        written.setdefault(task_id, kw)
        return True

    monkeypatch.setattr("app.services.turn_finish.bill_turn", bill)
    monkeypatch.setattr("app.services.turn_recovery.read_state_value", lambda u, s, key: None)
    return written


@pytest.fixture(autouse=True)
def run_not_ended(monkeypatch):
    """Celery has recorded no end for the run unless a test says so (no result backend here)."""
    ended = {"value": False}
    monkeypatch.setattr(agent_orphan_rescue, "_run_ended", lambda _task_id: ended["value"])
    return ended


def test_orphan_queued_deltas_are_flushed_before_partial_rescue(fake_redis, monkeypatch):
    from app.services.task_redis import claim_orphan_rescue

    fake_redis.set("task:session:s", "old", ex=600)
    assert claim_orphan_rescue("s", "old", 120, 300)
    mark_session_busy("s", "old")
    queue_state_delta("s", {"selected_post_id": "p1"})
    order = []

    async def update(user_id, session_id, delta, **kwargs):
        order.append(("delta", session_id, delta, kwargs))

    async def close():
        pass

    monkeypatch.setattr(agent_orphan_rescue, "update_session_state", update)
    monkeypatch.setattr(agent_orphan_rescue, "close_session_service", close)
    monkeypatch.setattr(
        agent_orphan_rescue, "rescue_incomplete_run_sync",
        lambda *args, **_kw: order.append(("rescue", args)) or {"counts": {}},
    )

    agent_orphan_rescue.rescue_orphaned_run("s", "00000000-0000-0000-0000-000000000001", "old")

    assert order[0][0:3] == ("delta", "s", {"selected_post_id": "p1"})
    assert order[0][3] == {"with_events": False, "bypass_busy_queue": True}
    assert order[1][0] == "rescue"
    assert fake_redis.get(_busy_key("s")) is None
    assert fake_redis.get("task:rescue:s") is None
    assert fake_redis.llen("adk:session:deltas:s") == 0


@pytest.mark.parametrize("already_rescued", [False, True])
def test_orphan_failure_flushes_and_releases_but_never_duplicates_worker_message(
    fake_redis, monkeypatch, already_rescued,
):
    from app.services.task_redis import claim_orphan_rescue

    fake_redis.set("task:session:s", "old", ex=600)
    assert claim_orphan_rescue("s", "old", 120, 300)
    mark_session_busy("s", "old")
    queue_state_delta("s", {"selected_post_id": "p1"})
    if already_rescued:
        fake_redis.set("task:rescued:old", "1", ex=600)
    flushed, messages = [], []

    async def update(_user_id, _session_id, delta, **_kwargs):
        flushed.append(delta)

    async def close():
        pass

    monkeypatch.setattr(agent_orphan_rescue, "update_session_state", update)
    monkeypatch.setattr(agent_orphan_rescue, "close_session_service", close)
    monkeypatch.setattr(agent_orphan_rescue, "rescue_incomplete_run_sync",
                        lambda *_args, **_kw: messages.append("failed") or {"counts": {}})

    agent_orphan_rescue.rescue_orphaned_run(
        "s", "00000000-0000-0000-0000-000000000001", "old",
    )
    assert flushed == [{"selected_post_id": "p1"}]
    assert messages == ([] if already_rescued else ["failed"])
    assert fake_redis.get(_busy_key("s")) is None
    assert fake_redis.get("task:rescue:s") is None


def test_expired_hold_aborts_without_reading_or_clearing_replacement(fake_redis, monkeypatch):
    mark_session_busy("s", "new")
    fake_redis.set("task:session:s", "new", ex=600)
    touched = []
    monkeypatch.setattr(agent_orphan_rescue, "_flush_queued_deltas", lambda *a: touched.append("flush"))
    monkeypatch.setattr(agent_orphan_rescue, "rescue_incomplete_run_sync", lambda *a, **_kw: touched.append("rescue"))

    agent_orphan_rescue.rescue_orphaned_run("s", "u", "old")

    assert touched == []
    assert fake_redis.get(_busy_key("s")) == "new"
    assert fake_redis.get("task:session:s") == "new"


def test_reappearing_live_heartbeat_aborts_orphan_without_clearing_busy(fake_redis, monkeypatch):
    fake_redis.set("task:rescue:s", "old", ex=300)
    fake_redis.set("task:hb:old", "1", ex=60)
    mark_session_busy("s", "old")
    touched = []
    monkeypatch.setattr(agent_orphan_rescue, "_flush_queued_deltas", lambda *a: touched.append("flush"))
    monkeypatch.setattr(agent_orphan_rescue, "rescue_incomplete_run_sync", lambda *a, **_kw: touched.append("message"))
    agent_orphan_rescue.rescue_orphaned_run("s", "u", "old")
    assert touched == []
    assert fake_redis.get(_busy_key("s")) == "old"
    assert fake_redis.get("task:rescue:s") is None


def test_a_killed_worker_is_rescued_now_despite_its_lingering_heartbeat(
    fake_redis, monkeypatch, run_not_ended,
):
    """A SIGKILLed child leaves its beat alive up to 60 s, but Celery has
    recorded FAILURE (WorkerLostError): the turn closes now, marked rescued, and
    the session is freed."""
    fake_redis.set("task:rescue:s", "old", ex=300)
    fake_redis.set("task:hb:old", "1", ex=60)
    mark_session_busy("s", "old")
    run_not_ended["value"] = True
    written = []
    monkeypatch.setattr(agent_orphan_rescue, "_flush_queued_deltas", lambda *a: None)
    monkeypatch.setattr(agent_orphan_rescue, "rescue_incomplete_run_sync",
                        lambda *a, **_kw: written.append(a[2]) or {"counts": {}})

    agent_orphan_rescue.rescue_orphaned_run("s", "u", "old")

    assert written == ["failed"]
    assert fake_redis.get("task:rescued:old") == "1"
    assert fake_redis.get(_busy_key("s")) is None
    assert fake_redis.get("task:rescue:s") is None


def test_rescue_cannot_clear_replacement_busy_token(fake_redis, monkeypatch):
    fake_redis.set("task:rescue:s", "old", ex=300)
    mark_session_busy("s", "new")
    monkeypatch.setattr(agent_orphan_rescue, "_flush_queued_deltas", lambda *a: None)
    monkeypatch.setattr(agent_orphan_rescue, "rescue_incomplete_run_sync", lambda *a, **_kw: {"counts": {}})

    agent_orphan_rescue.rescue_orphaned_run("s", "u", "old")

    assert fake_redis.get(_busy_key("s")) == "new"
    assert fake_redis.get("task:rescue:s") is None


def test_orphan_flush_failure_preserves_queue_and_hold_for_retry(fake_redis, monkeypatch):
    fake_redis.set("task:rescue:s", "old", ex=300)
    mark_session_busy("s", "old")
    queue_state_delta("s", {"posts": [{"id": "manual"}]})
    rescued = []

    async def failed_write(*_args, **_kwargs):
        raise RuntimeError("db unavailable")

    async def close():
        pass

    monkeypatch.setattr(agent_orphan_rescue, "update_session_state", failed_write)
    monkeypatch.setattr(agent_orphan_rescue, "close_session_service", close)
    monkeypatch.setattr(agent_orphan_rescue, "rescue_incomplete_run_sync", lambda *a, **_kw: rescued.append(a) or {"counts": {}})

    with pytest.raises(agent_orphan_rescue.QueuedDeltaFlushFailure):
        agent_orphan_rescue.rescue_orphaned_run("s", "00000000-0000-0000-0000-000000000001", "old")

    assert peek_pending_deltas("s") == [{"posts": [{"id": "manual"}]}]
    assert fake_redis.get(_busy_key("s")) == "old"
    assert fake_redis.get("task:rescue:s") == "old"
    assert rescued == []

    async def good_write(_uid, _sid, delta, **_kwargs):
        assert delta == {"posts": [{"id": "manual"}]}

    monkeypatch.setattr(agent_orphan_rescue, "update_session_state", good_write)
    agent_orphan_rescue.rescue_orphaned_run("s", "00000000-0000-0000-0000-000000000001", "old")

    assert peek_pending_deltas("s") == []
    assert len(rescued) == 1
    assert fake_redis.get(_busy_key("s")) is None
    assert fake_redis.get("task:rescue:s") is None


def test_final_orphan_failure_discards_stale_queue_then_rescues(fake_redis, monkeypatch):
    fake_redis.set("task:rescue:s", "old", ex=300)
    mark_session_busy("s", "old")
    queue_state_delta("s", {"posts": [{"id": "manual"}]})
    rescued = []

    async def failed_write(*_args, **_kwargs):
        raise RuntimeError("db unavailable")

    async def close():
        pass

    monkeypatch.setattr(agent_orphan_rescue, "update_session_state", failed_write)
    monkeypatch.setattr(agent_orphan_rescue, "close_session_service", close)
    monkeypatch.setattr(agent_orphan_rescue, "rescue_incomplete_run_sync", lambda *a, **_kw: rescued.append(a) or {"counts": {}})

    agent_orphan_rescue.rescue_orphaned_run(
        "s", "00000000-0000-0000-0000-000000000001", "old", final_attempt=True,
    )

    assert peek_pending_deltas("s") == []
    assert len(rescued) == 1
    assert fake_redis.get(_busy_key("s")) is None
    assert fake_redis.get("task:rescue:s") is None


def test_orphan_retry_after_ack_failure_applies_newer_edit_last(fake_redis, monkeypatch):
    fake_redis.set("task:rescue:s", "old", ex=300)
    mark_session_busy("s", "old")
    queue_state_delta("s", {"selected_post_id": "old-edit"})
    writes = []

    async def write(_uid, _sid, delta, **_kwargs):
        writes.append(delta)
        if len(writes) == 1:
            queue_state_delta("s", {"selected_post_id": "new-edit"})

    async def close():
        pass

    real_ack = agent_queued_deltas.ack_pending_deltas
    ack_calls = 0

    def flaky_ack(sid, count):
        nonlocal ack_calls
        ack_calls += 1
        if ack_calls == 1:
            raise RuntimeError("redis ack unavailable")
        real_ack(sid, count)

    monkeypatch.setattr(agent_queued_deltas, "ack_pending_deltas", flaky_ack)
    monkeypatch.setattr(agent_orphan_rescue, "update_session_state", write)
    monkeypatch.setattr(agent_orphan_rescue, "close_session_service", close)
    monkeypatch.setattr(agent_orphan_rescue, "rescue_incomplete_run_sync", lambda *a, **_kw: {"counts": {}})

    with pytest.raises(agent_orphan_rescue.QueuedDeltaFlushFailure):
        agent_orphan_rescue.rescue_orphaned_run("s", "00000000-0000-0000-0000-000000000001", "old")
    assert peek_pending_deltas("s") == [
        {"selected_post_id": "old-edit"}, {"selected_post_id": "new-edit"},
    ]
    assert fake_redis.get("task:rescue:s") == "old"

    agent_orphan_rescue.rescue_orphaned_run("s", "00000000-0000-0000-0000-000000000001", "old")

    assert writes == [
        {"selected_post_id": "old-edit"}, {"selected_post_id": "new-edit"},
    ]
    assert peek_pending_deltas("s") == []
