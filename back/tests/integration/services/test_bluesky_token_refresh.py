"""Database selection for the daily Bluesky OAuth refresh sweep."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.services.bluesky.publish import publish_to_bluesky
from app.services.bluesky import token_refresh as tr
from tests.factories import (
    make_bluesky_connection,
    make_paid_user,
    make_threads_connection,
    make_user,
    make_x_connection,
)


@pytest.mark.asyncio
async def test_daily_sweep_only_rotates_due_paid_bluesky_connections(db, monkeypatch):
    free_user = make_user(db)
    paid_user = make_paid_user(db)
    recent_paid_user = make_paid_user(db)
    expired = datetime.now(timezone.utc) - timedelta(days=2)
    due = datetime.now(timezone.utc) - timedelta(days=8)
    free_bluesky = make_bluesky_connection(
        db,
        free_user,
        token_expires_at=expired,
        token_refreshed_at=due,
    )
    paid_bluesky = make_bluesky_connection(
        db,
        paid_user,
        token_expires_at=expired,
        token_refreshed_at=due,
    )
    make_bluesky_connection(
        db,
        recent_paid_user,
        token_expires_at=expired,
        token_refreshed_at=datetime.now(timezone.utc) - timedelta(days=2),
    )
    make_threads_connection(
        db,
        free_user,
        token_expires_at=expired,
        refresh_token="threads-refresh",
    )
    make_x_connection(
        db,
        paid_user,
        token_expires_at=expired,
        refresh_token="x-refresh",
    )
    db.flush()

    refreshed = []

    async def record(connection, _db):
        refreshed.append(connection.id)
        return True

    monkeypatch.setattr(tr, "ensure_bluesky_token_fresh", record)

    await tr.refresh_all_bluesky_tokens(db)

    # Free connections are rotated too, and that is the whole point: a free user
    # can publish, Bluesky's access grants expire after 60 minutes, and nothing
    # else rotates them. Excluding them here would break publishing for the entire
    # free tier within the hour, silently — nothing fails, the refresh just never
    # runs. See `access.connection_maintenance_eligible`.
    assert set(refreshed) == {free_bluesky.id, paid_bluesky.id}


@pytest.mark.asyncio
async def test_one_broken_connection_does_not_abort_the_sweep(db, monkeypatch):
    """A single unhealthy account must not stop the others from rotating.

    The sweep is the only thing keeping single-use refresh chains alive; if it
    aborts halfway, the remaining sessions go cold and die at publish time.
    """
    users = [make_paid_user(db), make_paid_user(db)]
    expired = datetime.now(timezone.utc) - timedelta(days=2)
    due = datetime.now(timezone.utc) - timedelta(days=8)
    broken = make_bluesky_connection(
        db, users[0], token_expires_at=expired, token_refreshed_at=due
    )
    healthy = make_bluesky_connection(
        db, users[1], token_expires_at=expired, token_refreshed_at=due
    )
    # The production sweep reads committed rows. Commit here too: its intentional
    # rollback after the broken account must not undo this test's own fixtures.
    db.commit()

    refreshed = []

    async def flaky(connection, _db):
        if connection.id == broken.id:
            raise RuntimeError("boom")
        refreshed.append(connection.id)
        return True

    monkeypatch.setattr(tr, "ensure_bluesky_token_fresh", flaky)

    await tr.refresh_all_bluesky_tokens(db)

    assert refreshed == [healthy.id]


@pytest.mark.asyncio
async def test_beat_scans_daily_and_rotates_inside_the_session_window():
    """The per-account cadence must keep sessions hot, not race their expiry.

    At 7 days it sat on the auth server's inactivity window and lost the race
    about half the time (3 of 4 connections dead). A dead
    grant is terminal — only the user can fix it by reconnecting — so the
    cadence has to leave real margin, not merely be under a week.
    """
    from app.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["refresh-bluesky-tokens"]
    assert entry["task"] == "app.tasks.bluesky_tokens.refresh_bluesky_tokens"
    assert tr.BLUESKY_BACKGROUND_CADENCE_DAYS <= 4
    assert entry["schedule"].hour == {2}
    assert entry["schedule"].minute == {20}


@pytest.mark.asyncio
async def test_publish_surfaces_transient_refresh_as_retryable_503(db, monkeypatch):
    user = make_user(db)
    connection = make_bluesky_connection(
        db,
        user,
        token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )

    async def unavailable(_connection, _db):
        raise tr.BlueskyTokenRefreshTransient(connection.id)

    monkeypatch.setattr(
        "app.services.token_refresh.ensure_bluesky_token_fresh",
        unavailable,
    )

    with pytest.raises(HTTPException) as exc:
        await publish_to_bluesky(
            db,
            user.id,
            "hello",
            connection.id,
        )

    assert exc.value.status_code == 503
    assert connection.token_status == "valid"


@pytest.mark.asyncio
async def test_connect_records_the_issuing_client_new_and_reconnect(db, monkeypatch):
    """Refresh compares this id with its own client and never
    spends the grant under another (a worktree stack's loopback client)."""
    import json

    from fastapi import BackgroundTasks

    import app.services.bluesky.analysis as analysis

    user = make_user(db)
    client = {"id": "http://localhost?redirect_uri=http%3A%2F%2F127.0.0.1%3A5550%2Fcb"}

    async def _exchange(*_a, **_kw):
        return {
            "did": "did:plc:t068", "handle": "t068.bsky.social",
            "access_token": "a", "refresh_token": "r", "expires_in": 3600,
            "pds_url": "https://pds.example", "authserver_iss": "https://auth.example",
            "dpop_private_jwk": "{}", "dpop_authserver_nonce": "n",
            "client_id": client["id"],
        }

    async def _profile(_actor):
        return {}

    monkeypatch.setattr(analysis, "exchange_bluesky_token", _exchange)
    monkeypatch.setattr(analysis, "fetch_bluesky_profile", _profile)

    conn = await analysis.connect_bluesky(db, user.id, "code", "state", None, BackgroundTasks())
    assert json.loads(conn.platform_auth_meta)["client_id"] == client["id"]

    client["id"] = "https://postory.io/oauth/client-metadata.json"
    again = await analysis.connect_bluesky(db, user.id, "code", "state", None, BackgroundTasks())
    assert again.id == conn.id
    assert json.loads(again.platform_auth_meta)["client_id"] == client["id"]
