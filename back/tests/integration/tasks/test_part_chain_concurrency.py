"""One continuation dispatch run several times at once sends its part once.

QA S2: the same dispatched task run 3x concurrently sent part 2
three times on the scheduled path, and 4 sends for 2 parts on the direct path —
the entry UPDATE changed none of its own conditions, so every run of one
generation passed it, and ``record_part`` failed the losers only after their
send. ``chain.entry_verdict`` now takes the generation (``g`` → ``-g``) in that
UPDATE, so exactly one run wins.

Real concurrency needs real transactions: this module's ``db`` commits for real
on the per-run test database, every ``SessionLocal`` the tasks open is its own
connection, and what the test created is deleted afterwards. The fake platform
call holds the winner inside its send until the other runs have returned, so a
loser that got past the entry would send too.
"""

from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.tasks.publisher.continuation import TASK_NAME

from tests.integration.tasks._chain_support import (  # noqa: F401  (fixture import)
    direct_row,
    fresh,
    make_due,
    plain_snapshot,
    run_direct,
    run_dispatched,
    run_scheduled,
    scheduled_row,
    thread_post,
    tick,
    x,
)

pytestmark = pytest.mark.db

RUNS = 3

#: The user's rows whose foreign key does not cascade from ``users``, children
#: first; the rest go with the user.
_CLEANUP = (
    "DELETE FROM post_segments WHERE user_id = :u",
    "DELETE FROM posts WHERE user_id = :u",
    "DELETE FROM social_connections WHERE user_id = :u",
    "DELETE FROM users WHERE id = :u",
)


@pytest.fixture()
def db(db_connection):
    """A session that commits for real, and every task session its own
    connection (the rollback fixture shares one connection, where row and
    advisory locks never block)."""
    import app.database as database

    factory = sessionmaker(bind=database.engine, autoflush=False)
    database.SessionLocal._set(factory)  # the conftest's proxy; reset after the test
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        users = [
            row[0] for row in session.execute(
                text("SELECT id FROM users WHERE created_at > now() - interval '10 minutes' AND email LIKE :e"),
                {"e": f"%{_MARK}%"},
            )
        ]
        for user_id in users:
            for statement in _CLEANUP:
                session.execute(text(statement), {"u": user_id})
        # A tick's heartbeat commits too; left behind, it adds to
        # the runs the next module's heartbeat test counts.
        session.execute(
            text("DELETE FROM task_heartbeats WHERE task_name = :n"),
            {"n": TASK_NAME},
        )
        session.commit()
        session.close()


_MARK = "chain-concurrency"


@pytest.fixture()
def gated(x, monkeypatch):
    """The X send of every part after the first holds until ``release`` is
    set — the window in which the other runs of the dispatch enter."""
    release = threading.Event()

    async def fake_publish_to_x(**kwargs):
        x.calls.append(kwargs)
        n = len(x.calls)
        if n > 1:
            release.wait(10)
        return {"tweet_id": f"t{n}", "permalink": f"https://x.com/owner/status/t{n}"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    return release


def _run_concurrently(x, payload, release) -> list[str]:
    """``RUNS`` threads run the one dispatch; the held send is released once
    every other run has returned (or after a bound, so the bug fails, never
    hangs)."""
    results: list[dict] = []
    lock = threading.Lock()

    def go():
        result = run_dispatched(x, *payload)
        with lock:
            results.append(result)

    threads = [threading.Thread(target=go) for _ in range(RUNS)]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 10
    while len(results) < RUNS - 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    release.set()
    for thread in threads:
        thread.join(30)
    return sorted(result["status"] for result in results)


def _user(db, x):
    x.user.email = f"{_MARK}-{x.user.id}@test.postory"
    db.commit()


def test_a_scheduled_dispatch_run_three_times_at_once_sends_part_two_once(db, x, gated):
    _user(db, x)
    post = thread_post(db, x, delays=(60, None), comment=None)
    row = scheduled_row(db, x, post)
    assert run_scheduled(row)["status"] == "waiting"
    make_due(db, row)
    assert tick()["dispatched"] == 1

    statuses = _run_concurrently(x, x.dispatched[0], gated)

    assert statuses == ["published", "stale", "stale"]
    assert [c["text"] for c in x.calls] == ["part 1", "part 2", "part 3"]
    row = fresh(db, row)
    assert row.status == "published" and row.platform_post_ids == ["t1", "t2", "t3"]
    assert row.next_part_at is None and row.continuation_attempts == 0


def test_a_direct_dispatch_run_three_times_at_once_sends_part_two_once(db, x, gated):
    _user(db, x)
    post = thread_post(db, x, delays=(60,), comment=None)
    row = direct_row(db, x, post, plain_snapshot("part 1", "part 2", delays=[None, 60]))
    assert run_direct(x, post, row)["status"] == "waiting"
    make_due(db, row)
    assert tick()["dispatched"] == 1

    statuses = _run_concurrently(x, x.dispatched[0], gated)

    assert statuses == ["completed", "stale", "stale"]
    assert [c["text"] for c in x.calls] == ["part 1", "part 2"]
    row = fresh(db, row)
    assert row.status == "success" and row.platform_post_ids == ["t1", "t2"]
    assert row.next_part_at is None and row.continuation_attempts == 0
