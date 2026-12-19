"""Reliable AT Protocol OAuth token rotation for Bluesky connections."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import or_

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.access import connection_maintenance_eligible
from app.services.loop_safe_locks import run_coroutine_blocking, run_off_loop

logger = logging.getLogger(__name__)

# Bluesky access tokens live around 60 minutes. Authenticated actions refresh
# just-in-time with 40 minutes of runway; the long-lived refresh grant itself is
# maintained separately for entitled accounts.
BLUESKY_REFRESH_BUFFER_SECONDS = 2400
# Was 7 days, which sat exactly on the auth server's session-inactivity window:
# rotation raced the expiry and lost about half the time (`invalid_grant`).
# A cold session is unrecoverable — the user must reconnect — so rotate with
# margin instead of at the boundary. Keep this well under a week.
BLUESKY_BACKGROUND_CADENCE_DAYS = 3


class BlueskyTokenRefreshTransient(Exception):
    """The auth server was unreachable, but the OAuth session may still be valid."""

    def __init__(self, connection_id):
        self.connection_id = connection_id
        super().__init__(
            f"transient Bluesky token refresh failure for connection {connection_id}"
        )


def _token_error(exc: httpx.HTTPStatusError) -> str | None:
    try:
        body = exc.response.json()
    except Exception:
        return None
    return body.get("error") if isinstance(body, dict) else None


async def refresh_bluesky_token(connection: SocialConnection) -> dict | None:
    """Rotate a Bluesky DPoP token pair.

    ``{"dead": True}`` means the refresh grant itself was rejected. ``None``
    means a transient/server/configuration failure and must not expire the
    user's connection.
    """
    from app.services.bluesky import oauth
    from app.services.bluesky.core import (
        _client_id_and_redirect,
        _client_secret_jwk,
        _load_auth_meta,
        _session_user,
    )

    try:
        user = _session_user(connection)
        if not user.get("refresh_token") or not user.get("dpop_private_jwk"):
            return {"dead": True}
        client_id, _ = _client_id_and_redirect()
        issuing_client_id = _load_auth_meta(connection).get("client_id")
        if issuing_client_id and issuing_client_id != client_id:
            # The grant belongs to another OAuth client: a worktree stack's
            # loopback client (its port is in the client_id) sharing the dev DB,
            # or a changed BLUESKY_CLIENT_ID in production. The issuer would answer
            # invalid_grant and the single-use refresh token would be spent, so
            # make no call and keep the row valid. ERROR so a prod client change
            # shows on every row instead of as silent expiries.
            logger.error(
                "Bluesky refresh skipped for connection %s: grant issued to another OAuth client",
                connection.id,
                extra={
                    "failure_kind": "bluesky_client_mismatch",
                    "connection_id": str(connection.id),
                    "user_id": str(connection.user_id),
                    "platform": "bluesky",
                },
            )
            return None
        client_secret = _client_secret_jwk()
        tokens, dpop_authserver_nonce = await asyncio.to_thread(
            oauth.refresh_token_request,
            user,
            client_id,
            client_secret,
        )
        return {
            "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token") or user["refresh_token"],
            "expires_in": int(tokens.get("expires_in") or 3600),
            "dpop_authserver_nonce": dpop_authserver_nonce,
            "dpop_private_jwk": user["dpop_private_jwk"],
            # A legacy row with none recorded gets this one: it just proved it
            # owns the grant.
            "client_id": client_id,
        }
    except httpx.HTTPStatusError as exc:
        # AT Protocol refresh tokens are single-use. ``invalid_grant`` is the
        # issuer's terminal signal that this connection can no longer rotate.
        # Other 4xx responses can be client-key or server configuration issues,
        # so reconnecting one user would not solve them.
        if exc.response.status_code in (400, 401) and _token_error(exc) == "invalid_grant":
            # ERROR, not INFO: this is terminal — the connection is dead until
            # the user manually reconnects, and nothing notifies them. If the
            # OAuth client config itself breaks, one Beat sweep kills EVERY
            # Bluesky connection this way. Per-connection and rare, so bounded
            # volume. X's identical rejection is already visible.
            logger.error(
                "Bluesky refresh grant expired/revoked for connection %s",
                connection.id,
                extra={
                    "failure_kind": "bluesky_grant_dead",
                    "connection_id": str(connection.id),
                    # The Beat sweep has no request context, so without this the
                    # event lands on "server" and the affected account is
                    # invisible — the whole point is knowing WHO must reconnect.
                    "user_id": str(connection.user_id),
                    "platform": "bluesky",
                },
            )
            return {"dead": True}
        logger.error(
            "Bluesky token refresh HTTP error for connection %s",
            connection.id,
            exc_info=True,
        )
        return None
    except Exception:
        logger.error(
            "Bluesky token refresh error for connection %s",
            connection.id,
            exc_info=True,
        )
        return None


async def ensure_bluesky_token_fresh(
    conn: SocialConnection, db, *, force: bool = False
) -> bool:
    """Ensure a usable access token, serializing single-use token rotation.

    Lock, rotation and commit share one worker thread (`_rotate_under_row_lock`):
    the row lock spans the provider call exactly as before, but neither the holder
    nor a concurrent waiter ever blocks the event loop.
    """
    if not conn.access_token:
        return False
    if conn.token_status in ("expired", "refresh_failed"):
        return False

    now = datetime.now(timezone.utc)
    buffer = timedelta(seconds=BLUESKY_REFRESH_BUFFER_SECONDS)
    if not force and conn.token_expires_at and conn.token_expires_at > now + buffer:
        return True
    # A row lock held across an on-loop await freezes the worker (see db_locks.py).
    return await run_off_loop(_rotate_under_row_lock, conn, db, buffer, force)


def _rotate_under_row_lock(conn: SocialConnection, db, buffer: timedelta, force: bool) -> bool:
    """ensure_bluesky_token_fresh's slow path, in a worker thread; the call gets a private loop."""
    # Refresh tokens rotate and are generally single-use. Re-read under a row
    # lock so concurrent scheduled/manual publishes cannot redeem the same one.
    db.refresh(conn, with_for_update=True)
    now = datetime.now(timezone.utc)
    if not force and conn.token_expires_at and conn.token_expires_at > now + buffer:
        db.commit()
        return True

    if not conn.refresh_token:
        if conn.token_expires_at and conn.token_expires_at > now:
            db.commit()
            return True
        conn.token_status = "expired"
        db.commit()
        return False

    result = run_coroutine_blocking(refresh_bluesky_token, conn)
    if result is None:
        if conn.token_expires_at and conn.token_expires_at > now:
            db.commit()
            logger.warning(
                "Bluesky refresh transient-failed for %s; keeping valid access token",
                conn.id,
            )
            return True
        db.rollback()
        raise BlueskyTokenRefreshTransient(conn.id)

    if result.get("dead"):
        conn.token_status = "expired"
        db.commit()
        return False

    from app.services.bluesky.core import _dump_auth_meta, _load_auth_meta

    meta = _load_auth_meta(conn)
    meta["dpop_authserver_nonce"] = (
        result.get("dpop_authserver_nonce")
        or meta.get("dpop_authserver_nonce")
        or ""
    )
    if result.get("dpop_private_jwk"):
        meta["dpop_private_jwk"] = result["dpop_private_jwk"]
    if result.get("client_id"):
        meta["client_id"] = result["client_id"]
    conn.platform_auth_meta = _dump_auth_meta(meta)
    conn.access_token = result["access_token"]
    if result.get("refresh_token"):
        conn.refresh_token = result["refresh_token"]
    conn.token_expires_at = now + timedelta(seconds=result["expires_in"])
    conn.token_refreshed_at = now
    conn.token_status = "valid"
    db.commit()
    logger.info("Refreshed Bluesky token for connection %s", conn.id)
    return True


async def refresh_all_bluesky_tokens(db) -> None:
    """Rotate due Bluesky sessions only for trialing/paid account owners."""
    now = datetime.now(timezone.utc)
    due_before = now - timedelta(days=BLUESKY_BACKGROUND_CADENCE_DAYS)
    connections = (
        db.query(SocialConnection, User)
        .join(User, User.id == SocialConnection.user_id)
        .filter(
            SocialConnection.platform == "bluesky",
            SocialConnection.access_token.isnot(None),
            SocialConnection.refresh_token.isnot(None),
            or_(
                SocialConnection.token_refreshed_at.is_(None),
                SocialConnection.token_refreshed_at <= due_before,
            ),
            or_(
                SocialConnection.token_status.is_(None),
                SocialConnection.token_status == "valid",
            ),
        )
        .all()
    )
    if connections:
        logger.info(
            "Background sweep: %d Bluesky tokens to refresh",
            len(connections),
        )

    for connection, user in connections:
        try:
            # Billing can change after candidate selection. Re-check immediately
            # before the provider call so cancellation stops maintenance at once.
            db.refresh(user)
            if not connection_maintenance_eligible(user):
                continue
            await ensure_bluesky_token_fresh(connection, db)
        except BlueskyTokenRefreshTransient:
            # The next sweep or publish retries. Never force a reconnect because
            # one auth server or custom PDS was temporarily unavailable.
            logger.warning(
                "Background Bluesky refresh transient-failed for connection %s",
                connection.id,
            )
        except Exception:
            # One unhealthy connection must never abort the sweep — the rest of
            # the accounts would silently stop rotating until someone noticed a
            # failed publish, which is the exact failure this sweep prevents.
            logger.exception(
                "Background Bluesky refresh errored for connection %s",
                connection.id,
            )
            db.rollback()
