"""A revoked Threads authorization must kill the connection at refresh time.

When the user removes Postory from their Threads app settings, the refresh
endpoint answers with OAuth code 190 ("The user has not authorized application").
The old code soft-failed that like a network blip: it kept the dead token for the
rest of its recorded runway (up to the 7-day refresh window), so every publish
failed and the "Reconnect Threads" bell/email — which fires off a dead
token_status — stayed silent until the token finally lapsed. A terminal OAuth
code must mark the connection immediately; a transient failure must not.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.services import token_refresh as tr
from app.services.token_refresh import ensure_threads_token_fresh


class FakeConn:
    def __init__(self, **kw):
        self.id = "conn-1"
        self.user_id = "user-1"
        self.access_token = "at"
        self.token_status = "valid"
        # Inside the refresh window (< 7 days) but well past the 1-day hard-fail
        # window, i.e. exactly the case the old soft-fail path kept alive.
        self.token_expires_at = datetime.now(timezone.utc) + timedelta(days=5)
        self.token_refreshed_at = None
        for k, v in kw.items():
            setattr(self, k, v)


class FakeDB:
    def __init__(self):
        self.committed = False

    def commit(self):
        self.committed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [190, 102])
async def test_terminal_oauth_code_revokes_connection(monkeypatch, code):
    conn, db = FakeConn(), FakeDB()

    async def fake_refresh(_id, _token):
        return None, code

    monkeypatch.setattr(tr, "refresh_threads_token_detail", fake_refresh)

    assert await ensure_threads_token_fresh(conn, db) is False
    assert conn.token_status == "revoked"
    assert db.committed


@pytest.mark.asyncio
async def test_transient_failure_keeps_the_token(monkeypatch):
    """No OAuth code (network blip / 5xx) → keep using the token, stay valid."""
    conn, db = FakeConn(), FakeDB()

    async def fake_refresh(_id, _token):
        return None, None

    monkeypatch.setattr(tr, "refresh_threads_token_detail", fake_refresh)

    assert await ensure_threads_token_fresh(conn, db) is True
    assert conn.token_status == "valid"


@pytest.mark.asyncio
async def test_revoked_connection_is_not_retried(monkeypatch):
    """Once revoked, the sweep/preflight must not call the provider again."""
    conn, db = FakeConn(token_status="revoked"), FakeDB()

    async def boom(_id, _token):  # pragma: no cover - must never run
        raise AssertionError("refresh attempted on a revoked connection")

    monkeypatch.setattr(tr, "refresh_threads_token_detail", boom)

    assert await ensure_threads_token_fresh(conn, db) is False
