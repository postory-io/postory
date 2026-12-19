"""A transient X token-refresh failure must NOT permanently expire a connection.

Regression guard for the "expired so quickly" bug: X access tokens live ~2h and
have no background sweep, so every scheduled post for an away user forces a live
just-in-time refresh. If that single refresh call hit a network blip / X 5xx /
timeout while the access token had already lapsed, the old code flipped the
connection to ``refresh_failed`` (permanent) and returned False → the publisher
raised a non-retryable 403 → the user was told to reconnect a perfectly healthy
account. A transient failure must instead be RETRYABLE (raise
``XTokenRefreshTransient``) and leave the connection untouched.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.services import token_refresh as tr
from app.services.token_refresh import XTokenRefreshTransient, ensure_x_token_fresh


class FakeConn:
    def __init__(self, **kw):
        self.id = "conn-1"
        self.user_id = "user-1"
        self.auth_version = "oauth2"
        self.access_token = "at"
        self.refresh_token = "rt"
        self.token_status = "valid"
        self.token_expires_at = None
        for k, v in kw.items():
            setattr(self, k, v)


class FakeDB:
    def __init__(self):
        self.committed = False
        self.rolled_back = False

    def refresh(self, obj, with_for_update=False):
        # No-op: the row lock/re-read isn't exercised in a unit test.
        pass

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def _expired(delta_minutes=60):
    return datetime.now(timezone.utc) - timedelta(minutes=delta_minutes)


def _valid(delta_minutes=60):
    return datetime.now(timezone.utc) + timedelta(minutes=delta_minutes)


@pytest.mark.asyncio
async def test_transient_failure_with_expired_token_is_retryable(monkeypatch):
    """None (transient) + expired access token → raise, do NOT mark dead."""
    async def fake_refresh(cid, rt):
        return None  # transient: network / 5xx / timeout

    monkeypatch.setattr(tr, "refresh_x_token", fake_refresh)
    conn = FakeConn(token_expires_at=_expired())
    db = FakeDB()

    with pytest.raises(XTokenRefreshTransient):
        await ensure_x_token_fresh(conn, db)

    # The connection must stay usable — no terminal state written.
    assert conn.token_status == "valid"


@pytest.mark.asyncio
async def test_transient_failure_with_valid_token_keeps_it(monkeypatch):
    """None (transient) + still-valid access token → keep using it, return True."""
    async def fake_refresh(cid, rt):
        return None

    monkeypatch.setattr(tr, "refresh_x_token", fake_refresh)
    # Inside the refresh buffer (near expiry) but not yet expired.
    conn = FakeConn(token_expires_at=_valid(delta_minutes=5))
    db = FakeDB()

    assert await ensure_x_token_fresh(conn, db) is True
    assert conn.token_status == "valid"


@pytest.mark.asyncio
async def test_dead_refresh_token_marks_expired(monkeypatch):
    """{'dead': True} (X 400/401 rejected the refresh token) → terminal expired."""
    async def fake_refresh(cid, rt):
        return {"dead": True}

    monkeypatch.setattr(tr, "refresh_x_token", fake_refresh)
    conn = FakeConn(token_expires_at=_expired())
    db = FakeDB()

    assert await ensure_x_token_fresh(conn, db) is False
    assert conn.token_status == "expired"
