"""Refresh/reconnect must not wipe last_posts on failure or silent-empty fetches."""

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import BackgroundTasks

from app.models.social_connection import SocialConnection
from tests.factories import make_threads_connection, make_x_connection


PRIOR_POSTS = [
    {"id": "p1", "text": "old post one", "posted_at": "2026-01-01T00:00:00Z"},
    {"id": "p2", "text": "old post two", "posted_at": "2026-01-02T00:00:00Z"},
]


def _platform_user_id() -> str:
    return f"pid-{uuid.uuid4().hex[:8]}"


@pytest.mark.asyncio
async def test_connect_threads_preserves_last_posts_on_reconnect(db, test_user):
    """Reconnecting an existing Threads account must NOT wipe last_posts
    before the background task runs. If the task later fails, the old
    posts must still be there."""
    from app.services import connectors

    pid = _platform_user_id()
    conn = make_threads_connection(
        db, test_user,
        platform_user_id=pid,
        last_posts=PRIOR_POSTS,
        processing_status="completed",
    )

    fake_token_data = {
        "access_token": "new-token",
        "expires_in": 3600,
        "profile": {
            "id": pid,
            "username": "newuser",
            "threads_profile_picture_url": "https://a.test/x.jpg",
            "threads_biography": "bio",
            "is_verified": False,
        },
    }

    bg = BackgroundTasks()
    with patch(
        "app.services.connectors.lifecycle.exchange_threads_token",
        new=AsyncMock(return_value=fake_token_data),
    ):
        # The state is the CSRF gate on the callback; mint a real one for this
        # user the way GET /accounts/threads/auth-url does.
        state = connectors.get_threads_auth_url(test_user.id)["state"]
        returned = await connectors.connect_threads(
            db, test_user.id, code="fake-code", background_tasks=bg, state=state
        )

    db.refresh(returned)
    assert returned.id == conn.id
    assert returned.last_posts == PRIOR_POSTS, (
        "last_posts must be preserved on reconnect until the background task writes fresh data"
    )
    assert returned.access_token == "new-token"
    assert returned.processing_status == "processing"


@pytest.mark.asyncio
async def test_connect_x_preserves_last_posts_on_reconnect(db, test_user):
    """Reconnecting an existing X account must NOT wipe last_posts
    before the background task runs."""
    from app.services import x_connector

    pid = _platform_user_id()
    conn = make_x_connection(
        db, test_user,
        auth_version="oauth1",          # legacy row: reconnect upgrades it in place
        platform_user_id=pid,
        refresh_token="old-secret",
        last_posts=PRIOR_POSTS,
        processing_status="completed",
    )

    fake_token_data = {
        "access_token": "new-token",
        "refresh_token": "new-refresh",
        "expires_in": 7200,
        "profile": {
            "id": pid,
            "username": "newhandle",
            "profile_image_url": "https://a.test/x.jpg",
            "verified_type": None,
            "description": "bio",
        },
    }

    bg = BackgroundTasks()
    with patch(
        "app.services.x_connector.exchange_x_token",
        new=AsyncMock(return_value=fake_token_data),
    ):
        returned = await x_connector.connect_x(
            db, test_user.id,
            code="fake-code", state="fake-state",
            background_tasks=bg,
        )

    db.refresh(returned)
    assert returned.id == conn.id
    assert returned.last_posts == PRIOR_POSTS, (
        "last_posts must be preserved on X reconnect until the background task writes fresh data"
    )
    assert returned.access_token == "new-token"
    assert returned.refresh_token == "new-refresh"
    # Reconnecting a legacy account upgrades it to OAuth 2.0 in place.
    assert returned.auth_version == "oauth2"
    assert returned.processing_status == "processing"


@pytest.mark.asyncio
async def test_run_threads_background_analysis_preserves_posts_on_empty_fetch(db, test_user):
    """An incomplete empty fetch preserves prior posts and reports staleness."""
    from app.services import connectors
    from app.services.threads_fetch import ThreadsFetchItems

    conn = make_threads_connection(
        db, test_user,
        last_posts=PRIOR_POSTS,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.connectors.background_analysis.fetch_threads_followers_count",
        # Zero is a valid fresh count; this test isolates empty-post semantics.
        new=AsyncMock(return_value=0),
    ), patch(
        "app.services.connectors.background_analysis.fetch_threads_posts_and_insights",
        new=AsyncMock(return_value=ThreadsFetchItems([], source_complete=False)),
    ), patch(
        # The replies fetch starts beside the posts fetch (and is cancelled when
        # the posts walk fails); it is a fetch seam, not the profile call below.
        "app.services.connectors.background_analysis.fetch_threads_replies",
        new=AsyncMock(return_value=([], True)),
    ), patch("httpx.AsyncClient") as client_cls:
        # skip_profile_fetch is the production opt-out connect_threads uses; with
        # it there must be no live HTTP left in this path at all.
        await connectors.run_threads_background_analysis(
            test_user.id, conn.id, skip_profile_fetch=True
        )

    assert client_cls.call_count == 0, "no live HTTP client may be constructed on this path"

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == PRIOR_POSTS, "prior posts must be preserved"
    assert refreshed.processing_status == "completed"
    assert refreshed.processing_error is not None
    assert "last successful sync" in refreshed.processing_error.lower()
    assert refreshed.processing_error_code == "threads_posts_fetch_failed_stale"


@pytest.mark.asyncio
async def test_run_threads_background_analysis_accepts_empty_fetch_without_prior_posts(db, test_user):
    """If the Threads connection has no prior posts and fetch returns [],
    accept the empty list as the genuine state of the account (no error)."""
    from app.services import connectors

    conn = make_threads_connection(
        db, test_user,
        last_posts=None,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.connectors.background_analysis.fetch_threads_followers_count",
        # Zero is a valid fresh count; this test isolates empty-post semantics.
        new=AsyncMock(return_value=0),
    ), patch(
        "app.services.connectors.background_analysis.fetch_threads_posts_and_insights",
        new=AsyncMock(return_value=[]),
    ), patch(
        "app.services.connectors.background_analysis.fetch_threads_replies",
        new=AsyncMock(return_value=([], True)),
    ), patch("httpx.AsyncClient") as client_cls:
        await connectors.run_threads_background_analysis(
            test_user.id, conn.id, skip_profile_fetch=True
        )

    assert client_cls.call_count == 0, "no live HTTP client may be constructed on this path"

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == []
    assert refreshed.processing_status == "completed"
    assert refreshed.processing_error is None
    assert refreshed.processing_error_code is None
