"""An X connect's page-0 UserUnavailable is walked once more before it lands.

Prod: X answered public accounts with posts ``UserUnavailable`` 1 s and
11 s after the OAuth connect; the same accounts walked fine minutes later. The
connect run waits and re-walks once, keeping the connection ``processing``; a
second ``UserUnavailable`` lands today's outcome, X's own truth (suspended,
never posted) lands at once, and no other trigger retries.
"""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services import x_connector_detail
from app.models.x_import import XImportRun
from app.services.x_data import connect, execute
from app.services.x_data.pages import WalkResult
from tests.support.x_data_walk import ctx, page, posts_only, refresh_run  # noqa: F401

_UNAVAILABLE = WalkResult(status="failed", stop_reason="user_unavailable")


def _walks(monkeypatch, *scripts, connection=None):
    """One script per posts walk, in order; records the connection's state at each."""
    calls: list[dict] = []
    script_iter = iter(scripts)

    def fake_iter(stream, user_id, *, cursor=None, max_requests=200, client=None, **_kw):
        script = next(script_iter)
        state = (connection.processing_status, connection.processing_stage) if connection else None
        calls.append({"stream": stream, "state": state})

        async def gen():
            for item in script:
                yield item

        return gen()

    monkeypatch.setattr(execute.pages, "iter_timeline_pages", fake_iter)
    return calls


def _waits(monkeypatch):
    slept: list[float] = []

    async def sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(connect.asyncio, "sleep", sleep)
    return slept


def _fresh(db, connection, tweet_count):
    """The token exchange's /2/users read, seconds before the run: no re-read."""
    connection.tweet_count = tweet_count
    connection.profile_refreshed_at = datetime.now(timezone.utc)
    db.commit()


def _no_profile_read(monkeypatch):
    async def fetch(*a, **k):
        raise AssertionError("the token exchange's read is fresh")

    monkeypatch.setattr(x_connector_detail, "fetch_x_profile", fetch)


_OK = [page(0, ["p1", "p2"], None), WalkResult(pages=1, stop_reason="no_cursor")]


async def test_transient_unavailable_is_retried_and_completes(db, monkeypatch, ctx, posts_only):
    _user, connection = ctx
    _fresh(db, connection, 908)
    _no_profile_read(monkeypatch)
    slept = _waits(monkeypatch)
    calls = _walks(monkeypatch, [_UNAVAILABLE], _OK, connection=connection)
    run = await execute.run_connect_ingestion(db, connection)
    db.refresh(run)
    db.refresh(connection)
    assert slept == [connect.UNAVAILABLE_RETRY_DELAY_S] and len(calls) == 2
    # Still loading while it waited: never the failure card.
    assert calls[1]["state"] == ("processing", "fetching_posts")
    assert run.status == "completed" and run.error_code is None
    assert run.new_posts == 2 and run.credits_charged == Decimal(0)
    assert run.result_json["posts"]["notes"] == [connect.RETRIED_UNAVAILABLE]
    assert connection.processing_status == "completed"
    assert connection.processing_error is None and connection.processing_error_code is None


async def test_lasting_unavailable_lands_todays_failure(db, monkeypatch, ctx):
    _user, connection = ctx
    _fresh(db, connection, 2)
    _no_profile_read(monkeypatch)
    slept = _waits(monkeypatch)
    calls = _walks(monkeypatch, [_UNAVAILABLE], [_UNAVAILABLE])
    run = await execute.run_connect_ingestion(db, connection)
    db.refresh(run)
    db.refresh(connection)
    assert len(slept) == 1 and len(calls) == 2, "one retry, no loop"
    assert run.status == "failed" and run.error_code == "user_unavailable"
    assert run.error_message == execute._UNAVAILABLE[0]
    assert run.credits_charged == Decimal(0)
    assert connection.processing_status == "error"
    assert connection.processing_error_code == "connect_user_unavailable"


async def test_suspended_lands_at_once(db, monkeypatch, ctx):
    from app.services.x_connector_auth import XAccountSuspended

    _user, connection = ctx
    connection.tweet_count = 0
    connection.profile_refreshed_at = datetime(2026, 9, 6, tzinfo=timezone.utc)  # stale: re-read
    db.commit()

    async def suspended(*a, **k):
        raise XAccountSuspended("user-suspended")

    monkeypatch.setattr(x_connector_detail, "fetch_x_profile", suspended)
    slept = _waits(monkeypatch)
    calls = _walks(monkeypatch, [_UNAVAILABLE])
    run = await execute.run_connect_ingestion(db, connection)
    db.refresh(run)
    db.refresh(connection)
    assert slept == [] and len(calls) == 1
    assert run.status == "failed" and run.error_code == "account_suspended"
    assert connection.processing_error_code == "connect_account_suspended"


async def test_never_posted_lands_empty_at_once(db, monkeypatch, ctx):
    _user, connection = ctx
    _fresh(db, connection, 0)
    _no_profile_read(monkeypatch)
    slept = _waits(monkeypatch)
    calls = _walks(monkeypatch, [_UNAVAILABLE])
    run = await execute.run_connect_ingestion(db, connection)
    db.refresh(run)
    db.refresh(connection)
    assert slept == [] and len(calls) == 1
    assert run.status == "completed" and connection.processing_status == "completed"


@pytest.mark.parametrize("trigger", [None, "admin", "chat"])
async def test_other_triggers_are_not_retried(db, monkeypatch, ctx, trigger):
    user, connection = ctx
    _fresh(db, connection, 908)
    _no_profile_read(monkeypatch)
    slept = _waits(monkeypatch)
    calls = _walks(monkeypatch, [_UNAVAILABLE])
    kw = {"trigger": trigger} if trigger else {}
    run = refresh_run(db, connection, user, **kw)
    await execute.run_x_data_run(db, run.id)
    db.refresh(run)
    assert slept == [] and len(calls) == 1
    assert run.status == "failed" and run.error_code == "user_unavailable"


async def test_a_cancel_during_the_wait_lands_cancelled(db, monkeypatch, ctx):
    _user, connection = ctx
    _fresh(db, connection, 908)
    _no_profile_read(monkeypatch)
    calls = _walks(monkeypatch, [_UNAVAILABLE], _OK)

    async def cancel_while_waiting(seconds):
        db.query(XImportRun).filter(
            XImportRun.social_connection_id == connection.id
        ).update({"cancel_requested": True})
        db.commit()

    monkeypatch.setattr(connect.asyncio, "sleep", cancel_while_waiting)
    run = await execute.run_connect_ingestion(db, connection)
    db.refresh(run)
    assert len(calls) == 1
    assert run.status == "cancelled" and run.credits_charged == Decimal(0)

