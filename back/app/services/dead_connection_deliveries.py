"""Fail due auto deliveries on a connection we already know is dead.

The scheduler's claim query never looked at ``social_connections.token_status``.
So when a token died days before ``scheduled_at`` (the nightly Bluesky sweep, a
Threads token past expiry, an X grant revoked at X), every queued row was still
claimed at its own time, hit the connector's 401/403 gate, failed as an auth
error and produced its own bell row plus Telegram/email. Five posts queued on a
revoked account meant one reconnect alert followed by five separate failure
alerts spread over days, and the Scheduled cards in between said nothing.

They are failed here instead — in one pass, before the claim, with a single alert
per connection per UTC day. Nothing is attempted, so nothing is retried and no
platform is called; the rows stay listed against their posts with a reason and
the usual re-arm actions (re-time, Publish now) once the account is back.

Only rows already due are touched:
future-dated rows stay ``pending`` and publish normally the moment the user
reconnects, which is why this runs at claim time and not when the token dies.

Held, never failed (the claim query holds these too, and a hold must not become a
terminal failure just because the token also happens to be dead):
paused-plan connections, plan-cap-suspended connections, and banned/suspended
owners. Rows on healthy connections are never touched.

Cost: the scan reads COLUMNS, never entities. ``ScheduledPost.post`` is
``lazy="selectin"`` and ``SocialConnection.access_token`` is Fernet-encrypted, so
hydrating a row per due delivery on every 60-second tick would cost a post graph
and a token decrypt each. Only the handful of connections that turn out to be
dead are loaded as objects, for the alert.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import publish_failure_codes as failure_codes
from app.services.cloud_accounts import CLOUD_AUTH
from app.services.x_connector_auth import AUTH_VERSION_OAUTH2

logger = logging.getLogger(__name__)

# Same set the reconnect campaign and the Home reconnect banner use
# (tasks/connection_auth_alerts.DEAD_TOKEN_STATUSES) — a connection in one of
# these cannot publish and only the user can fix it.
DEAD_TOKEN_STATUSES = ("expired", "revoked", "refresh_failed")


def reconnect_reason(handle: str | None, name: str | None = None, words: str | None = None) -> str:
    """``name``: the account's title, for a chat with no @username (Telegram). ``words``: what stands for
    both on a network whose names no stored text may copy (``own_account_words``: privacy §14k)."""
    if words:
        return f"Reconnect {words} to publish."
    return (
        f"Reconnect @{str(handle).lstrip('@')} to publish."
        if handle
        else f"Reconnect {name} to publish."
        if name
        else "Reconnect the account to publish."
    )


#: Platforms whose access token cannot be renewed (no refresh grant for a
#: standard LinkedIn app): past ``token_expires_at`` only a reconnect helps.
EXPIRY_IS_FINAL_PLATFORMS = frozenset({"linkedin"})


def token_lapsed(platform: str | None, token_expires_at: datetime | None, now: datetime | None = None) -> bool:
    """Whether a token that cannot be renewed is past its recorded expiry."""
    if platform not in EXPIRY_IS_FINAL_PLATFORMS or token_expires_at is None:
        return False
    if token_expires_at.tzinfo is None:
        token_expires_at = token_expires_at.replace(tzinfo=timezone.utc)
    return token_expires_at <= (now or datetime.now(timezone.utc))


def needs_reconnect(
    platform: str | None,
    token_status: str | None,
    auth_version: str | None,
    token_expires_at: datetime | None = None,
) -> bool:
    """Whether this connection is known-unable to publish without a reconnect.

    The second clause is the legacy OAuth 1.0a X connection (``x_requires_reauth``):
    the X publish path answers 409 before touching X, so those rows are just as
    dead as an expired token. The third is a LinkedIn token past its expiry
    (:func:`token_lapsed`), dead before anything has marked it.
    """
    if (token_status or "") in DEAD_TOKEN_STATUSES:
        return True
    if token_lapsed(platform, token_expires_at):
        return True
    return platform == "x" and auth_version not in (AUTH_VERSION_OAUTH2, CLOUD_AUTH)


def fail_due_deliveries_on_dead_connections(db, now: datetime) -> int:
    """Fail due auto rows whose connection needs reconnecting. Returns the count."""
    from app.services import plan_limits

    rows = (
        db.query(
            ScheduledPost.id,
            ScheduledPost.user_id,
            SocialConnection.id,
            SocialConnection.platform,
            SocialConnection.platform_username,
            SocialConnection.token_status,
            SocialConnection.auth_version,
            SocialConnection.is_plan_paused,
            SocialConnection.token_expires_at,
        )
        .join(
            SocialConnection,
            SocialConnection.id == ScheduledPost.social_connection_id,
        )
        .join(User, User.id == ScheduledPost.user_id)
        .filter(
            ScheduledPost.status == "pending",
            ScheduledPost.mode == "auto",
            ScheduledPost.scheduled_at <= now,
            User.status.notin_(("banned", "suspended")),
        )
        .all()
    )
    if not rows:
        return 0

    # {(user_id, connection_id): [row ids]} — one alert per account, however many
    # of its posts came due.
    by_connection: dict = {}
    for (
        sp_id,
        sp_user_id,
        conn_id,
        platform,
        _handle,
        token_status,
        auth_version,
        is_plan_paused,
        token_expires_at,
    ) in rows:
        if is_plan_paused or auth_version == CLOUD_AUTH:  # the cloud sends these, or says why not
            continue
        if not needs_reconnect(platform, token_status, auth_version, token_expires_at):
            continue
        by_connection.setdefault((sp_user_id, conn_id), []).append(sp_id)
    if not by_connection:
        return 0

    # Plan-cap suspension needs the owner; only the affected users are loaded.
    owners = {
        row.id: row
        for row in db.query(User)
        .filter(User.id.in_({user_id for user_id, _c in by_connection}))
        .all()
    }
    suspended_by_user: dict = {}
    for key in list(by_connection):
        user_id, conn_id = key
        owner = owners.get(user_id)
        if owner is None:
            del by_connection[key]
            continue
        suspended = suspended_by_user.get(user_id)
        if suspended is None:
            suspended = plan_limits.suspended_connection_ids(db, owner)
            suspended_by_user[user_id] = suspended
        if conn_id in suspended:
            del by_connection[key]
    if not by_connection:
        return 0

    connections = {
        conn.id: conn
        for conn in db.query(SocialConnection)
        .filter(SocialConnection.id.in_({conn_id for _u, conn_id in by_connection}))
        .all()
    }

    from app.services.networks.registry import own_account_words

    failed = 0
    for (user_id, conn_id), sp_ids in by_connection.items():
        conn = connections.get(conn_id)
        handle = conn.platform_username if conn is not None else None
        name = conn.platform_display_name if conn is not None else None
        platform = conn.platform if conn is not None else None
        failed += (
            db.query(ScheduledPost)
            .filter(ScheduledPost.id.in_(sp_ids))
            .update(
                {
                    ScheduledPost.status: "failed",
                    ScheduledPost.failure_code: failure_codes.AUTH,
                    ScheduledPost.next_retry_at: None,
                    ScheduledPost.last_error: reconnect_reason(handle, name, own_account_words(platform)),
                },
                synchronize_session=False,
            )
        )
    db.commit()
    logger.warning(
        "Failed %d due scheduled post(s) on %d connection(s) that need reconnecting",
        failed,
        len(by_connection),
    )

    # Parent posts keep 'scheduled': a failed row is still active in
    # post_status.ACTIVE_STATUSES, so there is nothing to reconcile.
    from app.services.publish_failure_alert import notify_dead_connection_deliveries

    day = now.strftime("%Y-%m-%d")
    for (user_id, conn_id), sp_ids in by_connection.items():
        conn = connections.get(conn_id)
        if conn is None:
            continue
        try:
            notify_dead_connection_deliveries(
                db,
                user_id=user_id,
                connection=conn,
                count=len(sp_ids),
                day=day,
            )
        except Exception:  # noqa: BLE001 - the rows are already committed
            logger.error(
                "Failed to alert dead-connection deliveries for connection %s",
                conn_id,
                exc_info=True,
            )
    return failed
