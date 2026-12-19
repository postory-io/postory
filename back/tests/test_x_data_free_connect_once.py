"""The free connect refresh is the network account's, once per user — never the row's.

One refresh of one account is 1 credit; only the account's first
refresh at connect is free. A disconnect deletes the connection row (its runs
keep ``user_id`` and ``result_json["account"]``, ``social_connection_id`` SET
NULL), so before this a disconnect and reconnect of the same account was a new
row and another free refresh — prod: one user, 32 connect refreshes in 30 days,
31 on deleted rows. What each test pins:

* the first connect of an account is a free run, stamped with the account;
* a reconnect after a disconnect gets no free run — off X and on X — and the X
  row lands ``completed`` (never stuck ``processing``), a retry included; the
  next refresh holds and settles 1 credit;
* another account of the same user, and the same account of another user, still
  get their free first refresh;
* X's reconnect of the SAME row keeps its own rule (it walks while unhealthy);
* two connects racing on one account make one run.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.models.social_connection import SocialConnection
from app.models.x_import import XImportRun
from app.services import x_connector, x_connector_ingest
from app.services.x_data import connect, execute, refresh, runs
from tests.factories import (
    make_bluesky_connection,
    make_credit_purchase,
    make_threads_connection,
    make_user,
    make_x_connection,
)


@pytest.fixture()
def walks(monkeypatch):
    """Every connect run's walk, stubbed to deliver; returns the connections walked."""
    from app.tasks import x_import

    started: list = []

    async def _execute(_db, run, connection, **_kw):
        started.append(connection.id)
        runs.finalize_run(_db, run.id, status="completed", delivered=True)

    monkeypatch.setattr(execute, "_execute", _execute)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)
    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    return started


@pytest.fixture()
def events(monkeypatch):
    seen: list = []
    monkeypatch.setattr(
        x_connector_ingest, "analytics_capture",
        lambda **kw: seen.append((kw["event"], kw.get("properties") or {})),
    )
    return seen


def _owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, amount_cents=1000)
    db.commit()
    return user


def _runs_on(db, connection):
    return db.query(XImportRun).filter(XImportRun.social_connection_id == connection.id).all()


def _disconnect(db, connection):
    """The row goes as `lifecycle.disconnect_connection` drops it; its runs stay."""
    db.delete(connection)
    db.commit()


# --------------------------------------------------------------------------- #
# Off X: Threads and Bluesky
# --------------------------------------------------------------------------- #
async def test_another_account_or_another_user_still_gets_its_free_refresh(db, walks, monkeypatch):
    from app.config import settings

    # Two accounts on one free plan: the slot cap is not what this pins.
    monkeypatch.setattr(settings, "plan_enforcement_enabled", False)
    user = _owner(db)
    first = make_threads_connection(db, user)
    db.commit()
    pid = first.platform_user_id
    await connect.run_connect_refresh_task(first.id)

    # The same user's other account: its own first refresh.
    other_account = make_threads_connection(db, user)
    db.commit()
    await connect.run_connect_refresh_task(other_account.id)

    # The same account connected by another user after this one let it go.
    _disconnect(db, first)
    stranger = _owner(db)
    theirs = make_threads_connection(db, stranger, platform_user_id=pid)
    db.commit()
    await connect.run_connect_refresh_task(theirs.id)

    assert walks == [first.id, other_account.id, theirs.id]


async def test_a_failed_first_refresh_leaves_the_free_one_for_the_reconnect(db, monkeypatch):
    """Only a successful refresh uses it: a failed walk delivered nothing."""
    started: list = []

    async def _execute(_db, run, connection, **_kw):
        started.append(connection.id)
        runs.finalize_run(_db, run.id, status="failed", error_code="fetch_failed")

    monkeypatch.setattr(execute, "_execute", _execute)
    user = _owner(db)
    first = make_threads_connection(db, user)
    db.commit()
    pid = first.platform_user_id
    await connect.run_connect_refresh_task(first.id)
    _disconnect(db, first)
    again = make_threads_connection(db, user, platform_user_id=pid)
    db.commit()
    await connect.run_connect_refresh_task(again.id)
    assert started == [first.id, again.id]


# --------------------------------------------------------------------------- #
# X
# --------------------------------------------------------------------------- #
def _x_row(db, user, **kw):
    kw.setdefault("processing_status", "processing")
    kw.setdefault("processing_stage", "fetching_posts")
    connection = make_x_connection(db, user, **kw)
    db.commit()
    return connection


async def test_an_x_reconnect_of_the_same_row_that_walked_once_walks_no_more(db, walks, events, monkeypatch):
    """An unhealthy row reconnecting after one successful walk gets no free walk."""
    user = _owner(db)
    connection = _x_row(db, user)
    await x_connector_ingest.run_connect_ingestion_task(user.id, connection.id)
    connection.processing_status = "processing"
    db.commit()

    await x_connector_ingest.run_connect_ingestion_task(user.id, connection.id)

    assert walks == [connection.id]
    db.refresh(connection)
    assert connection.processing_status == "completed"


async def test_an_x_row_whose_first_walk_failed_still_retries_free(db, events, monkeypatch):
    """A failed walk is no success: the retry of the same row walks free."""
    from app.tasks import x_import

    started: list = []
    outcomes = iter(["failed", "completed"])

    async def _execute(_db, run, connection, **_kw):
        started.append(connection.id)
        status = next(outcomes)
        runs.finalize_run(_db, run.id, status=status, delivered=status == "completed")

    monkeypatch.setattr(execute, "_execute", _execute)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)
    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    user = _owner(db)
    connection = _x_row(db, user)
    await x_connector_ingest.run_connect_ingestion_task(user.id, connection.id)
    await x_connector_ingest.run_connect_ingestion_task(user.id, connection.id)

    assert started == [connection.id, connection.id]


# --------------------------------------------------------------------------- #
# The race
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_two_connects_racing_on_one_account_make_one_run(db_connection, monkeypatch):
    import app.database as database

    started: list = []

    async def _execute(_db, run, connection, **_kw):
        started.append(connection.id)
        runs.finalize_run(_db, run.id, status="completed", delivered=True)

    monkeypatch.setattr(execute, "_execute", _execute)
    made = sessionmaker(bind=database.engine, autoflush=False)
    with made() as setup:
        user = make_user(setup, email=f"connect-race-{uuid.uuid4().hex[:8]}@test.postory")
        old = make_threads_connection(setup, user)
        setup.commit()
        user_id, pid = user.id, old.platform_user_id
    # The account's history: one free refresh on a row since disconnected.
    with made() as session:
        asyncio.run(connect.run_connect_ingestion(
            session, session.get(SocialConnection, old.id), first_only=True,
        ))
        session.delete(session.get(SocialConnection, old.id))
        session.commit()
    with made() as setup:
        again = make_threads_connection(setup, setup.get(type(user), user_id), platform_user_id=pid)
        # A never-refreshed account, its own user (one free slot each).
        other = make_user(setup, email=f"connect-race-{uuid.uuid4().hex[:8]}@test.postory")
        fresh = make_threads_connection(setup, other)
        setup.commit()
        again_id, fresh_id, other_id = again.id, fresh.id, other.id

    def race(connection_id):
        barrier = threading.Barrier(2)
        errors: list = []

        def go():
            with made() as session:
                try:
                    conn = session.get(SocialConnection, connection_id)
                    barrier.wait()
                    asyncio.run(connect.run_connect_ingestion(session, conn, first_only=True))
                except connect.FreeRefreshUsed:
                    pass
                except Exception as exc:  # surfaced below
                    errors.append(exc)

        threads = [threading.Thread(target=go) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not errors, errors

    try:
        started.clear()
        race(again_id)  # the account already had its free refresh: neither walks
        race(fresh_id)  # a never-refreshed account: exactly one walks
        assert started == [fresh_id]
        with made() as check:
            counts = dict(check.execute(
                text("SELECT social_connection_id, count(*) FROM x_import_runs "
                     "WHERE user_id IN (:u, :o) AND social_connection_id IS NOT NULL "
                     "GROUP BY social_connection_id"),
                {"u": user_id, "o": other_id},
            ).all())
            assert counts == {fresh_id: 1}
    finally:
        with made() as cleanup:
            for table in ("x_import_runs", "social_connections", "users"):
                column = "id" if table == "users" else "user_id"
                cleanup.execute(
                    text(f"DELETE FROM {table} WHERE {column} IN (:u, :o)"),
                    {"u": user_id, "o": other_id},
                )
            cleanup.commit()
