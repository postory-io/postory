"""Probe the other rows of an X account after a new link.

X keeps one live OAuth 2.0 grant per X account per client app: a new
link of the same X account revokes the older grant's refresh token. The ownership
guard (social_account_ownership.py) keeps a normal user from holding an X account
on two Postory users, but ``ownership_exempt`` rows (``social_account_ownership_exempt``)
may — and the older row then reads ``valid`` while dead until a publish fails.

After a link, each sibling row (same X account, another row, OAuth 2.0, ``valid``,
with a refresh token) gets one forced refresh — after a read-only "Continue with X"
too, which stores no row of its own (``connection_id`` None: every row of the
account is a sibling; INFRA browser-7c0cf29a) — through the shared row-locked path:
X's answer decides. Dead → ``expired`` (and the connection_auth_alerts scan tells
its owner to reconnect); a rotated token is saved; a transient answer changes
nothing. Runs as a BackgroundTask with its own session; never raises.
"""

import logging
from datetime import timedelta
from uuid import UUID

from sqlalchemy.orm import load_only

from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.services.loop_safe_locks import run_off_loop
from app.services.token_refresh import (
    X_REFRESH_BUFFER_SECONDS,
    XTokenRefreshTransient,
    _refresh_x_under_row_lock,
)
from app.services.x_connector_auth import AUTH_VERSION_OAUTH2

logger = logging.getLogger(__name__)

# Only what the refresh reads and writes: never last_posts / last_replies (up to
# 1.2 MB a row).
_PROBE_COLUMNS = (
    SocialConnection.id,
    SocialConnection.user_id,
    SocialConnection.platform,
    SocialConnection.auth_version,
    SocialConnection.access_token,
    SocialConnection.refresh_token,
    SocialConnection.token_expires_at,
    SocialConnection.token_refreshed_at,
    SocialConnection.token_status,
    SocialConnection.granted_scopes,
)


def _siblings(db, connection_id: UUID | None, platform_user_id: str) -> list[SocialConnection]:
    q = (
        db.query(SocialConnection)
        .options(load_only(*_PROBE_COLUMNS))
        .filter(
            SocialConnection.platform == "x",
            SocialConnection.platform_user_id == platform_user_id,
            SocialConnection.auth_version == AUTH_VERSION_OAUTH2,
            SocialConnection.token_status == "valid",
            SocialConnection.refresh_token.isnot(None),
        )
    )
    if connection_id is not None:
        q = q.filter(SocialConnection.id != connection_id)
    return q.all()


async def probe_x_sibling_grants(connection_id: UUID | None, platform_user_id: str | None) -> None:
    """Force one refresh of every live-looking sibling row of a just-linked X account.

    ``connection_id`` is the new link's own row, never probed; None when the new
    grant made no row (a read-only sign-in), so every row of the account is probed.
    """
    if not platform_user_id:
        return
    db = None
    try:
        db = SessionLocal()
        siblings = _siblings(db, connection_id, platform_user_id)
        db.commit()  # end the read transaction before any row lock or token call
        for sibling in siblings:
            try:
                alive = await run_off_loop(
                    _refresh_x_under_row_lock,
                    sibling,
                    db,
                    timedelta(seconds=X_REFRESH_BUFFER_SECONDS),
                    force=True,
                )
                logger.info(
                    "X sibling grant probe: connection %s (new link %s) %s",
                    sibling.id, connection_id, "alive" if alive else "dead",
                )
            except XTokenRefreshTransient:
                pass  # X unreachable; the row keeps its state, the lazy path retries
            except Exception:
                db.rollback()
                logger.exception(
                    "X sibling grant probe failed for connection %s", sibling.id
                )
    except Exception:
        logger.exception("X sibling grant probe failed for new link %s", connection_id)
        if db is not None:
            db.rollback()
    finally:
        if db is not None:
            db.close()
