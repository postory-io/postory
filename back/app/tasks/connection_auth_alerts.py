"""Notify owners when a connected account becomes unusable.

Channel policy: bell + Telegram when connected, email otherwise.
"""

import logging

from celery import shared_task
from sqlalchemy import or_, text
from sqlalchemy.orm import Session, load_only

from app.database import SessionLocal, engine
from app.models.notification import Notification
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import notifications
from app.services.cloud_accounts import held_here
from app.services.networks.registry import PROVIDERS, limited_use, own_account_words
from app.services.lifecycle_emails.connection_auth import connection_auth_context
from app.services.lifecycle_emails.sender import send_event_campaign_sync
from app.services.task_heartbeat import record_heartbeat
from app.services.telegram_channel import telegram_channel_open

logger = logging.getLogger(__name__)

TASK_NAME = "app.tasks.connection_auth_alerts.send_connection_auth_alerts"
CAMPAIGN_KEY = "connection_auth_expired"
# Reuse the existing account-problem notification stream so this backend-only
# change preserves the frozen FE/BE notification-type contract.
NOTIFICATION_TYPE = "auto_run_issue"
DEAD_TOKEN_STATUSES = ("expired", "revoked", "refresh_failed")


def platform_label(platform: str | None) -> str | None:
    """The network's name in a sentence, from its registry entry; None off the
    registry (no alert for a platform Postory has no provider for)."""
    provider = PROVIDERS.get(platform or "")
    return provider.network_name if provider is not None else None

_LOCK = text("SELECT pg_advisory_lock(hashtextextended(:key, 0))")
_UNLOCK = text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))")
# The scan loads only what an episode reads. A whole SocialConnection row carries
# the last_posts / last_replies JSON (up to 1.2 MB a row): 516 dead-token rows in
# dev decoded past 550 MB inside `.all()` and the worker child was SIGKILLed at
# its 1g cap on every 5-min pass.
_SCAN_COLUMNS = (
    SocialConnection.id,
    SocialConnection.user_id,
    SocialConnection.platform,
    SocialConnection.platform_username,
    SocialConnection.token_status,
    SocialConnection.token_refreshed_at,
    SocialConnection.created_at,
)


def _episode_key(connection: SocialConnection) -> str:
    anchor = connection.token_refreshed_at or connection.created_at
    stamp = anchor.isoformat() if anchor is not None else "legacy"
    return f"{connection.id}:{stamp}"


def _row_reached_telegram(db: Session, user_id, episode: str) -> bool:
    """Whether the episode's existing bell row was mirrored to Telegram."""
    data = (
        db.query(Notification.data)
        .filter(
            Notification.user_id == user_id,
            Notification.type == NOTIFICATION_TYPE,
            Notification.dedup_key == episode,
        )
        .scalar()
    )
    return isinstance(data, dict) and data.get("telegram_delivered") is True


def notify_connection_auth_episode(
    db: Session, user: User, connection: SocialConnection
) -> bool:
    """Produce the bell (+ Telegram) or email for one connection-auth episode.

    Returns True only when an email was accepted. Telegram when connected, email
    otherwise: the email is skipped only while the episode's row reached Telegram
    (stamped ``telegram_delivered``) AND the channel is still open. A row written
    while Telegram was closed, or whose channel has since closed, falls back to
    the email; its event key keeps that one-per-episode.
    """
    if not user.is_admitted or user.status != "active":
        return False
    label = platform_label(connection.platform)
    if label is None:
        return False
    episode = _episode_key(connection)
    handle = (connection.platform_username or label).lstrip("@")
    # "@handle" only where the network's handle is one: a Facebook Page or a
    # LinkedIn member is named bare (the registry's ``handle_prefix``).
    prefix = PROVIDERS[connection.platform].handle_prefix
    # A YouTube channel is never named in the row or the letter (privacy §14k):
    # "your YouTube channel", bare, and no handle in ``data``.
    own_words = own_account_words(connection.platform)
    if own_words:
        handle, prefix = own_words, ""
    # A ``limited_use`` network's channel whose grant ended is removed within hours
    # (``youtube_data``): the notice says so, its own episode beside an "expired" one.
    removed = limited_use(connection.platform) and connection.token_status == "revoked"
    if removed:
        episode = f"{episode}:removed"
    lock_key = f"{CAMPAIGN_KEY}:{episode}"
    # Pin the session-level lock to its own physical connection. The ORM session
    # commits during bell/tracking writes and may return its connection to the
    # pool; using it for the lock would let unlock run on another connection.
    lock_connection = engine.connect()
    locked = False
    try:
        lock_connection.execute(_LOCK, {"key": lock_key})
        locked = True
        # Telegram gets the bell mirror only on a fresh insert, so the stamp
        # records whether THIS episode's row actually reached Telegram.
        telegram_open = telegram_channel_open(db, user.id)
        notif = notifications.upsert(
            db,
            user.id,
            type=NOTIFICATION_TYPE,
            dedup_key=episode,
            title=f"{label} channel removed" if removed else f"Reconnect {label} account",
            body=(
                f"Postory's access to {handle} was removed at Google, so Postory removes the "
                "channel and its data. Its scheduled posts go to Drafts. Connect it again in Channels."
                if removed else
                f"Postory can no longer access {prefix}{handle}. Reconnect the "
                "account to keep using it in Postory."
            ),
            data={
                "social_connection_id": str(connection.id),
                "platform": connection.platform,
                "handle": None if own_words else handle,
                "kind": "connection_auth",
                "cta": "/settings/channels" if removed else "/accounts",
                "telegram_delivered": telegram_open,
                "i18n": notifications.i18n("connection_removed", platform=label) if removed else notifications.i18n(
                    "connection_auth", platform=label,
                    handle=None if own_words else handle, handle_prefix=prefix,
                ),
            },
        )
        if telegram_open and (
            notif is not None or _row_reached_telegram(db, user.id, episode)
        ):
            return False
        if not user.is_email_verified:  # works unconfirmed: the bell tells them, no letter goes
            return False
        return send_event_campaign_sync(
            db,
            user,
            CAMPAIGN_KEY,
            connection_auth_context(
                platform_label=label,
                handle=handle,
                handle_prefix=prefix,
                removed=removed,
            ),
            dedup_id=episode,
        )
    finally:
        try:
            if locked:
                try:
                    unlocked = lock_connection.execute(
                        _UNLOCK, {"key": lock_key}
                    ).scalar_one()
                    if unlocked is not True:
                        raise RuntimeError(
                            "connection-auth advisory lock was not owned"
                        )
                except Exception:
                    # Never return the exact physical connection that may still
                    # own this session-level lock to the pool.
                    logger.error(
                        "Failed to release connection-auth delivery lock",
                        exc_info=True,
                        extra={
                            "failure_kind": "connection_auth_lock_release_failed"
                        },
                    )
                    lock_connection.invalidate()
        finally:
            lock_connection.close()


def _mark_lapsed_linkedin(db: Session) -> None:
    """A LinkedIn token has no refresh grant: past its expiry it is dead, so the
    pass marks it and the scan below alerts its owner (one episode). A failure
    here is logged and never stops the scan of what is already marked."""
    from app.services.token_refresh import expire_lapsed_linkedin_tokens

    try:
        expire_lapsed_linkedin_tokens(db)
    except Exception:
        db.rollback()
        logger.error(
            "Could not mark lapsed LinkedIn tokens expired",
            exc_info=True,
            extra={"failure_kind": "linkedin_token_expiry_mark_failed"},
        )


@shared_task(name=TASK_NAME, ignore_result=True)
def send_connection_auth_alerts() -> dict[str, int]:
    """Alert once per dead-token episode; deleted rows never qualify.

    The bell upsert deduplicates independently. A Telegram-covered episode makes
    no email attempt on any pass. Otherwise the email is retried on each monitor
    pass until the tracked campaign records acceptance, then its event key makes
    later passes a no-op. ``sent`` counts accepted emails only.

    Every execution, no-op passes included, writes the ``TASK_NAME`` heartbeat
    so the email sentinel can prove the beat entry fires. A failed scan is still
    logged and returns as before; its heartbeat records ok=False with the error.
    """
    sent = 0
    heartbeat_error: str | None = None
    try:
        db = SessionLocal()
        try:
            _mark_lapsed_linkedin(db)
            rows = (
                db.query(SocialConnection, User)
                .options(load_only(*_SCAN_COLUMNS))
                .join(User, User.id == SocialConnection.user_id)
                .filter(
                    SocialConnection.platform.in_(tuple(PROVIDERS)),
                    SocialConnection.token_status.in_(DEAD_TOKEN_STATUSES),
                    held_here(),  # Postory Cloud writes to the user of its accounts itself
                    or_(User.is_email_verified, User.admitted_unconfirmed),
                    User.status == "active",
                )
                .all()
            )
            for connection, user in rows:
                try:
                    accepted = notify_connection_auth_episode(db, user, connection)
                    if accepted:
                        sent += 1
                except Exception:
                    db.rollback()
                    logger.error(
                        "Failed to notify connection owner (connection=%s)",
                        connection.id,
                        exc_info=True,
                        extra={"failure_kind": "connection_auth_alert_failed"},
                    )
            return {"sent": sent}
        except Exception as exc:
            heartbeat_error = f"{type(exc).__name__}: {exc}"
            db.rollback()
            logger.error("Connection auth alert scan failed", exc_info=True)
            return {"sent": sent}
        finally:
            db.close()
    except Exception as exc:
        # Only a session that cannot open/close lands here; it re-raises as
        # before — the heartbeat records, it does not absorb.
        heartbeat_error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        record_heartbeat(
            TASK_NAME, ok=heartbeat_error is None, error=heartbeat_error
        )
