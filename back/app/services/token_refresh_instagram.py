"""Instagram Login token freshness (``ig_refresh_token``).

Only an Instagram row connected by Instagram Login carries an expiry: its
60-day token is extended while still valid and at least 24 hours old. A row
connected through a Facebook Page holds a Page token that does not expire
(``token_expires_at`` NULL) and is left alone. Same windows and terminal codes
as Threads (``token_refresh_threads.py``).
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import httpx

from app.models.social_connection import SocialConnection
from app.services.connectors.instagram_graph import auth_variant
from app.services.connectors.meta_oauth import (
    INSTAGRAM_GRAPH,
    INSTAGRAM_LOGIN,
    META_TERMINAL_OAUTH_CODES,
    mark_token_dead,
    oauth_error_code,
)

INSTAGRAM_REFRESH_URL = f"{INSTAGRAM_GRAPH}/refresh_access_token"
#: Meta refuses to refresh a token younger than this.
MIN_TOKEN_AGE = timedelta(hours=24)


async def refresh_instagram_token_detail(connection_id, access_token: str) -> tuple[dict | None, int | None]:
    """``(new token, None)``, or ``(None, Meta error code if it named one)``."""
    from app.services import token_refresh as policy

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                INSTAGRAM_REFRESH_URL,
                params={"grant_type": "ig_refresh_token", "access_token": access_token},
            )
        if resp.status_code == 200:
            data = resp.json()
            return {"access_token": data["access_token"], "expires_in": int(data.get("expires_in") or 5184000)}, None
        code = oauth_error_code(resp)
        policy.logger.warning(
            "Instagram token refresh failed for connection %s: status=%d meta code=%s",
            connection_id, resp.status_code, code,
        )
        return None, code
    except Exception:
        policy.logger.exception("Instagram token refresh error for connection %s", connection_id)
        return None, None


async def ensure_instagram_token_fresh(
    conn: SocialConnection, db, *, finish_prepare: Callable[[], None] | None = None,
) -> bool:
    """True when the token is usable for a call now; False when the row needs a reconnect."""
    from app.services import token_refresh as policy

    if not conn.access_token or conn.token_status in ("refresh_failed", "revoked", "expired"):
        return False
    if conn.token_expires_at is None:
        return True  # a Page token (through Facebook): no expiry to keep ahead of
    now = datetime.now(timezone.utc)
    if conn.token_expires_at <= now:
        conn.token_status = "expired"
        db.commit()
        return False
    if not policy._in_refresh_window(conn, now):
        return True
    if auth_variant(conn) != INSTAGRAM_LOGIN:
        return True  # a Unified Login token of 60 days: only a new sign-in extends it
    if conn.token_refreshed_at is not None and conn.token_refreshed_at > now - MIN_TOKEN_AGE:
        return True

    connection_id, access_token, expires_at = conn.id, conn.access_token, conn.token_expires_at
    if finish_prepare is not None:
        finish_prepare()
    result, error_code = await refresh_instagram_token_detail(connection_id, access_token)
    if result:
        conn.access_token = result["access_token"]
        conn.token_expires_at = now + timedelta(seconds=result["expires_in"])
        conn.token_refreshed_at = now
        conn.token_status = "valid"
        db.commit()
        policy.logger.info("Refreshed Instagram token for connection %s", connection_id)
        return True
    if error_code in META_TERMINAL_OAUTH_CODES:
        mark_token_dead(db, conn, error_code=error_code)
        return False
    if expires_at > now + timedelta(days=policy.HARD_FAIL_WINDOW_DAYS):
        return True  # keep the current token; the next call or sweep retries
    conn.token_status = "refresh_failed"
    db.commit()
    policy.logger.warning("Marked Instagram connection %s refresh_failed (token near expiry)", connection_id)
    return False
