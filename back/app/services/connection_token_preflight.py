"""Credential freshness gate for work that must not start on a stale token."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.networks.registry import PROVIDERS


_TERMINAL_TOKEN_STATUSES = frozenset({"expired", "refresh_failed", "revoked"})


def _label(connection: SocialConnection) -> str:
    provider = PROVIDERS.get(connection.platform)
    return provider.network_name if provider is not None else connection.platform.title()


def _dead_token_error(connection: SocialConnection, action: str) -> HTTPException:
    label = _label(connection)
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "code": "token_expired",
            "message": (
                f"Your {label} connection authorization is no longer valid. "
                f"Reconnect {label} and re-run the {action}."
            ),
        },
    )


def _unavailable_error(connection: SocialConnection) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "code": "token_check_unavailable",
            "message": (
                f"We couldn't verify your {_label(connection)} connection right now. "
                "Nothing was started. Please try again."
            ),
        },
    )


def token_needs_reconnect(connection: SocialConnection) -> bool:
    """The refusals ``require_fresh_connection_token`` makes WITHOUT a network
    call — so a read (the free-preview eligibility) can predict them. A due
    refresh that then fails is still only caught at start."""
    if (
        not connection.access_token
        or connection.token_status in _TERMINAL_TOKEN_STATUSES
    ):
        return True
    now = datetime.now(timezone.utc)
    # X cannot renew without its offline refresh grant. Do not let the generic
    # publish-oriented helper's "try the access token anyway" fallback start a
    # paid, multi-minute run whose token is already expired (or about to expire).
    if connection.platform == "x" and not connection.refresh_token:
        expires = connection.token_expires_at
        if expires is not None and expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires is None or expires <= now + timedelta(minutes=15):
            return True
    # LinkedIn has no refresh grant: a token past its expiry is dead.
    from app.services.dead_connection_deliveries import token_lapsed

    if token_lapsed(connection.platform, connection.token_expires_at, now):
        return True
    # Legacy Threads rows with no expiry metadata cannot prove freshness. The
    # worker used to discover that only after creating a partial report; require
    # one reconnect to restore a verifiable 60-day authorization instead.
    return connection.platform == "threads" and connection.token_expires_at is None


async def require_fresh_connection_token(
    db: Session,
    connection: SocialConnection,
    *,
    action: str,
) -> None:
    """Refresh a due access token and reject the action if it is unusable.

    The refresh helpers distinguish terminal credential failures from temporary
    provider outages. Terminal failures get the reconnect response; temporary
    failures block the run too, but correctly ask for a retry instead of a
    needless reconnect.
    """
    if token_needs_reconnect(connection):
        raise _dead_token_error(connection, action)

    if connection.platform == "x":
        from app.services.token_refresh import (
            XTokenRefreshTransient,
            ensure_x_token_fresh,
        )

        try:
            usable = await ensure_x_token_fresh(connection, db)
        except XTokenRefreshTransient as exc:
            raise _unavailable_error(connection) from exc
    elif connection.platform == "threads":
        from app.services.token_refresh import ensure_threads_token_fresh

        usable = await ensure_threads_token_fresh(connection, db)
    elif connection.platform == "tiktok":
        from app.services.token_refresh_tiktok import ensure_tiktok_token_fresh

        usable = await ensure_tiktok_token_fresh(connection, db)
    elif connection.platform == "google_business":
        from app.services.token_refresh_google_business import ensure_google_business_token_fresh

        usable = await ensure_google_business_token_fresh(connection, db)
    elif connection.platform == "youtube":
        from app.services.token_refresh_youtube import ensure_youtube_token_fresh

        usable = await ensure_youtube_token_fresh(connection, db)
    elif connection.platform == "pinterest":
        from app.services.token_refresh_pinterest import ensure_pinterest_token_fresh

        usable = await ensure_pinterest_token_fresh(connection, db)
    elif connection.platform == "snapchat":
        from app.services.token_refresh_snapchat import ensure_snapchat_token_fresh

        usable = await ensure_snapchat_token_fresh(connection, db)
    elif connection.platform == "instagram":
        from app.services.token_refresh import ensure_instagram_token_fresh

        usable = await ensure_instagram_token_fresh(connection, db)
    elif connection.platform == "bluesky":
        from app.services.bluesky.token_refresh import (
            BlueskyTokenRefreshTransient,
            ensure_bluesky_token_fresh,
        )

        try:
            usable = await ensure_bluesky_token_fresh(connection, db)
        except BlueskyTokenRefreshTransient as exc:
            raise _unavailable_error(connection) from exc
    elif connection.platform == "linkedin":
        from app.services.token_refresh import ensure_linkedin_token_fresh

        usable = await ensure_linkedin_token_fresh(connection, db)
    else:
        return

    if not usable:
        raise _dead_token_error(connection, action)
