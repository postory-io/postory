"""Shared analytics emitted when an OAuth connection is created or restored."""

import logging

from sqlalchemy.orm import Session

from app.models.user import User
from app.services import oauth_attempts
from app.services.analytics import capture as analytics_capture

logger = logging.getLogger(__name__)


def _first_for_platform(db: Session, user: User, connection) -> bool | None:
    """True when the user had no connection on this platform before this one.

    Read after the upsert, which is equivalent to reading before it: a reconnect
    matched this user's own row (``claim_social_account``), so it was never the
    first; a net-new row is the first iff no other row of the platform exists.
    Connections are hard-deleted on disconnect, so a user who disconnected
    every account of a platform connects "first" again. ``None`` if unreadable.
    """
    try:
        if getattr(connection, "is_reconnect", False):
            return False
        from app.models.social_connection import SocialConnection

        other = (
            db.query(SocialConnection.id)
            .filter(
                SocialConnection.user_id == user.id,
                SocialConnection.platform == connection.platform,
                SocialConnection.id != connection.id,
            )
            .first()
        )
        return other is None
    except Exception:
        logger.error("first_for_platform lookup failed", exc_info=True)
        try:
            db.rollback()  # a failed SELECT must not poison what follows
        except Exception:
            logger.error("rollback after first_for_platform failed", exc_info=True)
        return None


def capture_social_connected(
    db: Session,
    user: User,
    connection,
    *,
    entry_point: str | None = None,
    capture=None,
    attempt: dict | None = None,
) -> None:
    """Fire the connection event and its lifecycle-email attribution once.

    ``attempt`` is the OAuth attempt the connection completes
    (``oauth_attempts``); omitted, the running callback's is used.
    """
    attempt = attempt or oauth_attempts.current()
    properties = {
        "platform": connection.platform,
        "connection_id": connection.id,
        # No platform account id or handle: they are the network's user data
        # (Google's for YouTube), and no funnel, insight or job reads them —
        # ``connection_id`` joins the event to its row.
        "verified_type": connection.verified_type,
        "entry_point": entry_point,
        "is_reconnect": bool(getattr(connection, "is_reconnect", False)),
        "attempt_id": attempt.get("attempt_id"),
        "flow": oauth_attempts.normalize_flow(attempt.get("flow")),
        "first_for_platform": _first_for_platform(db, user, connection),
    }
    if capture is None:
        analytics_capture(
            distinct_id=user.id,
            event="social_account_connected",
            properties=properties,
        )
    else:
        capture(
            distinct_id=user.id,
            event="social_account_connected",
            properties=properties,
        )
    from app.services.email_attribution import record_conversion

    if record_conversion(
        db,
        user_id=user.id,
        event="social_account_connected",
        source_event_id=str(connection.id),
    ):
        db.commit()
