"""Real two-writer races — the §93.5 harness.

The §0 isolation model (one connection, one outer transaction, savepoint-per-test)
is what makes the other ~1700 tests fast and side-effect-free. It also makes a race
**inexpressible**: two "sessions" that share one connection share one transaction and
therefore one lock owner, so `pg_advisory_xact_lock` never blocks and the loser never
loses. §05 line 35 is the cautionary tale — `FakeDB.refresh(with_for_update=True)` is
a no-op, so the single-use-token lock "the whole reason the lock exists" was never
exercised by the test that claimed to cover it.

Everything here therefore runs **outside** the rollback fixture:

* :func:`second_session` opens a genuinely separate connection on its own engine.
* Tests using it **commit**. There is no rollback to hide behind, so every one of
  them creates its own user and removes only that user's rows — see
  :func:`committed_user` (cleaning up by table instead of by owner wipes other
  tests' rows).
* They are `serial` and share one xdist group, so two of them never contend for the
  same advisory lock from different workers and read each other's contention as
  their own.

Import :data:`RACE_MARKS` and assign it to `pytestmark`; that is the whole contract.
"""

from __future__ import annotations

import inspect
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional, Sequence

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import settings
from app.database import Base

__all__ = [
    "RACE_MARKS",
    "RaceResult",
    "committed_user",
    "committing_client",
    "purge_user",
    "race",
    "race_engine",
    "real_session_local",
    "second_session",
]


# `serial` keeps these off the parallel path; `xdist_group` is what `--dist loadgroup`
# actually reads, and it must be present or two workers can run two race tests at once
# and block on each other's `wallet:<uid>` lock. `slow` keeps them out of the
# pre-commit gate — a race with a barrier and two commits costs ~0.5-2 s each.
RACE_MARKS = [
    pytest.mark.serial,
    pytest.mark.xdist_group("serial"),
    pytest.mark.slow,
    pytest.mark.integration,
]

_DEFAULT_TIMEOUT = 20.0

_engine: Optional[Engine] = None
_engine_lock = threading.Lock()


def race_engine() -> Engine:
    """A dedicated `NullPool` engine on the per-process test database.

    Deliberately not `app.database.engine`: that pool is what the `db` fixture holds
    its open outer transaction on, and a race that exhausts it would deadlock against
    the very test driving it. `NullPool` also guarantees each `connect()` is a new
    backend, which is the property the whole module depends on.
    """
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = create_engine(
                    settings.database_url,
                    poolclass=NullPool,
                    future=True,
                )
    return _engine


@contextmanager
def second_session() -> Iterator[Session]:
    """A session on its own connection and its own transaction. **You commit it.**

    Nothing rolls this back for you: whatever it commits survives the test. Use it
    only for rows owned by a :func:`committed_user`, whose teardown removes them.
    """
    factory = sessionmaker(bind=race_engine(), autocommit=False, autoflush=False, future=True)
    session = factory()
    try:
        yield session
    finally:
        try:
            session.rollback()
        finally:
            session.close()


@contextmanager
def real_session_local() -> Iterator[None]:
    """Point `SessionLocal` back at the real factory for the duration of the block.

    `tests/fixtures/guards.py::_db_access_policy` binds every `SessionLocal` in the
    process to the current test's savepoint session — or, for a test that never asked
    for `db`, to a factory that raises. Either is wrong inside a race: the code under
    test opens its own session per thread and must get a real, independent one.
    """
    from tests.conftest import _SESSION_PROXY

    previous = _SESSION_PROXY._override
    _SESSION_PROXY._set(None)
    try:
        yield
    finally:
        _SESSION_PROXY._set(previous)


@contextmanager
def committing_client(app: Any) -> Iterator[Any]:
    """A `TestClient` whose requests run on real, committing sessions.

    The `client` fixture overrides `get_db` with the test's rollback-isolated session,
    so two concurrent requests through it would share one transaction — the same
    collapse this module exists to avoid. Here each request gets its own connection
    and its own transaction, exactly as in production.

    Thread-safe by construction (a session per request, never shared), which is what
    lets `TestClient` be driven from both sides of :func:`race`.
    """
    from starlette.testclient import TestClient

    from app.database import get_db

    factory = sessionmaker(bind=race_engine(), autocommit=False, autoflush=False, future=True)

    def _override_get_db() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with real_session_local():
            yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_db, None)


# --------------------------------------------------------------------------- #
# Committed fixtures + their teardown
# --------------------------------------------------------------------------- #
def _owner_tables() -> Sequence[Any]:
    """Every mapped table with a `user_id` column, in safe delete order.

    Reflected from the metadata rather than hand-listed on purpose: a race test that
    exercises a new feature must not silently start leaking that feature's rows into
    the next test's counts. `sorted_tables` is dependency order, so reversed is
    child-before-parent.
    """
    return [t for t in reversed(Base.metadata.sorted_tables) if "user_id" in t.c]


def purge_user(session: Session, user_id: Any) -> None:
    """Delete every row this user owns, then the user. Commits.

    Scoped by owner, never by table — a committing test that truncates a table takes
    every other test's data with it.
    """
    for table in _owner_tables():
        session.execute(table.delete().where(table.c.user_id == user_id))
    session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": str(user_id)})
    session.commit()


@contextmanager
def committed_user(**kwargs: Any) -> Iterator[Any]:
    """A real, **committed** user that other connections can see, purged on exit.

    A user built through the `db` fixture is invisible to a second connection (its
    transaction never commits), so every race test starts here. Keyword arguments go
    straight to `make_user` / `make_paid_user` — pass `plan=` for the paid variant.

    `fund=True` also commits one bought credit pack: post-sunset no plan carries an
    allowance, so a race over a metered action needs a COMMITTED ledger row or both
    sides 429 at the credit gate before the race under test happens.
    """
    from tests.factories import make_paid_user, make_user
    from tests.factories.credits import make_credit_purchase

    fund = kwargs.pop("fund", False)
    make = make_paid_user if kwargs.get("plan") not in (None, "free") else make_user
    with second_session() as session:
        user = make(session, **kwargs)
        if fund:
            make_credit_purchase(session, user)
        session.commit()
        session.refresh(user)
        user_id = user.id
        try:
            yield user
        finally:
            session.rollback()
            purge_user(session, user_id)


# --------------------------------------------------------------------------- #
# The race itself
# --------------------------------------------------------------------------- #
@dataclass
class RaceResult:
    """What both sides returned, and what they raised.

    `exc_a` / `exc_b` are the exception objects themselves, not strings: a race
    assertion is usually "exactly one side raised `LimitExceeded`", which needs the
    type and often the `.code`.
    """

    a: Any = None
    b: Any = None
    exc_a: Optional[BaseException] = None
    exc_b: Optional[BaseException] = None

    @property
    def results(self) -> list[Any]:
        return [self.a, self.b]

    @property
    def exceptions(self) -> list[BaseException]:
        return [e for e in (self.exc_a, self.exc_b) if e is not None]

    def winners(self) -> list[Any]:
        """Return values of the sides that did not raise."""
        return [r for r, e in ((self.a, self.exc_a), (self.b, self.exc_b)) if e is None]

    def raise_unexpected(self, *allowed: type[BaseException]) -> None:
        """Re-raise anything outside `allowed` — a race that fails on an unrelated
        `ProgrammingError` otherwise reads as "the lock worked"."""
        for exc in self.exceptions:
            if not isinstance(exc, allowed):
                raise exc


def _invoke(fn: Callable[..., Any], sync: Callable[[], None]) -> Any:
    """Call `fn`, passing `sync` only if it declares a parameter for it."""
    try:
        takes_arg = bool(inspect.signature(fn).parameters)
    except (TypeError, ValueError):  # builtins / C callables
        takes_arg = False
    return fn(sync) if takes_arg else fn()


@contextmanager
def _barrier_seam(
    barrier_at: Optional[tuple[Any, str]],
    sync: Callable[[], None],
    when: str = "before",
) -> Iterator[None]:
    """Make the first call to `target.attr` in each thread wait for the other side.

    This is how the barrier lands *inside* the critical section instead of before it:
    patch the read the lock is meant to protect (`can_fund_from_balance`,
    `latest_batch`, …) and both threads arrive at it together, so the lock is the only
    thing that can separate them. Per-thread state, so a helper called twice by one
    side syncs once.

    ``when`` decides which SIDE of the seam the barrier sits on, and the two are not
    interchangeable:

    ``"before"`` (default) releases both threads *into* the patched call. Right when
    the seam IS the contended operation — an advisory-lock acquisition, an atomic
    claim — because whatever separates them afterwards is the thing under test.

    ``"after"`` releases them only once the call has RETURNED in both threads. Right
    when the seam is a READ whose staleness is the point: a control test that neuters
    the lock and asserts the double-spend really happened. Entry sync alone does not
    give that. It guarantees both threads *start* together and nothing after; the
    winner can then run its whole read → decide → insert → COMMIT before the loser's
    SELECT even leaves the client, and the loser reads a balance that is already spent
    and behaves exactly like a wallet that was empty all along. The test reports the
    ordinary quota wall (a 429 next to the expected 201) and reads like a wallet bug,
    when in fact the two sides simply never overlapped — which is why it only ever
    goes red on a loaded machine. Syncing on exit pins both stale reads in place
    before either side can commit, and the outcome stops depending on the scheduler.

    ``"after"`` holds the barrier while the seam's side effects are live, so never put
    it on a call that ACQUIRES something the peer must have to reach its own seam: the
    peer would block on that instead of arriving and the barrier would time out. That
    asymmetry is why ``"before"`` is the default.
    """
    if barrier_at is None:
        yield
        return
    target, attr = barrier_at
    original = getattr(target, attr)
    local = threading.local()

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if getattr(local, "synced", False):
            return original(*args, **kwargs)
        local.synced = True
        if when == "before":
            sync()
            return original(*args, **kwargs)
        # "after": the peer is unblocked by `run`'s `barrier.abort()` if this raises.
        value = original(*args, **kwargs)
        sync()
        return value

    setattr(target, attr, wrapper)
    try:
        yield
    finally:
        setattr(target, attr, original)


def race(
    fn_a: Callable[..., Any],
    fn_b: Callable[..., Any],
    *,
    barrier_at: Optional[tuple[Any, str]] = None,
    barrier_when: str = "before",
    timeout: float = _DEFAULT_TIMEOUT,
) -> RaceResult:
    """Run `fn_a` and `fn_b` in two threads, released together, and collect both outcomes.

    Each callable may declare a single parameter to receive `sync` — a zero-argument
    callable that blocks until both threads have called it — for closures that need to
    choose their own convergence point. `barrier_at=(module, "name")` does the same
    thing by patching a seam, which is usually closer to the contended line, and
    `barrier_when` chooses which side of that seam the barrier sits on — see
    :func:`_barrier_seam`, where the choice is load-bearing rather than stylistic.

    With neither, both sides sync immediately before their first statement; that is
    enough for a race whose critical section starts at once (two identical HTTP POSTs),
    and not enough for one that does setup first.

    Never raises what the callables raised — they land in `exc_a` / `exc_b`, because
    "exactly one side failed" is the assertion. A thread still running after `timeout`
    is a hung lock and raises `TimeoutError`: it cannot be killed, and letting the run
    continue leaks a backend holding the lock into every later test.
    """
    # A shorter fuse on the barrier than on the join, so that a side which never
    # ARRIVES is diagnosed as exactly that. At equal fuses the waiter breaks and the
    # joiner gives up in the same instant, and which one reports is a coin flip — half
    # the time you get "a lock was never released", which is the opposite of true.
    barrier = threading.Barrier(2, timeout=max(0.1, timeout * 0.8))
    never_met = threading.Event()

    def sync() -> None:
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            # The other side died or timed out before arriving. Carrying on is right:
            # this side's outcome is still evidence, and its exception is reported.
            # Record it, though: if the peer merely returned WITHOUT passing through
            # the sync point, both sides ran alone and the run proves nothing — and
            # the assertion it then fails is about the product, naming the wrong bug.
            never_met.set()

    result = RaceResult()
    lock = threading.Lock()

    def run(fn: Callable[..., Any], slot: str) -> None:
        try:
            value = _invoke(fn, sync)
            with lock:
                setattr(result, slot, value)
        except BaseException as exc:  # noqa: BLE001 - the point is to report it, not raise
            barrier.abort()  # unblock a peer already waiting on us
            with lock:
                setattr(result, f"exc_{slot}", exc)

    takes_sync = [
        bool(inspect.signature(f).parameters) if callable(f) else False for f in (fn_a, fn_b)
    ]
    auto_sync = barrier_at is None and not all(takes_sync)

    def wrap(fn: Callable[..., Any], declares_sync: bool) -> Callable[..., Any]:
        if not auto_sync or declares_sync:
            return fn
        return lambda: (sync(), fn())[1]

    threads = [
        threading.Thread(target=run, args=(wrap(fn_a, takes_sync[0]), "a"), daemon=True),
        threading.Thread(target=run, args=(wrap(fn_b, takes_sync[1]), "b"), daemon=True),
    ]
    with _barrier_seam(barrier_at, sync, barrier_when):
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout)
        stuck = [t for t in threads if t.is_alive()]
    if stuck:
        raise TimeoutError(
            f"{len(stuck)} race thread(s) still running after {timeout}s — a lock was "
            "never released. The backend is still holding it; fail loudly rather than "
            "poison every test after this one."
        )
    # A side that raised aborts the barrier on its way out, so its peer's broken wait
    # is expected and the exception is the real story — `raise_unexpected` tells it.
    if never_met.is_set() and not result.exceptions:
        seam = f"`{barrier_at[1]}`" if barrier_at else "`sync()`"
        raise AssertionError(
            f"the two sides never met at the barrier: one of them finished without "
            f"passing through {seam}, so they ran sequentially and this result is not "
            "evidence about any lock. Whatever it asserts next would be blaming the "
            "product for a race that did not happen."
        )
    return result
