"""LinkedIn Personal token life: no refresh grant for a standard app.

The access token lives its ``expires_in`` (60 days); past ``token_expires_at``
only a reconnect restores it. Re-exported by ``token_refresh`` (the facade every
caller imports).
"""

import logging
from datetime import datetime, timedelta, timezone

from app.models.social_connection import SocialConnection

logger = logging.getLogger(__name__)


async def ensure_linkedin_token_fresh(conn: SocialConnection, db) -> bool:
    """Whether a LinkedIn access token may be used now; a lapsed one is marked expired.

    LinkedIn issues standard apps no refresh token: the access token lives its
    ``expires_in`` (60 days) and then only a reconnect restores it. Past
    ``token_expires_at`` the row is marked ``expired`` here, so publish, delete
    and the reconnect alert (``tasks/connection_auth_alerts``) all agree. A
    partner app's refresh token, when one was issued, renews it in the window.
    """
    # Call-time policy import keeps the public token_refresh facade patchable
    # without an initialization cycle (as token_refresh_threads does).
    from app.services import token_refresh as policy

    if not conn.access_token:
        return False
    if conn.token_status == "refresh_failed":
        return False

    now = datetime.now(timezone.utc)
    if conn.token_expires_at is None:
        return True
    expires_at = conn.token_expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        if conn.token_status != "expired":
            conn.token_status = "expired"
            db.commit()
        return False
    if not conn.refresh_token or not policy._in_refresh_window(conn, now):
        return True

    result = await policy.refresh_linkedin_token(conn.id, conn.refresh_token)
    if result:
        conn.access_token = result["access_token"]
        conn.token_expires_at = now + timedelta(seconds=result["expires_in"])
        conn.token_refreshed_at = now
        conn.token_status = "valid"
        db.commit()
        logger.info("Lazy-refreshed LinkedIn token for connection %s", conn.id)
        return True

    if expires_at > now + timedelta(days=policy.HARD_FAIL_WINDOW_DAYS):
        logger.warning(
            "LinkedIn refresh failed for %s but token still has %s; keeping current token",
            conn.id, expires_at - now,
        )
        return True

    conn.token_status = "refresh_failed"
    db.commit()
    logger.warning("Marked LinkedIn connection %s as refresh_failed (token near expiry)", conn.id)
    return False


def expire_lapsed_linkedin_tokens(db, now: datetime | None = None) -> int:
    """Mark every LinkedIn row whose access token is past its expiry ``expired``.

    LinkedIn has no refresh grant for a standard app, so a lapsed token is dead
    (``ensure_linkedin_token_fresh`` marks it the same way on use). Run by the
    reconnect alert's scan, so the owner hears of it the pass it lapses, and by
    the nightly sweep. Returns how many rows it marked; commits them.
    """
    from app.services import token_refresh as policy

    now = now or datetime.now(timezone.utc)
    marked = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.platform == "linkedin",
            SocialConnection.token_expires_at.isnot(None),
            SocialConnection.token_expires_at <= now,
            policy._alive_status_filter(),
        )
        .update({SocialConnection.token_status: "expired"}, synchronize_session=False)
    )
    db.commit()
    if marked:
        logger.info("Marked %d lapsed LinkedIn connection(s) expired", marked)
    return marked
