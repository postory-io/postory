"""`/{id}/task`, `/{id}/task/cancel`, `/sessions/active-task`, `/{id}/select-post`
— plus the enumerative auth sweep over the whole router.

Split out of ``test_sessions_routes.py`` at
the 500-line ceiling; the session CRUD half lives there, the messaging half in
``test_sessions_routes_messaging.py``.

Every route here that takes a session id checks who owns it; the `I73` sweep at
the bottom holds that for each session-scoped route.
"""

from __future__ import annotations

import uuid

import pytest

from app.services.task_redis import CHAT_MAX_CONCURRENT
from tests.factories import auth_headers
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    adk_text_event,
    fake_adk,
    make_session_post,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


_STATES = {"STARTED": "running", "SUCCESS": "done", "FAILURE": "failed", "REVOKED": "cancelled"}


class _TurnRecords(dict):
    """``records[task_id] = (status, error)`` writes the turn's ``turn_queue`` record; a
    ``PENDING`` one stays unrecorded (the send has not enqueued it yet)."""

    def __init__(self, r):
        super().__init__()
        self.r = r

    def __setitem__(self, task_id, value):
        from tests.support.turns import set_turn_state

        status, error = value
        super().__setitem__(task_id, value)
        if status in _STATES:
            set_turn_state(self.r, task_id, _STATES[status], str(error) if error else None)


@pytest.fixture()
def celery_result(fake_redis):
    """The turn records the routes read (``turn_queue.status``), Celery-shaped for brevity."""
    return _TurnRecords(fake_redis)


# --------------------------------------------------------------------------- #
# GET /{id}/task, POST /{id}/task/cancel, GET /sessions/active-task
# --------------------------------------------------------------------------- #
def test_task_status_reports_none_without_a_key(client, fake_adk, user, as_user, fake_redis):
    """No Redis key means no run; the FE stops polling on this."""
    sid = fake_adk.seed(user.id, state={})
    body = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert body == {"status": "none", "task_id": None, "error": None, "rescue_pending": False, "rescued": False, "queued": False}


def test_task_status_never_rescues_a_running_turn_from_the_poll(
    client, fake_adk, user, as_user, fake_redis, celery_result, monkeypatch
):
    """A turn a turn worker runs is closed only by its worker or the recovery of a
    dead worker's list (``turn_recovery``), which reads whether it already merged: a
    rescue from the poll, its beat gone quiet, would close a finished turn as failed."""
    sid = fake_adk.seed(user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-1", ex=30)  # TTL implies elapsed 570s
    fake_redis.set("task:hbseen:task-1", "1", ex=1200)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    celery_result["task-1"] = ("STARTED", None)
    rescued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: rescued.append(kw))

    body = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert body["status"] == "processing"
    assert fake_redis.get(f"task:session:{sid}") == "task-1"
    assert rescued == []


def test_task_status_settles_a_slot_whose_turn_was_never_recorded(
    client, fake_adk, user, as_user, fake_redis, monkeypatch
):
    """A slot naming a turn with no record (the send died between taking the slot and
    the enqueue, or the record is lost) is freed once it is past the 540 s bound."""
    sid = fake_adk.seed(user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-1", ex=30)  # TTL implies elapsed 570s
    fake_redis.sadd(f"task:user:{user.id}", sid)
    rescued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: rescued.append(kw))

    body = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert body["status"] == "failed"
    assert "timed out" in body["error"]
    assert fake_redis.get(f"task:session:{sid}") is None
    assert fake_redis.smembers(f"task:user:{user.id}") == set()
    assert rescued == []


@pytest.mark.parametrize(
    ("status", "elapsed", "heartbeat", "expected"),
    [
        ("STARTED", 400, True, "processing"),
        ("STARTED", 30, False, "processing"),
        ("PENDING", 300, False, "processing"),
    ],
)
def test_task_status_distinguishes_live_slow_and_orphaned_runs(
    client, fake_adk, user, as_user, fake_redis, celery_result, monkeypatch,
    status, elapsed, heartbeat, expected,
):
    sid = fake_adk.seed(user.id, state={})
    task_id = f"test-{uuid.uuid4().hex}"
    fake_redis.set(f"task:session:{sid}", task_id, ex=600 - elapsed)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    if heartbeat:
        fake_redis.set(f"task:hb:{task_id}", "1", ex=60)
    if heartbeat or expected == "failed":
        fake_redis.set(f"task:hbseen:{task_id}", "1", ex=1200)
    celery_result[task_id] = (status, None)
    rescued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: rescued.append(kw))

    body = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()

    assert body["status"] == expected
    # Not started yet: it waits in the queue, and says so.
    assert body["queued"] is (status == "PENDING")
    assert len(rescued) == (1 if expected == "failed" else 0)
    assert fake_redis.get(f"task:session:{sid}") == (None if expected == "failed" else task_id)


def test_task_status_surfaces_the_failure_and_frees_the_slot(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    """The task deliberately does NOT clear its keys on failure — this poll is
    the only thing that does, so a user who never polls stays blocked."""
    sid = fake_adk.seed(user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-1", ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    celery_result["task-1"] = ("FAILURE", RuntimeError("model exploded"))

    body = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert body["status"] == "failed"
    assert body["error"] == "model exploded"
    assert fake_redis.get(f"task:session:{sid}") is None


def test_a_failure_with_no_exception_gets_the_generic_line(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    """A failed turn with no exception reads the posts surface's generic line (the
    Account Assistant surface went with the split)."""
    expected = "Something went wrong while generating your post. Please try again."
    sid = fake_adk.seed(user.id, state={"surface": "posts"})
    fake_redis.set(f"task:session:{sid}", "task-1", ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    celery_result["task-1"] = ("FAILURE", None)

    body = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert body["status"] == "failed"
    assert body["error"] == expected


def test_task_status_404s_for_another_users_session(
    client, fake_adk, user, as_user, second_user, fake_redis, celery_result
):
    """`get_session_task(session_id)` is called before any ownership lookup, so
    A can poll B's chat: it returns B's raw error string and then calls
    `clear_task_keys(A, B_session)`, dropping B's task key mid-run."""
    sid = fake_adk.seed(second_user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-b", ex=600)
    fake_redis.sadd(f"task:user:{second_user.id}", sid)
    celery_result["task-b"] = ("FAILURE", RuntimeError("victim internal detail"))

    resp = client.get(f"/api/sessions/{sid}/task", headers=as_user)
    assert resp.status_code == 404
    assert fake_redis.get(f"task:session:{sid}") == "task-b"


# ---: the status read waits for the turn's end -------------------------
def _running(fake_redis, celery_result, user, sid: str, task_id: str = "task-w") -> None:
    fake_redis.set(f"task:session:{sid}", task_id, ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    celery_result[task_id] = ("STARTED", None)


def test_a_wait_returns_at_once_when_no_turn_runs(client, fake_adk, user, as_user, fake_redis):
    import time

    sid = fake_adk.seed(user.id, state={})
    started = time.monotonic()
    body = client.get(f"/api/sessions/{sid}/task?wait_ms=2000", headers=as_user).json()
    assert body["status"] == "none"
    assert time.monotonic() - started < 0.5


def test_a_wait_answers_as_soon_as_the_turn_ends(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    import threading
    import time

    sid = fake_adk.seed(user.id, state={})
    _running(fake_redis, celery_result, user, sid)
    # The worker finishes 0.4 s into the wait: success clears the task keys.
    threading.Timer(0.4, lambda: fake_redis.delete(f"task:session:{sid}")).start()
    started = time.monotonic()
    body = client.get(f"/api/sessions/{sid}/task?wait_ms=2000", headers=as_user).json()
    elapsed = time.monotonic() - started
    assert body["status"] == "none"
    assert 0.35 < elapsed < 0.9


def test_a_wait_is_capped(client, fake_adk, user, as_user, fake_redis, celery_result, monkeypatch):
    import time

    from app.services.sessions import tasks as tasks_service

    monkeypatch.setattr(tasks_service, "TASK_STATUS_MAX_WAIT_MS", 300)
    sid = fake_adk.seed(user.id, state={})
    _running(fake_redis, celery_result, user, sid)
    started = time.monotonic()
    body = client.get(f"/api/sessions/{sid}/task?wait_ms=60000", headers=as_user).json()
    elapsed = time.monotonic() - started
    assert body["status"] == "processing"
    assert 0.25 < elapsed < 0.8


# ---: the wait holds through a stopped run's rescue ---------------------
def _stopped(fake_redis, sid: str, task_id: str = "task-w") -> None:
    """The cancel route's end state: slot cleared, the rescue hold set."""
    fake_redis.set(f"task:rescue:{sid}", task_id, ex=60)


def _rescue_done(fake_redis, sid: str, task_id: str = "task-w", wrote: bool = True):
    """The worker's order: the line written (mark_task_rescued), then the hold released."""
    def done():
        if wrote:
            fake_redis.set(f"task:rescued:{task_id}", "1", ex=600)
        fake_redis.delete(f"task:rescue:{sid}")
    return done


def test_a_wait_answers_when_the_rescue_releases_its_hold(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    import threading
    import time

    sid = fake_adk.seed(user.id, state={})
    _stopped(fake_redis, sid)
    # The worker writes "Run cancelled." 0.4 s into the wait, then releases the hold.
    threading.Timer(0.4, _rescue_done(fake_redis, sid)).start()
    started = time.monotonic()
    body = client.get(f"/api/sessions/{sid}/task?wait_ms=2000", headers=as_user).json()
    elapsed = time.monotonic() - started
    assert body["status"] == "none"
    assert body["rescue_pending"] is False
    assert body["rescued"] is True
    assert 0.35 < elapsed < 0.9


def test_a_hold_released_without_a_written_line_is_not_rescued(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    """Only mark_task_rescued says the line exists: a bare release (the rescue wrote
    nothing) is a plain end, so the page still shows the failure's error line."""
    import threading

    sid = fake_adk.seed(user.id, state={})
    _running(fake_redis, celery_result, user, sid)
    celery_result["task-w"] = ("REVOKED", None)
    _stopped(fake_redis, sid)
    threading.Timer(0.3, _rescue_done(fake_redis, sid, wrote=False)).start()
    body = client.get(f"/api/sessions/{sid}/task?wait_ms=2000", headers=as_user).json()
    assert (body["status"], body["rescue_pending"], body["rescued"]) == ("failed", False, False)
    assert body["error"]


def test_a_wait_holds_from_the_stop_through_the_rescue(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    """Stop lands mid-wait: the run's slot clears, then its rescue ends 0.3 s later."""
    import threading
    import time

    sid = fake_adk.seed(user.id, state={})
    _running(fake_redis, celery_result, user, sid)

    def stop():
        _stopped(fake_redis, sid)
        fake_redis.delete(f"task:session:{sid}")

    threading.Timer(0.3, stop).start()
    threading.Timer(0.6, _rescue_done(fake_redis, sid)).start()
    started = time.monotonic()
    body = client.get(f"/api/sessions/{sid}/task?wait_ms=2000", headers=as_user).json()
    elapsed = time.monotonic() - started
    assert (body["status"], body["rescue_pending"], body["rescued"]) == ("none", False, True)
    assert 0.55 < elapsed < 1.1


def test_a_wait_on_a_rescue_is_capped(
    client, fake_adk, user, as_user, fake_redis, celery_result, monkeypatch
):
    import time

    from app.services.sessions import tasks as tasks_service

    monkeypatch.setattr(tasks_service, "TASK_STATUS_MAX_WAIT_MS", 300)
    sid = fake_adk.seed(user.id, state={})
    _stopped(fake_redis, sid)
    started = time.monotonic()
    body = client.get(f"/api/sessions/{sid}/task?wait_ms=60000", headers=as_user).json()
    elapsed = time.monotonic() - started
    assert (body["status"], body["rescue_pending"], body["rescued"]) == ("none", True, False)
    assert 0.25 < elapsed < 0.8


def test_a_read_without_wait_reports_the_rescue_at_once(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    """The plain-interval chats (no wait_ms) keep polling on rescue_pending."""
    import time

    sid = fake_adk.seed(user.id, state={})
    _stopped(fake_redis, sid)
    started = time.monotonic()
    body = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert (body["status"], body["rescue_pending"]) == ("none", True)
    assert time.monotonic() - started < 0.5


def test_a_failed_read_is_not_repeated_while_its_rescue_runs(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    """REVOKED clears the slot on its read: the wait re-reads the hold only, so the
    answer stays the failure, closed by its rescue."""
    import threading

    sid = fake_adk.seed(user.id, state={})
    _running(fake_redis, celery_result, user, sid)
    celery_result["task-w"] = ("REVOKED", None)
    _stopped(fake_redis, sid)
    threading.Timer(0.3, _rescue_done(fake_redis, sid)).start()
    body = client.get(f"/api/sessions/{sid}/task?wait_ms=2000", headers=as_user).json()
    assert (body["status"], body["task_id"], body["rescued"]) == ("failed", "task-w", True)
    assert fake_redis.get(f"task:session:{sid}") is None


def test_a_wait_still_404s_for_another_users_session(
    client, fake_adk, user, as_user, second_user, fake_redis, celery_result
):
    import time

    sid = fake_adk.seed(second_user.id, state={})
    _running(fake_redis, celery_result, second_user, sid, "task-b")
    started = time.monotonic()
    resp = client.get(f"/api/sessions/{sid}/task?wait_ms=2000", headers=as_user)
    assert resp.status_code == 404
    assert time.monotonic() - started < 0.5
    assert fake_redis.get(f"task:session:{sid}") == "task-b"


def test_task_poll_never_loads_the_conversation(
    client, fake_adk, user, as_user, fake_redis, monkeypatch
):
    """The FE polls this on a timer for the whole length of a run, and the
    ownership check used to call plain `get_session`, which loads the entire event
    history — cost growing with chat length, exactly when polling is busiest, all of
    it thrown away. Pinned on the *read config*, not on the response: the response
    never contained messages, which is precisely why the waste was invisible."""
    sid = fake_adk.seed(
        user.id, state={}, events=[adk_text_event("user", "hi"), adk_text_event("agent", "yo")]
    )
    configs = []
    real_get = fake_adk.get_session

    async def spy(**kwargs):
        configs.append(kwargs.get("config"))
        return await real_get(**kwargs)

    monkeypatch.setattr(fake_adk, "get_session", spy)

    resp = client.get(f"/api/sessions/{sid}/task", headers=as_user)

    assert resp.status_code == 200
    # Production takes an existence-only SELECT 1 (there is no ADK engine behind the
    # fake, so the route lands on the state-only fallback); either way, no events.
    assert configs and all(getattr(c, "num_recent_events", None) == 0 for c in configs)


def test_cancel_task_flags_a_running_turn_and_records_no_row(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch, celery_result
):
    """A stop is the cancel flag the running turn reads, never a SIGTERM: one
    sent in a run's first second was swallowed or hung the worker child.
    The running turn records its own cancelled row when it stops — never billed —
    so the route writes none for it (one row, not two)."""
    from app.celery_app import celery_app
    from app.models.agent_request import AgentRequest
    from app.services.task_redis import is_task_cancelled

    sid = fake_adk.seed(user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-1", ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    celery_result["task-1"] = ("STARTED", None)

    calls = []
    monkeypatch.setattr(
        celery_app.control, "revoke", lambda tid, **kw: calls.append((tid, kw))
    )

    body = client.post(f"/api/sessions/{sid}/task/cancel", headers=as_user).json()
    assert body == {"status": "cancelled"}
    assert calls == []  # the flag is the stop: nothing goes to Celery
    assert is_task_cancelled("task-1")
    assert fake_redis.get(f"task:session:{sid}") is None
    assert fake_redis.smembers(f"task:user:{user.id}") == set()

    assert db.query(AgentRequest).filter(AgentRequest.session_id == sid).all() == []
    # The slot is free, but a STARTED run is still rescuing — the
    # session is held for it (released by the task, bounded by the TTL).
    assert fake_redis.get(f"task:rescue:{sid}") == "task-1"
    assert 0 < fake_redis.ttl(f"task:rescue:{sid}") <= 60


def test_cancelling_a_queued_run_holds_nothing(
    client, fake_adk, user, as_user, fake_redis, monkeypatch, celery_result
):
    """A revoked run that never started never runs its handler, so a hold for it
    would block the user's next turn for the whole TTL."""
    from app.celery_app import celery_app

    sid = fake_adk.seed(user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-q", ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    celery_result["task-q"] = ("PENDING", None)
    monkeypatch.setattr(celery_app.control, "revoke", lambda tid, **kw: None)

    body = client.post(f"/api/sessions/{sid}/task/cancel", headers=as_user).json()
    assert body == {"status": "cancelled"}
    assert fake_redis.get(f"task:rescue:{sid}") is None


def test_cancelling_a_queued_run_closes_its_turn_with_the_users_message(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch
):
    """Stop in a new chat's first second: the turn was still
    queued, so no worker ever wrote the message or a closing line, and the chat
    read "you were out of credits" to a user who had credits. The cancel closes
    that turn itself, before it answers, so the page's next read shows both; the
    turn queue's CAS keeps a worker from ever starting it."""
    import time

    from app.services import turn_queue
    from app.services.task_redis import try_acquire_user_task, was_task_rescued

    sid = fake_adk.seed(user.id, state={
        "last_message": "write three posts about tea",
        "_turn": {"message": "write three posts about tea", "started_at": time.time() - 1},
    })
    assert try_acquire_user_task(str(user.id), sid, "task-q")
    turn_queue.enqueue(turn_queue.make_payload("task-q", sid, str(user.id), "write three posts about tea", None))

    assert client.post(f"/api/sessions/{sid}/task/cancel", headers=as_user).json() == {"status": "cancelled"}

    detail = client.get(f"/api/sessions/{sid}", headers=as_user).json()
    assert [(m["type"], m["content"][:14]) for m in detail["messages"]] == [
        ("user", "write three po"), ("agent", "Stopped. Nothi"),
    ]
    assert detail["unsent_message"] is None and detail["unsent_reason"] is None
    status = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert (status["status"], status["rescue_pending"]) == ("none", False)
    assert was_task_rescued("task-q")
    # It never runs, so its one cancelled row is the route's.
    from app.models.agent_request import AgentRequest

    rows = db.query(AgentRequest).filter(AgentRequest.session_id == sid).all()
    assert [r.status for r in rows] == ["cancelled"]
    assert turn_queue.status("task-q").state == turn_queue.CANCELLED
    assert turn_queue.claim_start("task-q", sid, "w1") != "claimed"


def test_cancelling_a_started_run_leaves_its_closing_to_the_run(
    client, fake_adk, user, as_user, fake_redis, monkeypatch, celery_result
):
    """A STARTED run closes its own turn from its SIGTERM handler; the route
    writing one too would show the closing line twice. Until it has, the task
    status says the turn is still closing, so the page keeps polling."""
    import time

    from app.celery_app import celery_app

    sid = fake_adk.seed(user.id, state={"_turn": {"message": "hi", "started_at": time.time() - 1}})
    fake_redis.set(f"task:session:{sid}", "task-s", ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    celery_result["task-s"] = ("STARTED", None)
    monkeypatch.setattr(celery_app.control, "revoke", lambda tid, **kw: None)

    client.post(f"/api/sessions/{sid}/task/cancel", headers=as_user)

    assert client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"] == []
    status = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert (status["status"], status["rescue_pending"]) == ("none", True)


def test_a_failed_run_whose_rescue_closed_the_turn_reports_rescued(
    client, fake_adk, user, as_user, fake_redis, celery_result
):
    """One message for a failure: the rescue's line is in the transcript, so the
    page must not add the task's error beside it."""
    from app.services.task_redis import mark_task_rescued

    sid = fake_adk.seed(user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-x", ex=600)
    celery_result["task-x"] = ("FAILURE", RuntimeError("The AI service is not available right now."))
    mark_task_rescued("task-x")

    body = client.get(f"/api/sessions/{sid}/task", headers=as_user).json()
    assert (body["status"], body["rescued"]) == ("failed", True)


@pytest.mark.parametrize(
    ("state", "reason"),
    [({"_unsent_reason": "plan_limit"}, "plan_limit"), ({}, None)],
)
def test_an_unsent_first_message_names_credits_only_when_the_gate_refused_it(
    client, fake_adk, user, as_user, state, reason
):
    """The page said "you were out of credits" for any first message that never
    ran; only a refusal recorded by the gate may say so."""
    sid = fake_adk.seed(user.id, state={"last_message": "tea posts", **state})
    body = client.get(f"/api/sessions/{sid}", headers=as_user).json()
    assert (body["unsent_message"], body["unsent_reason"]) == ("tea posts", reason)


def test_a_first_message_that_never_ran_comes_back_as_typed(client, fake_adk, user, as_user):
    """`last_message` has the slug cut and 160 characters; the kept text is whole."""
    typed = "/hook-first " + "rainy days, " * 20
    sid = fake_adk.seed(user.id, state={"last_message": typed[12:172], "_unsent_message": typed})
    body = client.get(f"/api/sessions/{sid}", headers=as_user).json()
    assert (body["unsent_message"], body["unsent_reason"]) == (typed, None)


def test_a_refused_first_message_comes_back_whole_with_its_shared_source(client, fake_adk, user, as_user):
    """QA: a refused first message came back cut to 160 characters
    (`last_message`), and a page or selection shared with it was nowhere on the page."""
    from app.agents.shared.browser_capture import capture_state

    words = "Write a post based on this quote. " * 9
    capture = capture_state("selection", "https://en.wikipedia.org/wiki/Tea", "Tea", "Tea is a drink.", words)
    sid = fake_adk.seed(user.id, state={
        "last_message": words[:160], "_unsent_reason": "plan_limit", "_unsent_message": words, **capture,
    })
    body = client.get(f"/api/sessions/{sid}", headers=as_user).json()
    assert (body["unsent_message"], body["unsent_reason"]) == (words, "plan_limit")
    assert body["unsent_capture"] == {
        "kind": "selection", "url": "https://en.wikipedia.org/wiki/Tea", "title": "Tea", "text": "Tea is a drink.",
    }

    # Once a turn has read it, the source is the message's, never the unsent note's.
    read = {**capture["_browser_capture"], "read_sha": "x"}
    sid = fake_adk.seed(user.id, state={"last_message": "tea", "_browser_capture": read})
    assert client.get(f"/api/sessions/{sid}", headers=as_user).json()["unsent_capture"] is None


def test_a_later_message_the_credit_gate_refused_keeps_its_text(client, fake_adk, user, as_user):
    """A message refused for credits in a chat with turns was gone after a reload."""
    events = [adk_text_event("user", "hi"), adk_text_event("agent", "yo")]
    sid = fake_adk.seed(user.id, state={"_unsent_reason": "plan_limit", "_unsent_message": "pricing post"},
                        events=events)
    body = client.get(f"/api/sessions/{sid}", headers=as_user).json()
    assert (body["unsent_message"], body["unsent_reason"]) == ("pricing post", "plan_limit")

    # Cleared (a turn that passed): the transcript stands alone.
    sid = fake_adk.seed(user.id, state={"_unsent_reason": None, "_unsent_message": None}, events=events)
    body = client.get(f"/api/sessions/{sid}", headers=as_user).json()
    assert (body["unsent_message"], body["unsent_reason"]) == (None, None)


@pytest.mark.parametrize("finished", ["SUCCESS", "FAILURE", "REVOKED"])
def test_cancelling_a_finished_run_holds_nothing(
    finished, client, fake_adk, user, as_user, fake_redis, monkeypatch, celery_result
):
    """A failed run keeps its keys until the next poll; a Stop pressed in that gap
    must not set a hold no running task will ever release."""
    from app.celery_app import celery_app

    sid = fake_adk.seed(user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-f", ex=600)
    fake_redis.sadd(f"task:user:{user.id}", sid)
    celery_result["task-f"] = (finished, None)
    monkeypatch.setattr(celery_app.control, "revoke", lambda tid, **kw: None)

    body = client.post(f"/api/sessions/{sid}/task/cancel", headers=as_user).json()
    assert body == {"status": "cancelled"}
    assert fake_redis.get(f"task:rescue:{sid}") is None


def test_cancel_task_is_a_noop_without_a_running_task(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch
):
    """Cancelling twice is normal FE behaviour; the second call must not revoke
    an unrelated task id nor record a phantom billing row."""
    from app.celery_app import celery_app
    from app.models.agent_request import AgentRequest

    sid = fake_adk.seed(user.id, state={})
    calls = []
    monkeypatch.setattr(celery_app.control, "revoke", lambda tid, **kw: calls.append(tid))

    body = client.post(f"/api/sessions/{sid}/task/cancel", headers=as_user).json()
    assert body == {"status": "no_task"}
    assert calls == []
    assert db.query(AgentRequest).filter(AgentRequest.session_id == sid).count() == 0


def test_cancel_task_404s_for_another_users_session(
    client, db, fake_adk, user, as_user, second_user, fake_redis, monkeypatch
):
    """The route reads the task id straight from Redis by session id, so A can
    SIGTERM B's run, clear B's keys and write an `agent_requests` row against A."""
    from app.celery_app import celery_app
    from app.models.agent_request import AgentRequest

    sid = fake_adk.seed(second_user.id, state={})
    fake_redis.set(f"task:session:{sid}", "task-b", ex=600)

    calls = []
    monkeypatch.setattr(celery_app.control, "revoke", lambda tid, **kw: calls.append(tid))

    resp = client.post(f"/api/sessions/{sid}/task/cancel", headers=as_user)
    assert resp.status_code == 404
    assert calls == []
    assert db.query(AgentRequest).filter(AgentRequest.session_id == sid).count() == 0


def test_active_task_returns_only_the_callers_running_chats(
    client, fake_adk, user, as_user, second_user, fake_redis
):
    """The FE uses this to decide whether to offer "send"; counting another
    user's runs would either block or over-allow this one."""
    mine = [fake_adk.seed(user.id, state={}) for _ in range(2)]
    theirs = fake_adk.seed(second_user.id, state={})
    for i, sid in enumerate(mine):
        fake_redis.sadd(f"task:user:{user.id}", sid)
        fake_redis.set(f"task:session:{sid}", f"task-{i}", ex=600)
    fake_redis.sadd(f"task:user:{second_user.id}", theirs)
    fake_redis.set(f"task:session:{theirs}", "task-theirs", ex=600)

    body = client.get("/api/sessions/active-task", headers=as_user).json()
    assert sorted(item["session_id"] for item in body["sessions"]) == sorted(mine)
    assert body["limit"] == CHAT_MAX_CONCURRENT


# --------------------------------------------------------------------------- #
# POST /{id}/select-post
# --------------------------------------------------------------------------- #
def test_select_post_persists_the_selection(client, fake_adk, user, as_user, fake_redis):
    """The agent edits whatever `selected_post_id` names, so a lost selection
    means the next turn rewrites the wrong post."""
    post = make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [post], "selected_post_id": None})

    body = client.post(
        f"/api/sessions/{sid}/select-post", json={"post_id": post["id"]}, headers=as_user
    ).json()
    assert body["selected_post_id"] == post["id"]
    assert fake_adk.raw_state(user.id, sid)["selected_post_id"] == post["id"]


@pytest.mark.parametrize("target", ["archived", "unknown"])
def test_select_post_refuses_a_post_off_the_board(client, fake_adk, user, as_user, fake_redis, target):
    """A selection the board cannot show rendered the chip as "Post 0" for
    good; the refusal is coded and writes nothing."""
    live, archived = make_session_post(), make_session_post()
    sid = fake_adk.seed(
        user.id,
        state={"posts": [live], "archived_posts": [archived], "selected_post_id": live["id"]},
    )
    post_id = archived["id"] if target == "archived" else str(uuid.uuid4())
    before = len(fake_adk.append_calls)

    response = client.post(
        f"/api/sessions/{sid}/select-post", json={"post_id": post_id}, headers=as_user
    )

    assert response.status_code == 409
    assert response.json()["code"] == "post_not_selectable"
    assert len(fake_adk.append_calls) == before
    assert fake_adk.raw_state(user.id, sid)["selected_post_id"] == live["id"]


def test_select_post_takes_several_posts_in_board_order(client, fake_adk, user, as_user, fake_redis):
    """Two or more ticked are the list with no single post (never "the first of two"); one is the
    single key again; [] clears both."""
    a, b, c = make_session_post(), make_session_post(), make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [a, b, c], "selected_post_id": a["id"]})

    body = client.post(
        f"/api/sessions/{sid}/select-post", json={"post_ids": [c["id"], a["id"]]}, headers=as_user
    ).json()
    assert body["selected_post_ids"] == [a["id"], c["id"]] and body["selected_post_id"] is None
    state = fake_adk.raw_state(user.id, sid)
    assert state["selected_post_id"] is None and state["selected_post_ids"] == [c["id"], a["id"]]

    body = client.post(f"/api/sessions/{sid}/select-post", json={"post_ids": [b["id"]]}, headers=as_user).json()
    assert body["selected_post_ids"] == [b["id"]] and body["selected_post_id"] == b["id"]
    assert fake_adk.raw_state(user.id, sid)["selected_post_ids"] == []

    # A tab opened before it sends post_id: that post alone, the list cleared.
    client.post(f"/api/sessions/{sid}/select-post", json={"post_ids": [a["id"], b["id"]]}, headers=as_user)
    body = client.post(f"/api/sessions/{sid}/select-post", json={"post_id": c["id"]}, headers=as_user).json()
    assert body["selected_post_ids"] == [c["id"]]
    assert fake_adk.raw_state(user.id, sid)["selected_post_ids"] == []

    body = client.post(f"/api/sessions/{sid}/select-post", json={"post_ids": []}, headers=as_user).json()
    assert body["selected_post_ids"] == [] and body["selected_post_id"] is None


def test_select_post_refuses_several_when_one_is_off_the_board(client, fake_adk, user, as_user, fake_redis):
    """One id off the board refuses the whole selection; nothing is written."""
    a, b = make_session_post(), make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [a, b], "selected_post_id": a["id"]})
    before = len(fake_adk.append_calls)

    response = client.post(
        f"/api/sessions/{sid}/select-post", json={"post_ids": [a["id"], str(uuid.uuid4())]}, headers=as_user
    )

    assert response.status_code == 409 and response.json()["code"] == "post_not_selectable"
    assert len(fake_adk.append_calls) == before
    assert fake_adk.raw_state(user.id, sid)["selected_post_id"] == a["id"]


def test_select_post_null_deselects(client, fake_adk, user, as_user, fake_redis):
    """Deselect is never checked against the board."""
    post = make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [post], "selected_post_id": post["id"]})

    body = client.post(
        f"/api/sessions/{sid}/select-post", json={"post_id": None}, headers=as_user
    ).json()
    assert body["selected_post_id"] is None
    assert fake_adk.raw_state(user.id, sid)["selected_post_id"] is None


def test_select_post_refuses_while_a_run_is_active(
    client, fake_adk, user, as_user, fake_redis
):
    """The task slot refuses selection before it can race the live run."""
    from app.services.task_redis import try_acquire_user_task

    post = make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [post], "selected_post_id": None})
    assert try_acquire_user_task(str(user.id), sid, "active-run")
    before = len(fake_adk.append_calls)

    response = client.post(
        f"/api/sessions/{sid}/select-post", json={"post_id": post["id"]}, headers=as_user
    )

    assert response.status_code == 409
    assert len(fake_adk.append_calls) == before
    assert fake_adk.raw_state(user.id, sid)["selected_post_id"] is None


def test_select_post_404s_for_another_users_session(
    client, fake_adk, as_user, second_user, fake_redis
):
    """Selection drives the next agent turn; setting it on someone else's
    session would redirect their run onto a post of the attacker's choosing."""
    post = make_session_post()
    sid = fake_adk.seed(second_user.id, state={"posts": [post]})

    resp = client.post(
        f"/api/sessions/{sid}/select-post", json={"post_id": post["id"]}, headers=as_user
    )
    assert resp.status_code == 404
    assert fake_adk.raw_state(second_user.id, sid).get("selected_post_id") is None


# --------------------------------------------------------------------------- #
# Auth sweep
# --------------------------------------------------------------------------- #
# Any uuid: FitSessionPostRequest needs one, else 422 before auth or tenancy is read.
_FIT_CONNECTION = "00000000-0000-4000-8000-000000000001"

_ROUTES = [
    ("POST", "/api/sessions", {"message": "hi"}),
    ("GET", "/api/sessions", None),
    ("GET", "/api/sessions/active-task", None),
    ("GET", "/api/sessions/{sid}", None),
    ("DELETE", "/api/sessions/{sid}", None),
    ("POST", "/api/sessions/{sid}/messages", {"message": "hi"}),
    ("GET", "/api/sessions/{sid}/task", None),
    ("POST", "/api/sessions/{sid}/task/cancel", None),
    ("POST", "/api/sessions/{sid}/select-post", {"post_id": "p1"}),
    ("PUT", "/api/sessions/{sid}/posts/p1", {"post": "x"}),
    ("DELETE", "/api/sessions/{sid}/posts/p1", None),
    ("POST", "/api/sessions/{sid}/posts/p1/restore", None),
    ("DELETE", "/api/sessions/{sid}/posts/p1/archived", None),
    ("POST", "/api/sessions/{sid}/posts/p1/fit", {"social_connection_id": _FIT_CONNECTION}),
    ("GET", "/api/sessions/{sid}/posts/p1/queue-time", None),
    ("GET", "/api/sessions/{sid}/plan", None),
    # The chat's default accounts, "Write for" (its Undo route went with).
    ("PUT", "/api/sessions/{sid}/accounts", {"add": [_FIT_CONNECTION]}),
    ("POST", "/api/sessions/{sid}/reply-offers/o1/dismiss", None),
    ("POST", "/api/sessions/{sid}/archive-offers/o1/dismiss", None),
    ("POST", "/api/sessions/{sid}/settings-changes/o1/undo", None),
    ("POST", "/api/sessions/{sid}/setup-changes/o1/undo", None),
    # A tool chip's content; its 404 over a chat holding that call: test_session_tool_sources.
    ("GET", "/api/sessions/{sid}/tool-sources/c1", None),
    ("GET", "/api/sessions/{sid}/tool-sources/c1/widget", None),
    # A reply's media refs resolved; another chat's ref: test_session_media_refs.
    ("GET", "/api/sessions/{sid}/media-refs?refs=1a2b3c4d:1", None),
    # A connector file a reply shows, saved to Media by the user's click.
    ("POST", "/api/sessions/{sid}/media-refs/save", {"ref": "1a2b3c4d:1"}),
]


@pytest.mark.parametrize("method,path,body", _ROUTES, ids=lambda v: str(v)[:40])
def test_every_session_route_rejects_an_anonymous_request(raw_client, method, path, body):
    """Enumerative, not illustrative: this is how `GET /{id}/task` and
    `POST /{id}/task/cancel` shipped without a tenant check. A route added to this
    router without `CurrentUser` fails here the day it lands."""
    url = path.format(sid=str(uuid.uuid4()))
    resp = raw_client.request(method, url, json=body)
    assert resp.status_code == 401, f"{method} {url} -> {resp.status_code}"


def test_route_table_covers_every_route_on_the_router():
    """I73 (guard). The sweep is only enumerative if the table is complete."""
    from app.api.routes.sessions import router

    live = {
        (method, "/api" + route.path)
        for route in router.routes
        for method in route.methods
        if method != "HEAD"
    }
    listed = {
        (method, path.split("?")[0].replace("{sid}", "{session_id}").replace("/p1", "/{post_id}")
         .replace("/o1", "/{offer_id}").replace("/c1", "/{call_id}"))
        for method, path, _ in _ROUTES
    }
    assert live == listed


@pytest.mark.parametrize(
    "fixture_name,expected", [("unverified_user", 401), ("banned_user", 403), ("suspended_user", 403)]
)
def test_session_routes_reject_non_active_users(raw_client, request, fixture_name, expected):
    """Verification and moderation status are enforced by the shared dependency;
    a chat turn is the most expensive thing a banned account could still trigger."""
    target = request.getfixturevalue(fixture_name)
    resp = raw_client.get("/api/sessions", headers=auth_headers(target))
    assert resp.status_code == expected


# --------------------------------------------------------------------------- #
# Cross-tenant sweep — invariant 3, enumerated
# --------------------------------------------------------------------------- #
#: Routes that take a `{session_id}`. The three collection routes
#: (`POST /`, `GET /`, `GET /active-task`) derive their scope from the token and
#: are covered by I13 / I40 instead.
_COLLECTION_ROUTES = {
    ("POST", "/api/sessions"),
    ("GET", "/api/sessions"),
    ("GET", "/api/sessions/active-task"),
}

_TENANT_ROUTES = [
    ("GET", "/api/sessions/{sid}", None),
    ("DELETE", "/api/sessions/{sid}", None),
    ("POST", "/api/sessions/{sid}/messages", {"message": "hi"}),
    ("GET", "/api/sessions/{sid}/task", None),
    ("POST", "/api/sessions/{sid}/task/cancel", None),
    ("POST", "/api/sessions/{sid}/select-post", {"post_id": "p1"}),
    ("PUT", "/api/sessions/{sid}/posts/p1", {"post": "hijacked"}),
    ("DELETE", "/api/sessions/{sid}/posts/p1", None),
    ("POST", "/api/sessions/{sid}/posts/p1/restore", None),
    ("DELETE", "/api/sessions/{sid}/posts/p1/archived", None),
    ("POST", "/api/sessions/{sid}/posts/p1/fit", {"social_connection_id": _FIT_CONNECTION}),
    ("GET", "/api/sessions/{sid}/posts/p1/queue-time", None),
    ("GET", "/api/sessions/{sid}/plan", None),
    # The chat's default accounts, "Write for" (its Undo route went with).
    ("PUT", "/api/sessions/{sid}/accounts", {"add": [_FIT_CONNECTION]}),
    ("POST", "/api/sessions/{sid}/reply-offers/o1/dismiss", None),
    ("POST", "/api/sessions/{sid}/archive-offers/o1/dismiss", None),
    ("POST", "/api/sessions/{sid}/settings-changes/o1/undo", None),
    ("POST", "/api/sessions/{sid}/setup-changes/o1/undo", None),
    # A tool chip's content; its 404 over a chat holding that call: test_session_tool_sources.
    ("GET", "/api/sessions/{sid}/tool-sources/c1", None),
    ("GET", "/api/sessions/{sid}/tool-sources/c1/widget", None),
    # A reply's media refs resolved; another chat's ref: test_session_media_refs.
    ("GET", "/api/sessions/{sid}/media-refs?refs=1a2b3c4d:1", None),
    # A connector file a reply shows, saved to Media by the user's click.
    ("POST", "/api/sessions/{sid}/media-refs/save", {"ref": "1a2b3c4d:1"}),
]


@pytest.mark.parametrize("method,path,body", _TENANT_ROUTES, ids=lambda v: str(v)[:40])
def test_every_session_scoped_route_404s_on_another_users_session(
    client, fake_adk, as_user, second_user, fake_redis, method, path, body
):
    """Invariant 3, enumerated the same way I73 enumerates auth.

    The victim's session is seeded with a post *and* an archived post both
    carrying the id these requests name, so a route that skipped its ownership
    lookup would find real work to do and answer 200 rather than 404. A new
    session-scoped route lands here the day it is added (the table guard below
    fails collection until it is classified).
    """
    sid = fake_adk.seed(
        second_user.id,
        state={
            "posts": [make_session_post(id="p1", post="theirs")],
            "archived_posts": [make_session_post(id="p1", post="theirs")],
            "selected_post_id": "p1",
            "models": {"slug": "sonnet", "name": "Sonnet"},
        },
    )

    resp = client.request(method, path.format(sid=sid), json=body, headers=as_user)
    assert resp.status_code == 404, f"{method} {path} -> {resp.status_code}"
    assert fake_adk.raw_state(second_user.id, sid)["posts"][0]["post"] == "theirs"


def test_tenant_sweep_classifies_every_route_on_the_router():
    """The sweep is only enumerative if nothing can be added without a verdict:
    each live route is either session-scoped (swept) or a collection route."""
    from app.api.routes.sessions import router

    live = {
        (method, "/api" + route.path)
        for route in router.routes
        for method in route.methods
        if method != "HEAD"
    }
    swept = {
        (entry.values[0], entry.values[1]) if hasattr(entry, "values") else (entry[0], entry[1])
        for entry in _TENANT_ROUTES
    }
    swept = {
        (m, p.split("?")[0].replace("{sid}", "{session_id}").replace("/p1", "/{post_id}").replace("/o1", "/{offer_id}")
            .replace("/c1", "/{call_id}"))
        for m, p in swept
    }
    assert live == swept | _COLLECTION_ROUTES
