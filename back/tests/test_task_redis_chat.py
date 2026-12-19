"""The chat half of `task_redis` + the playbook progress channel.

`try_acquire_user_task` is the only thing bounding concurrent chat turns, and a
chat turn is the most expensive operation in the product (one LLM run per turn,
billed as an credit). If the cap stops holding, a user can fan out an
unbounded number of runs against a single credit check — the credit gate is
read-then-write and runs *before* the row is written, so `CHAT_MAX_CONCURRENT`
is literally the bound on the overrun.

Two layers on purpose:

* The semantic tests run on `fakeredis`, which executes the acquire **Lua script
  for real** — the branch structure (SISMEMBER guard, SCARD cap, key TTLs) is
  exercised, not stubbed.
* The atomicity of that script cannot be proved by any in-process fake, so the
  cap itself is raced against the **real** Redis with two threads released
  together.

  There is no separate test Redis: `settings.redis_url` is `redis://redis:6379/0`
  in the test env, the same database the dev app and the Celery workers use. That
  is why those two tests (a) key everything off a fresh `uuid4`, so a key can
  never collide with a real user's or a real session's, (b) delete exactly the
  keys they created in a `finally`, and (c) never FLUSHDB — which would wipe the
  dev app's keyspace along with every other test's. A hard kill mid-race leaks at
  most five keys, each with the 600 s `TASK_TTL` already on it.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager

from fakeredis import FakeStrictRedis

from app.services import task_redis
from app.services.task_redis import (
    CHAT_MAX_CONCURRENT,
    TASK_TTL,
    clear_task_keys,
    get_session_task,
    get_user_active_sessions,
    is_task_cancelled,
    set_task_cancelled,
    try_acquire_user_task,
)
from tests.support.concurrency import RACE_MARKS, race
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def _ids(n: int = 1) -> list[str]:
    return [f"t-{uuid.uuid4().hex[:10]}" for _ in range(n)]


def _uid() -> str:
    return f"u-{uuid.uuid4().hex[:10]}"


# --------------------------------------------------------------------------- #
# the acquire/release contract, on the real Lua script.
# --------------------------------------------------------------------------- #
def test_first_acquire_claims_the_slot_and_stamps_both_keys(fake_redis):
    """Both keys matter: the user set is what the cap counts, the session key is
    what `GET /{id}/task` polls. A TTL on each is the only automatic recovery
    when a worker dies mid-run."""
    user, session, task = _uid(), *_ids(2)

    assert try_acquire_user_task(user, session, task) is True

    assert fake_redis.smembers(f"task:user:{user}") == {session}
    assert fake_redis.get(f"task:session:{session}") == task
    assert 0 < fake_redis.ttl(f"task:user:{user}") <= TASK_TTL
    assert 0 < fake_redis.ttl(f"task:session:{session}") <= TASK_TTL


def test_same_session_cannot_run_two_turns_at_once(fake_redis):
    """The SISMEMBER guard is what turns a double-submit into a 409 instead of a
    second billed LLM run against the same session state."""
    user, session, first, second = _uid(), *_ids(3)

    assert try_acquire_user_task(user, session, first) is True
    assert try_acquire_user_task(user, session, second) is False
    # The in-flight task id must survive the rejected attempt — the FE polls it.
    assert fake_redis.get(f"task:session:{session}") == first


def test_atomic_acquire_distinguishes_each_refusal_reason(fake_redis):
    user, session, first, second = _uid(), *_ids(3)
    reason = task_redis.acquire_user_task_reason
    assert reason(user, session, first) == 1
    assert reason(user, session, second) == -4
    clear_task_keys(user, session, first)

    for key, value, expected in (
        (f"task:rescue:{session}", "old", -1),
        (f"task:edit:{session}", "editor", -2),
        (f"adk:session:busy:{session}", "old", -3),
    ):
        fake_redis.set(key, value, ex=60)
        assert reason(user, session, second) == expected
        assert not try_acquire_user_task(user, session, second)
        fake_redis.delete(key)

    others = _ids(CHAT_MAX_CONCURRENT)
    for sid in others:
        assert reason(user, sid, f"task-{sid}") == 1
    assert reason(user, session, second) == -5


def test_rescue_hold_blocks_atomic_acquire_even_without_old_slot(fake_redis):
    user, session, task = _uid(), *_ids(2)
    fake_redis.set(f"task:rescue:{session}", "old", ex=300)

    assert try_acquire_user_task(user, session, task) is False
    assert fake_redis.get(f"task:session:{session}") is None
    assert fake_redis.smembers(f"task:user:{user}") == set()


def test_edit_lease_and_task_slot_exclude_each_other_atomically(fake_redis):
    user, session, task = _uid(), *_ids(2)
    token = "edit-one"
    assert task_redis.acquire_edit_lease(session, token) == 1
    assert try_acquire_user_task(user, session, task) is False
    assert fake_redis.get(f"task:session:{session}") is None
    assert task_redis.acquire_edit_lease(session, "edit-two") == -1
    assert task_redis.edit_lease_owned(session, token)
    assert task_redis.release_edit_lease(session, "edit-two") is False
    assert task_redis.release_edit_lease(session, token) is True
    assert try_acquire_user_task(user, session, task) is True
    assert task_redis.acquire_edit_lease(session, "edit-three") == 0


def test_busy_runner_blocks_new_task_after_cancel_clears_slot(fake_redis):
    user, session, old, new = _uid(), *_ids(3)
    assert try_acquire_user_task(user, session, old)
    fake_redis.set(f"adk:session:busy:{session}", old, ex=900)
    assert clear_task_keys(user, session, old)
    assert not try_acquire_user_task(user, session, new)


def test_edit_lease_rescue_hold_and_ownership(fake_redis):
    session = _ids()[0]
    fake_redis.set(f"task:rescue:{session}", "old-run", ex=60)
    assert task_redis.acquire_edit_lease(session, "new-edit") == 0
    fake_redis.delete(f"task:rescue:{session}")
    assert task_redis.acquire_edit_lease(session, "new-edit") == 1
    assert task_redis.renew_edit_lease(session, "other") is False
    assert task_redis.renew_edit_lease(session, "new-edit") is True
    assert 0 < fake_redis.ttl(f"task:edit:{session}") <= task_redis.EDIT_LEASE_TTL


def test_the_cap_refuses_the_session_past_the_limit(fake_redis):
    """`CHAT_MAX_CONCURRENT` sessions may run; the next one is refused. This is
    the bound on credit overrun, so the boundary is asserted from both sides."""
    user = _uid()
    sessions = _ids(CHAT_MAX_CONCURRENT + 1)

    accepted = [try_acquire_user_task(user, s, f"task-{s}") for s in sessions]

    assert accepted == [True] * CHAT_MAX_CONCURRENT + [False]
    assert fake_redis.scard(f"task:user:{user}") == CHAT_MAX_CONCURRENT
    # The refused session left nothing behind.
    assert fake_redis.get(f"task:session:{sessions[-1]}") is None


def test_clearing_a_slot_lets_the_next_session_in(fake_redis):
    """Release has to free capacity, not just delete the poll key — otherwise a
    user is locked out of chat for the full 600 s TTL after three turns."""
    user = _uid()
    sessions = _ids(CHAT_MAX_CONCURRENT + 1)
    for s in sessions[:CHAT_MAX_CONCURRENT]:
        assert try_acquire_user_task(user, s, f"task-{s}") is True
    assert try_acquire_user_task(user, sessions[-1], "task-extra") is False

    clear_task_keys(user, sessions[0])

    assert try_acquire_user_task(user, sessions[-1], "task-extra") is True
    assert fake_redis.get(f"task:session:{sessions[0]}") is None


def test_reacquiring_a_cleared_session_is_allowed(fake_redis):
    """The normal turn-after-turn path: clear, then send again."""
    user, session = _uid(), _ids()[0]
    assert try_acquire_user_task(user, session, "task-1") is True

    clear_task_keys(user, session)

    assert try_acquire_user_task(user, session, "task-2") is True
    assert get_session_task(session) == "task-2"


# --------------------------------------------------------------------------- #
# blast radius of a cross-tenant clear (BUGS.md #1/#2).
# --------------------------------------------------------------------------- #
def test_clearing_with_a_foreign_user_id_strands_the_owners_slot(fake_redis):
    """`GET /{id}/task` and `POST /{id}/task/cancel` take the session id from the
    URL and the user id from the *caller's* token, with no ownership check. So an
    attacker's id can be paired with a victim's session here.

    This pins what that costs today: the poll key is destroyed (the owner's FE
    loses the running task) while the owner's set entry survives, so the owner
    cannot start that session again until the 600 s TTL expires. Whichever way
    the routes are fixed, this test documents the exact damage the fix removes.
    """
    owner, attacker, session = _uid(), _uid(), _ids()[0]
    assert try_acquire_user_task(owner, session, "task-1") is True

    clear_task_keys(attacker, session)

    assert fake_redis.get(f"task:session:{session}") is None  # poll key destroyed
    assert fake_redis.smembers(f"task:user:{owner}") == {session}  # slot NOT freed
    # And the owner cannot recover it: the SISMEMBER guard still fires.
    assert try_acquire_user_task(owner, session, "task-2") is False


# --------------------------------------------------------------------------- #
# readers and the cancel flag.
# --------------------------------------------------------------------------- #
def test_readers_report_nothing_when_no_task_is_running(fake_redis):
    """`None` / `[]` (never a raise, never a stale value) is what the route layer
    turns into `{"status": "none"}`."""
    assert get_session_task(_ids()[0]) is None
    assert get_user_active_sessions(_uid()) == []


def test_active_sessions_lists_only_that_users_running_sessions(fake_redis):
    """The `GET /sessions/active-task` response is built from this — leaking
    another user's session ids here leaks them to the FE."""
    user_a, user_b = _uid(), _uid()
    a1, a2, b1 = _ids(3)
    for user, session in ((user_a, a1), (user_a, a2), (user_b, b1)):
        assert try_acquire_user_task(user, session, f"task-{session}") is True

    assert sorted(get_user_active_sessions(user_a)) == sorted([a1, a2])
    assert get_user_active_sessions(user_b) == [b1]


def test_cancel_flag_round_trips_and_defaults_to_not_cancelled(fake_redis):
    """The task's exception handler reads this to decide `status="cancelled"` vs
    `status="failed"` — and, critically, whether to `logger.error` (which would
    otherwise fire a product analytics error for every user-cancelled turn)."""
    cancelled, untouched = _ids(2)

    set_task_cancelled(cancelled)

    assert is_task_cancelled(cancelled) is True
    assert is_task_cancelled(untouched) is False
    assert 0 < fake_redis.ttl(f"task:cancelled:{cancelled}") <= task_redis.CANCEL_FLAG_TTL


# --------------------------------------------------------------------------- #
# The cap under real contention — real Redis, two threads.
# --------------------------------------------------------------------------- #
@contextmanager
def _own_keys(*keys: str):
    """Delete exactly the keys this test created, on the way out.

    These tests run against the shared test Redis (db 15) outside any rollback,
    so cleanup is by key name. Never `flushdb` here.
    """
    try:
        yield
    finally:
        client = task_redis.get_redis()
        for key in keys:
            client.delete(key)


def _race_test(fn):
    """Apply the shared race marks (serial + xdist group + slow + integration)."""
    for mark in reversed(RACE_MARKS):
        fn = mark(fn)
    return fn


def _real_client():
    """The genuine Redis client, warmed.

    Asserted, not assumed: `fakeredis` serialises every command behind one
    server lock, so a race run against it passes even when the acquire is a
    read followed by a separate write. If a future autouse fixture starts
    faking Redis suite-wide, these two tests must fail loudly rather than
    quietly stop proving anything.
    """
    client = task_redis.get_redis()
    assert not isinstance(client, FakeStrictRedis), (
        "the concurrency cap must be raced against real Redis, not a fake"
    )
    # Second guard, for the same reason: a fake that is not a FakeStrictRedis
    # subclass would slip past the check above. EVAL is what the cap is made of.
    assert client.eval("return 1", 0) == 1
    client.ping()  # warm the connection so the barrier is the only sync point
    return client


@_race_test
def test_concurrent_acquires_cannot_overshoot_the_cap():
    """Two simultaneous `POST /messages` with the user already at
    `CHAT_MAX_CONCURRENT - 1` must produce exactly one extra run.

    This is the assertion `fakeredis` cannot make: the cap only holds because
    SCARD-then-SADD happens inside one Lua script on one Redis. Replace the
    script with a read followed by a write and this goes to two winners — two
    LLM runs, one credit check.
    """
    user = _uid()
    seeded = _ids(CHAT_MAX_CONCURRENT - 1)
    contender_a, contender_b = _ids(2)
    client = _real_client()

    keys = [f"task:user:{user}"] + [
        f"task:session:{s}" for s in seeded + [contender_a, contender_b]
    ]
    with _own_keys(*keys):
        for session in seeded:
            assert try_acquire_user_task(user, session, f"task-{session}") is True

        result = race(
            lambda: try_acquire_user_task(user, contender_a, "task-a"),
            lambda: try_acquire_user_task(user, contender_b, "task-b"),
        )
        result.raise_unexpected()

        assert sorted(result.results) == [False, True], (
            "exactly one contender may take the last slot"
        )
        assert client.scard(f"task:user:{user}") == CHAT_MAX_CONCURRENT


@_race_test
def test_a_double_submit_of_one_session_yields_one_run():
    """A double-click (or an FE retry) fires two identical sends. Both threads
    see an empty set, so only the atomic SISMEMBER-inside-the-script stops the
    session from being billed twice."""
    user, session = _uid(), _ids()[0]
    client = _real_client()

    with _own_keys(f"task:user:{user}", f"task:session:{session}"):
        result = race(
            lambda: try_acquire_user_task(user, session, "task-a"),
            lambda: try_acquire_user_task(user, session, "task-b"),
        )
        result.raise_unexpected()

        assert sorted(result.results) == [False, True]
        assert client.scard(f"task:user:{user}") == 1


# --------------------------------------------------------------------------- #
# A revoked run keeps unwinding after the route has already freed its slot.
# --------------------------------------------------------------------------- #
def test_a_dead_runs_late_clear_cannot_release_its_replacement(fake_redis):
    """Cancelling revokes the Celery task and clears these keys straight away so
    the user can send again — but the revoked worker is still unwinding and
    clears them a second time from its own teardown. Unscoped, that second clear
    released whatever run had taken the slot in between: two runs on one session,
    both appending to the same transcript.
    """
    user, session = _uid(), _ids()[0]
    assert try_acquire_user_task(user, session, "task-cancelled") is True

    # The cancel route releases the slot it revoked.
    assert clear_task_keys(user, session, "task-cancelled") is True
    # The user immediately sends again.
    assert try_acquire_user_task(user, session, "task-replacement") is True

    # NOW the dying worker's teardown fires.
    assert clear_task_keys(user, session, "task-cancelled") is False

    assert get_session_task(session) == "task-replacement"
    assert fake_redis.smembers(f"task:user:{user}") == {session}


def test_an_unscoped_clear_is_still_unconditional(fake_redis):
    """Admin and e2e cleanup have no run identity to check against."""
    user, session = _uid(), _ids()[0]
    assert try_acquire_user_task(user, session, "task-1") is True
    assert clear_task_keys(user, session) is True
    assert get_session_task(session) is None
