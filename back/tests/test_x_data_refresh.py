"""One channel refresh: 1 credit, the hour's cache, one run.

What each test pins:

* a refresh holds 1 credit and settles it only when the posts AND the profile
  landed; a failed walk costs 0;
* within the hour every reader gets the last refresh back free, with no row;
* a live run is joined, never doubled — also when two requests race;
* a refresh by someone else than the owner costs 0; LinkedIn is refused at 0; an
  owner with no credits is refused before any row exists;
* the connect-time refresh is free, and off X only as the account's first
  successful refresh — connect, reconnect and retry alike;
* the analytics change % treats a refresh's window as held history.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app import edition
from app.models.x_import import XImportedPost, XImportRun
from app.services import connection_processing_issue as pi
from app.services.x_data import execute, history_coverage, refresh, refresh_profile, runs
from app.services.x_data.walk import StreamOutcome
from tests.factories import (
    auth_headers,
    make_credit_purchase,
    make_linkedin_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)

NOW = datetime.now(timezone.utc)


@pytest.fixture()
def no_enqueue(monkeypatch):
    from app.tasks import x_import

    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)


def _owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, amount_cents=1000)
    return user


def _runs(db, connection):
    return db.query(XImportRun).filter(XImportRun.social_connection_id == connection.id).all()


def _landed(db, connection, *, minutes_ago: int, kind="refresh", status="completed", result=None):
    started = NOW - timedelta(minutes=minutes_ago)
    run = XImportRun(
        id=uuid.uuid4(), user_id=connection.user_id, social_connection_id=connection.id,
        kind=kind, trigger="user", status=status, progress_pct=100,
        requested_posts=0, requested_replies=0, requested_received_replies=0,
        credit_budget=Decimal(1), credits_charged=Decimal(1),
        created_at=started, started_at=started, completed_at=started + timedelta(minutes=1),
        result_json=result or {"streams": ["posts"]},
    )
    db.add(run)
    db.commit()
    return run


# --------------------------------------------------------------------------- #
# The route and the service
# --------------------------------------------------------------------------- #
def test_within_the_hour_the_chat_and_ai_apps_get_the_last_refresh_free(client, db, no_enqueue):
    user = _owner(db)
    connection = make_x_connection(db, user)
    last = _landed(db, connection, minutes_ago=20)
    result = refresh.start_refresh(db, connection, trigger="mcp", user=user)
    assert result.cached is True and result.credits_charged == 0 and result.run.id == last.id
    payload = result.payload()
    refreshed = datetime.fromisoformat(payload["refreshed_at"])
    assert refreshed.tzinfo is not None
    assert datetime.fromisoformat(payload["next_free_at"]) == refreshed + refresh.CACHE_TTL
    assert len(_runs(db, connection)) == 1
    summary = client.get(f"/api/accounts/{connection.id}/data", headers=auth_headers(user)).json()
    assert datetime.fromisoformat(summary["refreshed_at"]) == refreshed


def test_a_replayed_key_of_a_settled_run_reports_what_it_settled_at(db, no_enqueue):
    user = _owner(db)
    connection = make_x_connection(db, user)
    key = uuid.uuid4()
    landed = _landed(db, connection, minutes_ago=90)
    landed.idempotency_key = key
    db.commit()
    result = refresh.start_refresh(db, connection, trigger="user", user=user, idempotency_key=key)
    assert result.run.id == landed.id and result.joined is False
    assert result.credits_charged == 1
    assert len(_runs(db, connection)) == 1


def test_a_failed_refresh_is_no_cache(db, no_enqueue):
    user = _owner(db)
    connection = make_x_connection(db, user)
    _landed(db, connection, minutes_ago=5, status="failed")
    result = refresh.start_refresh(db, connection, trigger="user", user=user)
    assert result.cached is False and result.run.status == "pending"


def test_a_live_run_is_joined_for_nothing(db, no_enqueue):
    user = _owner(db)
    connection = make_x_connection(db, user)
    first = refresh.start_refresh(db, connection, trigger="user", user=user)
    second = refresh.start_refresh(db, connection, trigger="chat", user=user)
    assert second.joined is True and second.credits_charged == 0
    assert second.run.id == first.run.id
    assert len(_runs(db, connection)) == 1


def test_a_refresh_by_someone_else_than_the_owner_is_billed_to_no_one(db, no_enqueue):
    owner = _owner(db)
    other = make_user(db)
    connection = make_x_connection(db, owner)
    result = refresh.start_refresh(db, connection, trigger="user", user=other)
    assert result.run.trigger == "admin"
    assert result.run.credit_budget == 0 and result.credits_charged == 0


def test_linkedin_is_refused_and_never_charged(client, db, no_enqueue):
    user = _owner(db)
    connection = make_linkedin_connection(db, user)
    response = client.post(
        f"/api/accounts/{connection.id}/data/refresh", json={}, headers=auth_headers(user),
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "refresh_not_supported"
    assert _runs(db, connection) == []


def test_the_connect_refresh_is_free(db, no_enqueue):
    user = make_user(db)
    connection = make_x_connection(db, user)
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", trigger="connect", enqueue=False,
    )
    assert run.credit_budget == 0


@pytest.mark.parametrize(
    ("landed_minutes_ago", "status", "runs_free"),
    [
        (None, None, True),          # never refreshed: the first one is free
        (120, "completed", False),   # past the hour: no second free refresh
        (20, "completed", False),    # within the hour: the cache
        (120, "failed", True),       # a failed refresh delivered nothing: still the first
    ],
)
async def test_a_connect_reconnect_or_retry_gets_the_free_refresh_only_as_the_first(
    db, monkeypatch, landed_minutes_ago, status, runs_free,
):
    from app.services.x_data import connect

    started = []

    async def _execute(_db, run, connection, **_kw):
        started.append(connection.id)
        runs.finalize_run(_db, run.id, status="completed", delivered=True)

    monkeypatch.setattr(execute, "_execute", _execute)
    connection = make_threads_connection(db, make_user(db))
    if landed_minutes_ago is not None:
        _landed(db, connection, minutes_ago=landed_minutes_ago, status=status)

    await connect.run_connect_refresh_task(connection.id)

    assert started == ([connection.id] if runs_free else [])


def test_a_retired_kind_cannot_be_created(db, no_enqueue):
    user = _owner(db)
    connection = make_x_connection(db, user)
    with pytest.raises(runs.RetiredRunKind):
        runs.create_run(db, connection=connection, actor=user, kind="import")


# --------------------------------------------------------------------------- #
# Landing: 1 when delivered, 0 otherwise
# --------------------------------------------------------------------------- #
def _stub_walk(monkeypatch, outcome=None, error=None):
    async def walk(db, run, connection, stream, **kw):
        if error is not None:
            raise error
        return outcome

    async def profile(db, connection, posts):
        return refresh_profile.FRESH

    monkeypatch.setattr(execute, "_walk_stream", walk)
    monkeypatch.setattr(execute.refresh_profile, "read_profile", profile)


def _execute(db, run):
    import asyncio

    asyncio.run(execute.run_x_data_run(db, run.id))
    db.refresh(run)
    return run


def test_a_delivered_refresh_keeps_the_follower_count_it_recorded(db, no_enqueue, monkeypatch):
    user = _owner(db)
    connection = make_x_connection(db, user)
    connection.followers_count = 1234
    db.commit()
    _stub_walk(monkeypatch, StreamOutcome("posts", pages=2, seen=30, details={"profile": True}))
    run = refresh.start_refresh(db, connection, trigger="user", user=user).run
    run = _execute(db, run)
    assert run.result_json["followers"] == 1234


def test_a_failed_refresh_costs_nothing(db, no_enqueue, monkeypatch):
    user = _owner(db)
    connection = make_x_connection(db, user)
    _stub_walk(monkeypatch, error=RuntimeError("provider down"))
    run = refresh.start_refresh(db, connection, trigger="user", user=user).run
    run = _execute(db, run)
    assert run.status == "failed" and run.credits_charged == 0


def test_a_failed_profile_costs_nothing(db, no_enqueue, monkeypatch):
    user = _owner(db)
    connection = make_threads_connection(db, user)
    _stub_walk(monkeypatch, StreamOutcome("posts", pages=1, seen=5))

    async def failed(db, connection, posts):
        return refresh_profile.FAILED

    monkeypatch.setattr(execute.refresh_profile, "read_profile", failed)
    monkeypatch.setattr(execute.received_stream, "walk_received", _no_comments)
    run = refresh.start_refresh(db, connection, trigger="user", user=user).run
    run = _execute(db, run)
    # Undelivered is `failed`, never a `partial` success.
    assert (run.status, run.error_code) == ("failed", "fetch_failed")
    assert run.credits_charged == 0


async def _no_comments(*a, **k):
    return StreamOutcome("received_replies", pages=1)


# --------------------------------------------------------------------------- #
# The card's "could not fetch" warning
# --------------------------------------------------------------------------- #
def _refresh_with(db, monkeypatch, connection, user, comments, posts=None):
    """One delivered refresh whose comments walk lands as ``comments``."""
    _stub_walk(monkeypatch, posts or StreamOutcome("posts", pages=1, seen=5, details={"profile": True}))

    async def walk(*a, **k):
        return comments

    monkeypatch.setattr(execute.received_stream, "walk_received", walk)
    run = refresh.start_refresh(db, connection, trigger="user", user=user, reuse_fresh=False).run
    run = _execute(db, run)
    db.refresh(connection)
    return run


def _comments(**fields):
    return StreamOutcome("received_replies", attempted=True, **fields)


@pytest.mark.parametrize("make_connection", [make_x_connection, make_threads_connection])
def test_a_clean_refresh_clears_the_warning_a_failed_comments_walk_left(
    db, no_enqueue, monkeypatch, make_connection,
):
    user = _owner(db)
    connection = make_connection(db, user)
    run = _refresh_with(db, monkeypatch, connection, user, _comments(status="failed", stop_reason="http_503"))
    assert run.status == "partial"
    assert connection.processing_error_code == pi.CONNECT_STREAMS_FAILED
    run = _refresh_with(db, monkeypatch, connection, user, _comments(pages=1, stop_reason="caught_up"))
    assert run.status == "completed"
    assert (connection.processing_error_code, connection.processing_error) == (None, None)


@pytest.mark.parametrize("comments", [
    _comments(status="partial", pages=1),
    _comments(stop_reason="reply_permission_missing"),
    _comments(stop_reason="caught_up", details={"walks": {"1": "reply_permission_missing"}}),
])
def test_a_refresh_that_did_not_read_the_comments_keeps_the_warning(db, no_enqueue, monkeypatch, comments):
    user = _owner(db)
    connection = make_threads_connection(db, user)
    pi.set_issue(connection, pi.Issue(pi.CONNECT_STREAMS_FAILED, "Could not fetch comments."))
    db.commit()
    assert _refresh_with(db, monkeypatch, connection, user, comments).credits_charged == (1 if edition.CLOUD else 0)
    assert connection.processing_error_code == pi.CONNECT_STREAMS_FAILED


def test_a_refresh_the_provider_wall_stopped_keeps_the_warning(db, no_enqueue, monkeypatch):
    user = _owner(db)
    connection = make_x_connection(db, user)
    pi.set_issue(connection, pi.Issue(pi.CONNECT_STREAMS_FAILED, "Could not fetch comments."))
    db.commit()
    walled = StreamOutcome(
        "posts", pages=10, seen=90, status="partial", stop_reason="at_capacity", details={"profile": True},
    )
    _refresh_with(db, monkeypatch, connection, user, _comments(pages=1), posts=walled)
    assert connection.processing_error_code == pi.CONNECT_STREAMS_FAILED


def test_a_clean_refresh_leaves_another_warning_alone(db, no_enqueue, monkeypatch):
    user = _owner(db)
    connection = make_threads_connection(db, user)
    pi.set_issue(connection, pi.Issue(pi.THREADS_FOLLOWERS_STALE, "The follower count may be old."))
    db.commit()
    assert _refresh_with(db, monkeypatch, connection, user, _comments(pages=1)).status == "completed"
    assert connection.processing_error_code == pi.THREADS_FOLLOWERS_STALE


# --------------------------------------------------------------------------- #
# Coverage
# --------------------------------------------------------------------------- #
def test_a_refresh_window_is_held_history(db):
    user = make_user(db)
    connection = make_x_connection(db, user, tweet_count=None)
    for n in range(3):
        db.add(XImportedPost(
            user_id=user.id, social_connection_id=connection.id, platform_post_id=str(1000 + n),
            text="a post", posted_at=NOW - timedelta(days=n + 1), media_type="TEXT",
        ))
    db.commit()
    assert history_coverage.held_since(db, connection) is None  # thin: nothing to say
    since = NOW - timedelta(days=90)
    _landed(db, connection, minutes_ago=5, result={"streams": ["posts"], "covered_since": since.isoformat()})
    assert history_coverage.held_since(db, connection) == since


# --------------------------------------------------------------------------- #
# The race: two requests at once make one run
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_two_requests_at_once_make_one_run(db_connection, monkeypatch):
    import app.database as database
    from app.models.social_connection import SocialConnection
    from app.models.user import User
    from app.tasks import x_import

    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)
    made = sessionmaker(bind=database.engine, autoflush=False)
    with made() as setup:
        user = make_user(setup, email=f"refresh-race-{uuid.uuid4().hex[:8]}@test.postory")
        make_credit_purchase(setup, user, amount_cents=1000)
        connection = make_x_connection(setup, user)
        setup.commit()
        user_id, connection_id = user.id, connection.id
    barrier = threading.Barrier(2)
    results: list = []
    errors: list = []

    def go():
        with made() as session:
            try:
                owner = session.get(User, user_id)
                conn = session.get(SocialConnection, connection_id)
                barrier.wait()
                result = refresh.start_refresh(session, conn, trigger="user", user=owner)
                results.append((result.run.id, result.joined, result.credits_charged))
            except Exception as exc:  # surfaced below
                errors.append(exc)

    try:
        threads = [threading.Thread(target=go) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not errors, errors
        assert len({run_id for run_id, _, _ in results}) == 1
        assert sorted(joined for _, joined, _ in results) == [False, True]
        # Neither request reports a charge: the one run only holds its credit.
        assert sum(charged for _, _, charged in results) == 0
        with made() as check:
            count = check.execute(
                text("SELECT count(*) FROM x_import_runs WHERE social_connection_id = :c"),
                {"c": connection_id},
            ).scalar()
            assert count == 1
    finally:
        with made() as cleanup:
            for table in ("x_import_runs", "social_connections", "users"):
                column = "id" if table == "users" else "user_id"
                cleanup.execute(text(f"DELETE FROM {table} WHERE {column} = :u"), {"u": user_id})
            cleanup.commit()


def test_a_live_voice_rebuild_refuses_a_data_refresh(client, db, no_enqueue):
    """The connection's one run slot is a voice rebuild's: never handed back as the data."""
    user = _owner(db)
    connection = make_x_connection(db, user)
    voice = refresh.start_paid_run(db, connection, kind="voice", trigger="user", user=user)
    response = client.post(
        f"/api/accounts/{connection.id}/data/refresh", json={}, headers=auth_headers(user),
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "refresh_active"
    assert [r.id for r in _runs(db, connection)] == [voice.id]
