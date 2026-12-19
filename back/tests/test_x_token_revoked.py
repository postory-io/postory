"""Tests: a revoked X OAuth token (401) flags the connection for reconnect.

X is no longer refreshed by the periodic profile sweep (it's billable and X
tokens never expire), so revocation is now caught on the paths that still call
X with the user token: run_x_background_analysis (analyzer / manual refresh)
marks the connection expired but keeps going (the posts read decides on its own
whether it can go on), and publish flags on a 401. fetch_x_profile must raise
XTokenRevoked on 401 (not collapse to None) for those callers to react.
"""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app.models.social_connection import SocialConnection
from app.services.x_connector import XTokenRevoked


@pytest.fixture
def make_x_connection(db, test_user):
    created_ids: list[uuid.UUID] = []

    def _factory() -> SocialConnection:
        conn = SocialConnection(
            id=uuid.uuid4(),
            user_id=test_user.id,
            platform="x",
            platform_user_id="x-user-1",
            platform_username="olduser",
            access_token="old-token",
            refresh_token="old-refresh",
            token_status="valid",
            # OAuth 2.0 row with a far-future expiry: the analysis profile-fetch
            # (which raises XTokenRevoked) only runs for oauth2 rows, and the
            # far-future expiry keeps ensure_x_token_fresh a no-op (no network).
            auth_version="oauth2",
            token_expires_at=datetime.now(timezone.utc) + timedelta(days=1),
            processing_status="completed",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(conn)
        db.commit()
        db.refresh(conn)
        created_ids.append(conn.id)
        return conn

    yield _factory

    for cid in created_ids:
        db.query(SocialConnection).filter_by(id=cid).delete()
    db.commit()


@pytest.mark.asyncio
async def test_fetch_x_profile_raises_on_unauthorized():
    """401 from X must raise XTokenRevoked, not collapse to None."""
    from app.services import x_connector

    class _Resp:
        status_code = 401
        text = "Unauthorized"

        def json(self):
            return {}

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, *args, **kwargs):
            return _Resp()

    with patch(
        "app.services.x_connector.httpx.AsyncClient",
        new=lambda *a, **k: _FakeClient(),
    ):
        with pytest.raises(XTokenRevoked):
            await x_connector.fetch_x_profile("tok", "x-user-1")


@pytest.mark.asyncio
async def test_background_analysis_marks_revoked_token_but_continues(db, test_user, make_x_connection):
    """A revoked token during analysis marks the connection expired but does
    NOT fail the run — the posts read decides on its own whether it can go on."""
    from app.services import x_connector

    conn = make_x_connection()
    conn.processing_status = "processing"
    conn.processing_stage = "fetching_posts"
    db.commit()

    with patch(
        "app.services.x_connector.fetch_x_profile",
        new=AsyncMock(side_effect=XTokenRevoked("revoked")),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=[]),
    ):
        await x_connector.run_x_background_analysis(test_user.id, conn.id)

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.token_status == "expired"
    assert refreshed.processing_status == "completed"


@pytest.mark.asyncio
async def test_background_analysis_skips_billable_fetch_when_token_dead(db, test_user, make_x_connection):
    """When ensure_x_token_fresh reports the connection dead, the analysis must
    NOT fire the billable GET /2/users against a token we already know is dead."""
    from app.services import x_connector

    conn = make_x_connection()
    conn.processing_status = "processing"
    db.commit()

    profile_mock = AsyncMock()
    with patch(
        "app.services.token_refresh.ensure_x_token_fresh",
        new=AsyncMock(return_value=False),
    ), patch(
        "app.services.x_connector.fetch_x_profile",
        new=profile_mock,
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=[]),
    ):
        await x_connector.run_x_background_analysis(test_user.id, conn.id)

    profile_mock.assert_not_awaited()
