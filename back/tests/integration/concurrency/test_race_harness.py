"""The concurrency harness, tested against itself.

Every race test in this package is only as trustworthy as these four properties, and
each has a documented way of being silently false:

* two sessions really are two backends (the §0 fixture's are not);
* an advisory lock taken on one really does block the other (a shared connection
  makes it a no-op — §05 line 35);
* the barrier releases both sides inside the critical section;
* a committing test's rows are gone afterwards.

If this file is green, a failing race test downstream is a bug in the product. If it
is red, nothing else in this package means anything.
"""

from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import text

from tests.support.concurrency import (
    RACE_MARKS,
    committed_user,
    purge_user,
    race,
    second_session,
)

pytestmark = RACE_MARKS


def test_second_session_is_a_different_backend():
    """Two `second_session()`s must be two Postgres backends, not one.

    `pg_backend_pid()` is the only honest check: same pid ⇒ same connection ⇒ same
    transaction ⇒ every lock assertion in this package is vacuous.
    """
    with second_session() as one, second_session() as two:
        pid_one = one.execute(text("SELECT pg_backend_pid()")).scalar()
        pid_two = two.execute(text("SELECT pg_backend_pid()")).scalar()
    assert pid_one != pid_two


def test_the_db_fixture_cannot_express_a_race(db):
    """Pins *why* this module exists.

    The `db` fixture's session and a savepoint child of it share one backend, so a
    transaction-scoped advisory lock taken by one is already held by the other and
    `pg_try_advisory_xact_lock` returns True twice. That is the collapse
    `second_session` avoids, and it is worth failing loudly if SQLAlchemy ever
    changes it.
    """
    first = db.execute(text("SELECT pg_try_advisory_xact_lock(987654321)")).scalar()
    second = db.execute(text("SELECT pg_try_advisory_xact_lock(987654321)")).scalar()
    assert (first, second) == (True, True)


def test_an_advisory_lock_actually_blocks_the_other_connection():
    """The property every wallet/quota race test rests on.

    Thread A takes `pg_advisory_xact_lock`, syncs, holds it briefly, then commits.
    Thread B tries `pg_try_advisory_xact_lock` after the sync and must be refused —
    with two real backends it is, with one shared connection it is not.
    """
    key = 0x5A5A_0001
    order: list[str] = []

    def holder(sync):
        with second_session() as session:
            session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})
            order.append("a-locked")
            sync()
            time.sleep(0.25)  # keep it held across B's attempt
            session.commit()  # xact lock released here
            order.append("a-committed")

    def contender(sync):
        sync()
        with second_session() as session:
            got = session.execute(
                text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key}
            ).scalar()
            order.append(f"b-try={got}")
            session.rollback()
            return got

    result = race(holder, contender)
    result.raise_unexpected()
    assert result.b is False, f"B acquired a lock A was holding; order={order}"


def test_race_reports_both_sides_including_the_one_that_raised():
    """Neither side's outcome may be swallowed — "exactly one failed" is the assertion."""

    def ok():
        return "fine"

    def boom():
        raise ValueError("nope")

    result = race(ok, boom)
    assert result.a == "fine"
    assert result.b is None
    assert isinstance(result.exc_b, ValueError)
    assert result.winners() == ["fine"]


def test_barrier_at_releases_both_threads_inside_the_patched_call():
    """`barrier_at` must sync at the seam, not at thread start.

    Both sides record the wall clock immediately after entering the patched function;
    if the barrier worked, those two instants are within a few ms of each other even
    though one side slept for 300 ms beforehand.
    """

    class Seam:
        @staticmethod
        def read():
            return time.monotonic()

    entered: list[float] = []
    guard = threading.Lock()

    def early():
        value = Seam.read()
        with guard:
            entered.append(value)

    def late():
        time.sleep(0.3)
        value = Seam.read()
        with guard:
            entered.append(value)

    original = Seam.read
    result = race(early, late, barrier_at=(Seam, "read"))
    result.raise_unexpected()
    assert len(entered) == 2
    assert abs(entered[0] - entered[1]) < 0.1, entered
    # The seam is restored on the way out — a leaked wrapper would sync every later
    # test in the process against a barrier nobody else is waiting on.
    assert Seam.read is original


def test_barrier_when_after_pins_both_stale_reads_before_either_side_commits():
    """`barrier_when="after"` — the property the wallet control test rests on.

    Entry sync releases both threads together and guarantees nothing after that: the
    side that gets the GIL first can read, decide and commit while the other is still
    descheduled, and the other then reads a value that is already spent. That is a
    scheduler outcome, not a lock outcome, and it is what made
    `test_without_the_wallet_lock_...` flake only on a loaded machine.

    Modelled here with the shape it fails in: two spenders on one balance of 5, one
    of them delayed. Under `"before"` the log would read [5, 0] and the balance would
    settle at 0 — the loser walled, no overdraft. Under `"after"` both reads are held
    open until each side has one, so both see 5 and the balance really goes negative.
    """

    state = {"balance": 5}
    seen: list[int] = []
    guard = threading.Lock()

    class Wallet:
        @staticmethod
        def read():
            return state["balance"]

    def spender(delay: float):
        def attempt():
            time.sleep(delay)
            balance = Wallet.read()
            with guard:
                seen.append(balance)
                if balance >= 5:
                    state["balance"] -= 5  # the "commit" — a debit that counts
            return balance

        return attempt

    result = race(
        spender(0.0), spender(0.2), barrier_at=(Wallet, "read"), barrier_when="after"
    )
    result.raise_unexpected()
    assert seen == [5, 5], seen
    assert state["balance"] == -5, "the overdraft the control test exists to show"


def test_race_refuses_to_report_a_pair_that_never_overlapped():
    """A side that returns without passing the seam must fail the RACE, not the test.

    This is the silent mode that cost a debugging cycle: the pair ran sequentially, so
    the loser saw the winner's committed state and the test failed on its product
    assertion — a 429 beside the expected 201, reading exactly like a wallet bug. The
    harness knows the barrier never closed and must say so itself.
    """

    class Seam:
        @staticmethod
        def read():
            return "read"

    def visits_the_seam():
        return Seam.read()

    def skips_it():
        return "never touched the seam"

    with pytest.raises(AssertionError, match="never met at the barrier"):
        race(visits_the_seam, skips_it, barrier_at=(Seam, "read"), timeout=1.0)


def test_race_does_not_hide_a_thread_that_never_arrives():
    """A side that dies before the barrier must not hang the other for `timeout`."""

    def dies():
        raise RuntimeError("dead on arrival")

    def waits(sync):
        sync()
        return "released"

    started = time.monotonic()
    result = race(dies, waits, timeout=5.0)
    assert time.monotonic() - started < 4.0, "the survivor waited out the full timeout"
    assert isinstance(result.exc_a, RuntimeError)
    assert result.b == "released"


def test_committed_user_is_visible_to_other_connections_and_purged_after():
    """The lifecycle every race test depends on: committed, then gone.

    A user built through the `db` fixture is invisible across connections, which is
    the first thing to go wrong when someone writes a race test from habit.
    """
    with committed_user() as user:
        user_id = user.id
        with second_session() as other:
            found = other.execute(
                text("SELECT count(*) FROM users WHERE id = :uid"), {"uid": str(user_id)}
            ).scalar()
            assert found == 1

    with second_session() as after:
        assert (
            after.execute(
                text("SELECT count(*) FROM users WHERE id = :uid"), {"uid": str(user_id)}
            ).scalar()
            == 0
        )


