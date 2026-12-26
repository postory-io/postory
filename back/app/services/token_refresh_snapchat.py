"""Keep a Snapchat grant fresh: one refresh at a time per row.

The access token lives an hour, the refresh token long. A refresh answer carries a
``refresh_token`` too, so the one it gives replaces the stored one; none keeps the
old. The refresh runs under a Redis lock per row and rereads the row after the call
(a reconnect may have replaced the grant meanwhile). A grant Snapchat refuses marks
the row ``refresh_failed`` (the reconnect alert); our own app's refusal
(``invalid_client``) or no answer is a retryable 503, never the user's reconnect.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
from redis.exceptions import LockError

from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import snapchat
from app.services.loop_safe_locks import run_off_loop
from app.services.task_redis import get_redis

#: Refresh this long before the access token ends: longer than one publish run.
REFRESH_MARGIN = timedelta(minutes=5)


def _ready(conn, now) -> bool:
    return bool(conn.token_expires_at and conn.token_expires_at > now + REFRESH_MARGIN)


def _usable(conn) -> bool:
    return bool(conn.access_token) and conn.token_status not in {"revoked", "refresh_failed", "expired"}


def _unavailable() -> CodedHTTPException:
    return CodedHTTPException(503, detail="Snapchat token refresh is unavailable.", code="token_check_unavailable")


def _refresh(conn, db) -> bool:
    db.commit()
    with get_redis().lock(f"snapchat:refresh:{conn.id}", timeout=90, blocking_timeout=20):
        db.refresh(conn)
        now = datetime.now(timezone.utc)
        if not _usable(conn) or not conn.refresh_token:
            db.commit()
            # No refresh grant: the access token serves until it ends.
            return _usable(conn) and bool(conn.token_expires_at and conn.token_expires_at > now)
        if _ready(conn, now):
            db.commit()
            return True
        previous = conn.refresh_token
        db.commit()
        response = httpx.post(snapchat.TOKEN_URL, timeout=15, data={
            **snapchat.credentials(), "grant_type": "refresh_token", "refresh_token": previous})
        grant = snapchat.body_of(response)
        db.refresh(conn, with_for_update=True)
        if conn.refresh_token != previous:  # a reconnect replaced the grant during the call
            usable = _usable(conn) and _ready(conn, now)
            db.commit()
            return usable
        if response.status_code in (400, 401) and grant.get("error") != "invalid_client":
            conn.token_status = "refresh_failed"
            db.commit()
            return False
        if not response.is_success or not grant.get("access_token"):
            db.rollback()
            raise _unavailable()
        conn.access_token = grant["access_token"]
        conn.refresh_token = grant.get("refresh_token") or previous
        if grant.get("scope"):
            conn.granted_scopes = grant["scope"]
        conn.token_expires_at = now + timedelta(seconds=int(grant.get("expires_in") or snapchat.ACCESS_TOKEN_SECONDS))
        conn.token_refreshed_at = now
        conn.token_status = "valid"
        db.commit()
        return True


def ensure_snapchat_token_fresh_sync(conn, db) -> bool:
    """True with a usable token in ``conn``; False when the grant is dead (the user
    reconnects); 503 ``token_check_unavailable`` when Snapchat did not say."""
    if not _usable(conn):
        return False
    if _ready(conn, datetime.now(timezone.utc)):
        return True
    try:
        return _refresh(conn, db)
    except (httpx.HTTPError, LockError) as exc:
        db.rollback()
        raise _unavailable() from exc


async def ensure_snapchat_token_fresh(conn, db) -> bool:
    return await run_off_loop(ensure_snapchat_token_fresh_sync, conn, db)
