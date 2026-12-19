"""Serialize rotating TikTok refresh grants and keep the app identity of each connected row."""
from datetime import datetime, timedelta, timezone
import json

import httpx
from redis.exceptions import LockError

from app.config import settings
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import tiktok
from app.services.loop_safe_locks import run_off_loop
from app.services.task_redis import get_redis


def _ready(conn, now):
    return bool(conn.token_expires_at and conn.token_expires_at > now + timedelta(minutes=5))


def _usable(conn):
    meta = json.loads(conn.platform_auth_meta or "{}")
    return (meta.get("sandbox") is settings.tiktok_use_sandbox and conn.access_token
            and conn.token_status not in {"revoked", "refresh_failed", "expired"})


def _refresh(conn, db):
    key = f"tiktok:refresh:{conn.id}"
    db.commit()
    with get_redis().lock(key, timeout=90, blocking_timeout=20):
        db.refresh(conn)
        now = datetime.now(timezone.utc)
        if not _usable(conn) or not conn.refresh_token:
            db.commit()
            return False
        if _ready(conn, now):
            db.commit()
            return True
        meta = json.loads(conn.platform_auth_meta)
        previous = conn.refresh_token
        identity = conn.platform_user_id
        db.commit()
        response = httpx.post(f"{tiktok.API}/oauth/token/", timeout=10,
                              data={**tiktok.credentials(sandbox=meta["sandbox"]),
                                    "grant_type": "refresh_token", "refresh_token": previous})
        grant = response.json()
        db.refresh(conn, with_for_update=True)
        # A reconnect may have replaced the grant during the network call.
        if conn.refresh_token != previous:
            usable = bool(_usable(conn)) and _ready(conn, now)
            db.commit()
            return usable
        if grant.get("error") == "invalid_grant":
            conn.token_status = "revoked"
            db.commit()
            return False
        if (not response.is_success or not grant.get("access_token") or not grant.get("refresh_token")
                or grant.get("open_id") != identity):
            db.rollback()
            raise CodedHTTPException(503, detail="TikTok token refresh is unavailable.", code="token_check_unavailable")
        conn.access_token = grant["access_token"]
        conn.refresh_token = grant["refresh_token"]
        conn.granted_scopes = " ".join(grant["scope"].split(","))
        conn.token_expires_at = now + timedelta(seconds=int(grant["expires_in"]))
        conn.token_refreshed_at = now
        meta = json.loads(conn.platform_auth_meta)
        meta["refresh_expires_at"] = tiktok.refresh_expiry(grant)
        conn.platform_auth_meta = json.dumps(meta)
        db.commit()
        return True


def ensure_tiktok_token_fresh_sync(conn, db):
    if not _usable(conn):
        return False
    if _ready(conn, datetime.now(timezone.utc)):
        return True
    try:
        return _refresh(conn, db)
    except (httpx.HTTPError, LockError, ValueError) as exc:
        db.rollback()
        raise CodedHTTPException(503, detail="TikTok token refresh is unavailable.", code="token_check_unavailable") from exc


async def ensure_tiktok_token_fresh(conn, db):
    return await run_off_loop(ensure_tiktok_token_fresh_sync, conn, db)
