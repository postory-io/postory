"""Token refresh row locks never wait, or hold, on the event loop (see db_locks.py).

X and Bluesky refresh tokens are single-use, so the refresh holds the connection
row FOR UPDATE across the provider call. Done on the loop, a second request
waiting for that row froze the whole worker while the holder needed the loop to
finish. Lock, call and commit now run in one worker thread; the call gets its
own loop there. What the refresh decides is covered by the existing suites.
"""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services import token_refresh as x_tr
from app.services.bluesky import token_refresh as bsky_tr

UTC = timezone.utc


class _ThreadRecordingDB:
    def __init__(self) -> None:
        self.lock_thread: int | None = None
        self.commit_thread: int | None = None

    def refresh(self, _obj, with_for_update=False):
        assert with_for_update
        self.lock_thread = threading.get_ident()

    def commit(self):
        self.commit_thread = threading.get_ident()

    def rollback(self):  # pragma: no cover - not reached on the success path
        pass


async def test_x_refresh_locks_calls_and_commits_off_the_event_loop(monkeypatch):
    test_loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    seen = {}

    async def rotate(_cid, _rt):
        seen["thread"] = threading.get_ident()
        seen["loop"] = asyncio.get_running_loop()
        return {"access_token": "at-new", "refresh_token": "rt-new", "expires_in": 7200}

    monkeypatch.setattr(x_tr, "refresh_x_token", rotate)
    conn = SimpleNamespace(
        id="conn-1", user_id="user-1", auth_version="oauth2", access_token="at",
        refresh_token="rt", token_status="valid",
        token_expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    db = _ThreadRecordingDB()

    assert await x_tr.ensure_x_token_fresh(conn, db) is True

    assert db.lock_thread is not None and db.lock_thread != loop_thread
    # One thread spans lock → provider call → commit, so the lock never waits on the loop.
    assert seen["thread"] == db.lock_thread == db.commit_thread
    assert seen["loop"] is not test_loop
    assert conn.refresh_token == "rt-new"  # the rotated single-use token is persisted


async def test_bluesky_refresh_locks_calls_and_commits_off_the_event_loop(monkeypatch):
    loop_thread = threading.get_ident()
    seen = {}

    async def rotate(_conn):
        seen["thread"] = threading.get_ident()
        return {
            "access_token": "access-new", "refresh_token": "refresh-new",
            "expires_in": 900, "dpop_authserver_nonce": "n", "dpop_private_jwk": "{}",
        }

    monkeypatch.setattr(bsky_tr, "refresh_bluesky_token", rotate)
    conn = SimpleNamespace(
        id="bsky-1", user_id="user-1", access_token="access-old",
        refresh_token="refresh-old", token_status="valid",
        token_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        platform_auth_meta=json.dumps({"dpop_private_jwk": "{}"}),
    )
    db = _ThreadRecordingDB()

    assert await bsky_tr.ensure_bluesky_token_fresh(conn, db) is True

    assert db.lock_thread is not None and db.lock_thread != loop_thread
    assert seen["thread"] == db.lock_thread == db.commit_thread
    assert conn.refresh_token == "refresh-new"
