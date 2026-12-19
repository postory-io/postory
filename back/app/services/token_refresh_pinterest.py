"""Keep a Pinterest grant fresh: one refresh at a time per row, the rotated
refresh token stored at once.

Pinterest's access token lives 30 days; its continuous refresh token a 60-day
window that every refresh renews — and rotates: the answer's ``refresh_token``
replaces the stored one, the old one is dead (n8n's "silent two-month
failure"). So a refresh runs under a Redis lock per row, rereads the row after
the call (a reconnect may have replaced the grant meanwhile), and an answer
without a new refresh token keeps the old one. A refused refresh grant (400/401)
marks the row ``refresh_failed`` — the reconnect alert's state, as LinkedIn's;
anything else is a retryable 503, never a reconnect.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
from redis.exceptions import LockError

from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import pinterest
from app.services.loop_safe_locks import run_off_loop
from app.services.task_redis import get_redis

#: Refresh this long before the access token ends.
REFRESH_MARGIN = timedelta(days=1)
#: An access token's life when an answer leaves ``expires_in`` out (Pinterest: 30 days).
ACCESS_TOKEN_SECONDS = 30 * 24 * 3600


def _ready(conn, now) -> bool:
    return bool(conn.token_expires_at and conn.token_expires_at > now + REFRESH_MARGIN)


def _usable(conn) -> bool:
    return bool(conn.access_token) and conn.token_status not in {"revoked", "refresh_failed", "expired"}


def _unavailable(exc: Exception | None = None) -> CodedHTTPException:
    error = CodedHTTPException(503, detail="Pinterest token refresh is unavailable.", code="token_check_unavailable")
    if exc is not None:
        error.__cause__ = exc
    return error


def _refresh(conn, db) -> bool:
    db.commit()
    with get_redis().lock(f"pinterest:refresh:{conn.id}", timeout=90, blocking_timeout=20):
        db.refresh(conn)
        now = datetime.now(timezone.utc)
        if not _usable(conn) or not conn.refresh_token:
            db.commit()
            # No refresh grant: the access token serves until it ends.
            return _usable(conn) and (not conn.token_expires_at or conn.token_expires_at > now)
        if _ready(conn, now):
            db.commit()
            return True
        previous = conn.refresh_token
        db.commit()
        response = httpx.post(f"{pinterest.api_base()}/oauth/token", timeout=15, auth=pinterest.credentials(),
                              data={"grant_type": "refresh_token", "refresh_token": previous})
        try:
            grant = response.json()
        except ValueError:
            grant = {}
        db.refresh(conn, with_for_update=True)
        if conn.refresh_token != previous:  # a reconnect replaced the grant during the call
            usable = _usable(conn) and _ready(conn, now)
            db.commit()
            return usable
        if response.status_code in (400, 401):
            conn.token_status = "refresh_failed"
            db.commit()
            return False
        if response.status_code != 200 or not grant.get("access_token"):
            db.rollback()
            raise _unavailable()
        conn.access_token = grant["access_token"]
        conn.refresh_token = grant.get("refresh_token") or previous
        if grant.get("scope"):
            conn.granted_scopes = " ".join(s for s in grant["scope"].replace(" ", ",").split(",") if s)
        conn.token_expires_at = now + timedelta(seconds=int(grant.get("expires_in") or ACCESS_TOKEN_SECONDS))
        conn.token_refreshed_at = now
        conn.token_status = "valid"
        meta = json.loads(conn.platform_auth_meta or "{}")
        if expiry := pinterest.refresh_expiry(grant):
            meta["refresh_expires_at"] = expiry
        conn.platform_auth_meta = json.dumps(meta)
        db.commit()
        return True


def ensure_pinterest_token_fresh_sync(conn, db) -> bool:
    """True with a usable token in ``conn``; False when the grant is dead (the
    user reconnects); 503 ``token_check_unavailable`` when Pinterest did not say."""
    if not _usable(conn):
        return False
    if _ready(conn, datetime.now(timezone.utc)) or not conn.token_expires_at:
        return True
    try:
        return _refresh(conn, db)
    except (httpx.HTTPError, LockError, ValueError) as exc:
        db.rollback()
        raise _unavailable(exc) from exc


async def ensure_pinterest_token_fresh(conn, db) -> bool:
    return await run_off_loop(ensure_pinterest_token_fresh_sync, conn, db)
