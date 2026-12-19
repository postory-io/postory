"""`CHAT_MAX_CONCURRENT` as an actual concurrency gate — two threads, one Redis.

And §4's "read-then-write credit gate" bullet. The cap is
not a nicety: `check_credit_limit` reads the spend and the row that records it is
written minutes later by the Celery task, so the *only* bound on how far a user
can overrun their credit pool is how many chats can be in flight at once. That
bound is one Lua script, `task_redis.try_acquire_user_task`.

A single-threaded test can reach the cheap pre-check in `send_message_route` and
nothing else — the pre-check is a read-then-decide and would pass both sides of a
real race. So this module runs the two requests for real:

* two threads, released together **inside** the route, one step before the
  atomic acquire (`barrier_at` patches the name the route resolves);
* the genuine Redis the app is configured for — a `fakeredis` server would be
  proving the fake's `EVAL` is atomic, not Redis';
* two separate DB connections via `committing_client`, because the §0 fixture's
  single shared transaction cannot express two concurrent writers at all.

Every key touched is namespaced by a freshly created user's uuid and removed in
a `finally`, per §0/`project_tests_share_dev_db`.
"""

from __future__ import annotations

import uuid
from typing import Iterator

import pytest

from app.services.task_redis import CHAT_MAX_CONCURRENT, get_redis
from tests.factories import auth_headers
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_state,
)
from tests.support.concurrency import RACE_MARKS, committed_user, committing_client, race

pytestmark = RACE_MARKS



@pytest.fixture(autouse=True)
def _graph_dispatch(monkeypatch):
    """Every turn here dispatches the graph task: a local stack's back/.env may turn
    the canned Studio turn on (``settings.studio_stub_turn``), and this file is
    about the real dispatch."""
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", False)


@pytest.fixture()
def user(db):
    """A FUNDED account, overriding the empty-ledger default.

    Post-sunset the plan allowance is 0 and chat is paid from the extra-credit
    ledger, so an unfunded account cannot send a chat message — every test in
    this file would 429 before reaching the thing it is actually about.
    """
    from tests.factories import make_user
    from tests.factories.credits import make_credit_purchase

    user = make_user(db)
    make_credit_purchase(db, user)
    return user

@pytest.fixture()
def redis_keys() -> Iterator[list[str]]:
    """Collect the Redis keys a test creates and drop exactly those at the end."""
    keys: list[str] = []
    try:
        yield keys
    finally:
        if keys:
            get_redis().delete(*keys)


@pytest.fixture()
def dispatched(monkeypatch):
    """Stub the turn queue's push — the race is about the slot, not the worker."""
    from tests.support.turns import record_turns

    return record_turns(monkeypatch)


@pytest.fixture()
def analytics(monkeypatch):
    """Collect `analytics_capture` (the real one no-ops with DEBUG=true).

    Patched on the chat service — where the turn reads it since the route split."""
    from app.services.sessions import chat as chat_service

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        chat_service,
        "analytics_capture",
        lambda **kw: events.append((kw["event"], kw.get("properties") or {})),
    )
    return events


def _occupy(user_id, count, keys):
    """Park `count` live chat slots for the user, the way a running task does."""
    redis = get_redis()
    user_key = f"task:user:{user_id}"
    keys.append(user_key)
    for i in range(count):
        sid = f"live-{uuid.uuid4().hex[:8]}"
        redis.sadd(user_key, sid)
        session_key = f"task:session:{sid}"
        redis.set(session_key, f"task-{i}", ex=600)
        keys.append(session_key)
    redis.expire(user_key, 600)


@pytest.mark.slow
def test_two_simultaneous_sends_cannot_overshoot_the_concurrency_cap(
    fastapi_app, fake_adk, dispatched, analytics, redis_keys
):
    """The last free slot may be handed out exactly once.

    Both requests pass the pre-check (each reads 2 < 3 before either writes), so
    only the atomic `SCARD`-then-`SADD` inside the Lua script separates them. If
    that script were replaced by a read-then-write in Python — the obvious
    "simplification" — both would be admitted, the user would run 4 concurrent
    chats, and the credit gate's bounded overrun would become unbounded.
    """
    with committed_user(fund=True) as user:
        headers = auth_headers(user)
        _occupy(user.id, CHAT_MAX_CONCURRENT - 1, redis_keys)

        with committing_client(fastapi_app) as client:
            from app.services.sessions import chat as chat_service

            sessions = []
            for _ in range(2):
                sid = fake_adk.seed(user.id, state=make_session_state())
                sessions.append(sid)
                redis_keys.append(f"task:session:{sid}")

            def send(session_id):
                return lambda: client.post(
                    f"/api/sessions/{session_id}/messages",
                    json={"message": "go"},
                    headers=headers,
                )

            result = race(
                send(sessions[0]),
                send(sessions[1]),
                barrier_at=(chat_service, "acquire_user_task_reason"),
            )
            result.raise_unexpected()

            codes = sorted(r.status_code for r in result.results)
            assert codes == [200, 409], f"both sides got {codes}"

            loser = next(r for r in result.results if r.status_code == 409)
            assert str(CHAT_MAX_CONCURRENT) in loser.json()["detail"]
            assert len(dispatched) == 1
            assert [e for e, _ in analytics] == ["agent_request_concurrent_limit_hit"]
            assert (
                get_redis().scard(f"task:user:{user.id}") == CHAT_MAX_CONCURRENT
            ), "the user's running set grew past the cap"


@pytest.mark.slow
def test_two_simultaneous_sends_on_one_session_dispatch_a_single_task(
    fastapi_app, fake_adk, dispatched, analytics, redis_keys
):
    """A double-submit on the same chat must enqueue one task, not two.

    With no slots taken, the pre-check block is skipped entirely, so the
    `SISMEMBER` guard at the top of the Lua script is the only thing between a
    double-click and two workers appending to one ADK session — which both
    corrupts the transcript (stale-session errors) and bills the turn twice.
    """
    with committed_user(fund=True) as user:
        headers = auth_headers(user)
        redis_keys.append(f"task:user:{user.id}")

        with committing_client(fastapi_app) as client:
            from app.services.sessions import chat as chat_service

            sid = fake_adk.seed(user.id, state=make_session_state())
            redis_keys.append(f"task:session:{sid}")

            def send():
                return client.post(
                    f"/api/sessions/{sid}/messages",
                    json={"message": "go"},
                    headers=headers,
                )

            result = race(send, send, barrier_at=(chat_service, "try_acquire_user_task"))
            result.raise_unexpected()

            codes = sorted(r.status_code for r in result.results)
            assert codes == [200, 409], f"both sides got {codes}"
            assert len(dispatched) == 1
            assert get_redis().scard(f"task:user:{user.id}") == 1
