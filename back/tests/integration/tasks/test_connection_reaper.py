"""Stale-connection-analysis reaper: orphaned "processing" rows become retryable.

Connect-time analyses run as in-process FastAPI BackgroundTasks, so a redeploy
kills them with the row stuck on "processing" and no error anywhere (a
redeploy incident). These cover the beat sweep, the
per-user read-repair filter, and the graceful-cancellation write.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import BackgroundTasks

from app.models.social_connection import SocialConnection
from app.services.connection_analysis_reaper import (
    STALE_ANALYSIS_ERROR,
    mark_analysis_interrupted,
    mark_stale_connection_analyses,
)
from app.services.connectors import await_with_heartbeat, retry_threads_analysis
from app.tasks.connection_reaper import reap_stale_connection_analyses
from tests.factories import make_threads_connection, make_user


def _age(db, conn, minutes: int) -> None:
    # Explicit value wins over the column's onupdate=func.now().
    db.query(SocialConnection).filter(SocialConnection.id == conn.id).update(
        {"updated_at": datetime.now(timezone.utc) - timedelta(minutes=minutes)},
        synchronize_session=False,
    )
    db.commit()


def _reload(db, conn_id) -> SocialConnection:
    db.expire_all()
    return db.query(SocialConnection).filter(SocialConnection.id == conn_id).one()


def test_reaper_flips_only_stale_processing_rows(db, user):
    stale = make_threads_connection(
        db, user, processing_status="processing", processing_stage="analyzing_style"
    )
    fresh = make_threads_connection(
        db, user, processing_status="processing", processing_stage="fetching_posts"
    )
    done = make_threads_connection(db, user, processing_status="completed")
    _age(db, stale, 60)
    _age(db, done, 60)

    assert reap_stale_connection_analyses() == 1

    stale = _reload(db, stale.id)
    assert stale.processing_status == "error"
    assert stale.processing_stage is None
    assert stale.processing_error == STALE_ANALYSIS_ERROR
    assert stale.processing_error_code == "analysis_interrupted"
    assert _reload(db, fresh.id).processing_status == "processing"
    assert _reload(db, done.id).processing_status == "completed"


def test_read_repair_scopes_to_the_given_user(db, user):
    other = make_user(db)
    mine = make_threads_connection(
        db, user, processing_status="processing", processing_stage="building_voice"
    )
    theirs = make_threads_connection(
        db, other, processing_status="processing", processing_stage="building_voice"
    )
    _age(db, mine, 60)
    _age(db, theirs, 60)

    assert mark_stale_connection_analyses(db, user_id=user.id) == 1

    assert _reload(db, mine.id).processing_status == "error"
    assert _reload(db, theirs.id).processing_status == "processing"


def test_mark_analysis_interrupted_is_a_noop_off_processing(db, user):
    running = make_threads_connection(
        db, user, processing_status="processing", processing_stage="analyzing_style"
    )
    completed = make_threads_connection(db, user, processing_status="completed")
    # The helper opens with db.rollback() (it runs mid-cancellation, with the
    # session in an unknown state); the rows must be durable first, as they are
    # in production where connect committed them.
    db.commit()

    mark_analysis_interrupted(db, running.id)
    mark_analysis_interrupted(db, completed.id)

    flipped = _reload(db, running.id)
    assert flipped.processing_status == "error"
    assert flipped.processing_error == STALE_ANALYSIS_ERROR
    assert flipped.processing_error_code == "analysis_interrupted"
    assert _reload(db, completed.id).processing_status == "completed"


async def test_retry_refuses_second_run_while_analysis_is_alive(db, user):
    """A fresh heartbeat means the run is live: retry must not spawn a twin."""
    conn = make_threads_connection(
        db, user, processing_status="processing", processing_stage="fetching_posts"
    )
    bg = BackgroundTasks()

    out = await retry_threads_analysis(db, user.id, conn.id, bg)

    assert out.id == conn.id
    assert bg.tasks == []
    assert _reload(db, conn.id).processing_status == "processing"


async def test_retry_restarts_a_run_that_stopped_heartbeating(db, user):
    conn = make_threads_connection(
        db, user, processing_status="processing", processing_stage="analyzing_style"
    )
    _age(db, conn, 10)
    bg = BackgroundTasks()

    out = await retry_threads_analysis(db, user.id, conn.id, bg)

    assert out.processing_status == "processing"
    assert out.processing_stage == "fetching_posts"
    # The analysis, then the connect refresh — free only while the account has
    # never had a successful refresh, a rule the task holds on every path.
    assert [t.func.__name__ for t in bg.tasks] == [
        "run_threads_background_analysis", "run_connect_refresh_task",
    ]
    assert bg.tasks[1].args == (conn.id,) and bg.tasks[1].kwargs == {}


async def test_await_with_heartbeat_bumps_updated_at_and_returns_result(db, user):
    conn = make_threads_connection(db, user, processing_status="processing")
    _age(db, conn, 10)
    conn = _reload(db, conn.id)
    aged = conn.updated_at

    async def _slow_fetch():
        await asyncio.sleep(0.05)
        return "corpus"

    result = await await_with_heartbeat(db, conn, _slow_fetch(), interval=0.01)

    assert result == "corpus"
    assert _reload(db, conn.id).updated_at > aged


async def test_await_with_heartbeat_propagates_fetch_failures(db, user):
    conn = make_threads_connection(db, user, processing_status="processing")

    async def _dead_fetch():
        raise RuntimeError("provider down")

    with pytest.raises(RuntimeError, match="provider down"):
        await await_with_heartbeat(db, conn, _dead_fetch(), interval=0.01)
