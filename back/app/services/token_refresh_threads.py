"""Threads token freshness, including an explicit publication read boundary."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from app.models.social_connection import SocialConnection


async def ensure_threads_token_fresh(
    conn: SocialConnection, db, *, finish_prepare: Callable[[], None] | None = None,
) -> bool:
    """Refresh the Threads token inline if it enters the pre-expiry window.

    Returns True if the token is usable for an immediate API call, False if
    the connection is dead (caller should surface a reconnect prompt instead
    of calling Threads). Safe to call before every Threads API call — it's
    a no-op when the token still has plenty of runway.
    """
    # Call-time policy import keeps the public token_refresh facade patchable
    # without an initialization cycle between its provider/sweep modules.
    from app.services import token_refresh as policy

    if not conn.access_token:
        return False
    if conn.token_status in ("refresh_failed", "revoked"):
        return False

    now = datetime.now(timezone.utc)

    # No expiry recorded → legacy row, can't reason about freshness. Trust it
    # and let the actual API call surface 190 if the token is dead.
    if conn.token_expires_at is None:
        return True

    # Already expired by the wall clock — refresh API would just echo 190 back.
    if conn.token_expires_at <= now:
        if conn.token_status != "expired":
            conn.token_status = "expired"
            db.commit()
        return False

    # Still has time and not in the refresh window — nothing to do.
    if not policy._in_refresh_window(conn, now):
        return True

    # In the refresh window: try to extend.
    connection_id, access_token, expires_at = conn.id, conn.access_token, conn.token_expires_at
    if finish_prepare is not None:
        finish_prepare()
    result, error_code = await policy.refresh_threads_token_detail(connection_id, access_token)
    if result:
        conn.access_token = result["access_token"]
        conn.token_expires_at = now + timedelta(seconds=result["expires_in"])
        conn.token_refreshed_at = now
        conn.token_status = "valid"
        db.commit()
        policy.logger.info("Lazy-refreshed Threads token for connection %s", conn.id)
        return True

    # The user de-authorized the app (or the session died). The token is dead
    # now, whatever the recorded expiry says — soft-failing would keep publishing
    # against it and delay the reconnect prompt by the rest of its runway.
    if error_code in policy.THREADS_TERMINAL_OAUTH_CODES:
        conn.token_status = "revoked"
        db.commit()
        policy.logger.warning(
            "Threads connection %s revoked by the user (OAuth code %s)", conn.id, error_code
        )
        return False

    # Refresh failed. If the existing token still has runway, soft-fail: keep
    # using it and try again next time. Only mark the connection dead when
    # we're inside the final hard-fail window.
    if expires_at > now + timedelta(days=policy.HARD_FAIL_WINDOW_DAYS):
        policy.logger.warning(
            "Threads refresh failed for %s but token still has %s; keeping current token",
            connection_id, expires_at - now,
        )
        return True

    conn.token_status = "refresh_failed"
    db.commit()
    policy.logger.warning("Marked Threads connection %s as refresh_failed (token near expiry)", conn.id)
    return False


