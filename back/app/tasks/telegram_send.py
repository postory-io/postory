"""Celery task: mirror an in-app notification to the user's Telegram bot.

Enqueued from ``app.services.notifications.upsert`` immediately after a new
notification row is committed. Idempotent enough — if the worker dies before
sending, Celery retries; if the message goes out twice, the user gets two
nudges, which is far better than missing one. Real dedup happens upstream at
the notifications layer.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from celery import shared_task

# Read by the re-exported renderers through THIS module in tests
# (`monkeypatch.setattr(ts.settings, "frontend_url", ...)`), so the name
# stays bound here even though nothing in this file reads it directly.
from app.config import settings  # noqa: F401
from app.database import SessionLocal
from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.social_connection import SocialConnection
from app.models.telegram_connection import TelegramConnection
from app.models.user import User
from app.services import telegram as tg
from app.services.email import should_send_email
from app.services.networks.registry import shareable_handle


logger = logging.getLogger(__name__)


# The message itself is ``telegram_message.py`` — pure text, no IO (that module's
# docstring says why the seam is there). Re-exported here because the tests and
# every caller read these names from this module.
from app.tasks.telegram_message import (  # noqa: F401
    NOT_PUSHED,
    _CTA_PATH_MAX,
    _CTA_PATH_RE,
    _DEFAULT_CTA_PATH,
    _EXTERNAL_URL_PLATFORMS,
    _EXTERNAL_URL_MAX,
    _PLATFORM_LABEL,
    _PLATFORM_PROFILE_URL,
    _TYPE_CTA_PATH,
    _TYPE_ICON,
    _TYPE_LABEL,
    _cta_path,
    _format_account_line,
    _format_message,
    _platform_label,
    _platform_profile_url,
    _stored_cta_path,
    _stored_external_url,
)


@shared_task(
    name="app.tasks.telegram_send.send_telegram_notification",
    bind=True,
    max_retries=5,
    default_retry_delay=30,
    ignore_result=True,
    autoretry_for=(),  # we handle retry manually so we can use retry_after
)
def send_telegram_notification(
    self,
    user_id: str,
    notif_type: str,
    title: str,
    body: Optional[str] = None,
    data: Optional[dict[str, Any]] = None,
) -> dict:
    """Send one Telegram message mirroring an in-app notification."""
    db = SessionLocal()
    try:
        # Dev-environment guard: mirror the email allowlist so a local machine
        # connected to a prod-like DB dump can't push Telegram pings to real users.
        user = db.query(User).filter(User.id == user_id).first()
        if user is None:
            return {"skipped": "no_user"}
        if not should_send_email(user.email):
            return {"skipped": "dev_allowlist"}

        # Per-user toggle
        prefs = (
            db.query(EmailNotificationPreferences)
            .filter(EmailNotificationPreferences.user_id == user_id)
            .first()
        )
        if prefs is not None and not prefs.telegram_enabled:
            return {"skipped": "telegram_disabled"}

        conn = (
            db.query(TelegramConnection)
            .filter(
                TelegramConnection.user_id == user_id,
                TelegramConnection.is_active.is_(True),
            )
            .first()
        )
        if conn is None:
            return {"skipped": "no_connection"}

        # When the recipient chat is shared with other Postory accounts, label
        # the message with the user's email so the reader can tell which Postory
        # login the notification is about — names can collide and aren't always
        # set, the email is the unambiguous identifier.
        shared_chat = (
            db.query(TelegramConnection)
            .filter(
                TelegramConnection.chat_id == conn.chat_id,
                TelegramConnection.is_active.is_(True),
                TelegramConnection.user_id != user_id,
            )
            .first()
            is not None
        )
        account_label: Optional[str] = None
        if shared_chat:
            account_label = user.email or None

        # Resolve social-account info from the connection if the producer
        # didn't pre-fill it. Older queued notifications and any future
        # call sites that forget the fields still get a populated header.
        data = data or {}
        social_conn_id = data.get("social_connection_id")
        if social_conn_id and not (
            data.get("social_connection_platform")
            or data.get("social_connection_username")
        ):
            try:
                social_conn = (
                    db.query(SocialConnection)
                    .filter(SocialConnection.id == social_conn_id)
                    .first()
                )
            except Exception:
                social_conn = None
            if social_conn is not None and social_conn.user_id == user.id:
                data["social_connection_platform"] = social_conn.platform
                # Never a ``limited_use`` network's handle (privacy §14k): a
                # YouTube row carries only the connection id, and
                # ``forget_revoked`` leaves ``platform_username`` on the row.
                data["social_connection_username"] = shareable_handle(
                    social_conn.platform, social_conn.platform_username
                )

        text = _format_message(title, body, notif_type, data, account_label)
        result = tg.send_message_sync(conn.chat_id, text)

        now = datetime.now(timezone.utc)

        if isinstance(result, tg.SendOk):
            conn.last_sent_at = now
            conn.last_error = None
            db.commit()
            return {"sent": True}

        if isinstance(result, tg.SendRateLimited):
            # Honor Telegram's backoff.
            raise self.retry(countdown=result.retry_after + 1)

        if isinstance(result, tg.SendBlocked):
            conn.is_active = False
            conn.disconnected_at = now
            conn.last_error = result.description
            db.commit()
            logger.info(
                "Telegram connection deactivated after sendMessage blocked: user=%s desc=%s",
                user_id,
                result.description,
            )
            return {"deactivated": True, "reason": result.description}

        conn.last_error = result.description[:500]
        db.commit()
        if 400 <= result.status_code < 500:
            # Telegram refused this request (a vanished chat is one: its 400 has
            # no code of its own) — a retry sends the same refusal.
            logger.warning(
                "Telegram sendMessage refused user=%s status=%s desc=%s",
                user_id,
                result.status_code,
                result.description,
            )
            return {"sent": False, "status": result.status_code}
        # SendError — transient. Exponential backoff (default_retry_delay=30 → 30, 60, 120, ...).
        logger.error(
            "Telegram sendMessage error user=%s status=%s desc=%s",
            user_id,
            result.status_code,
            result.description,
        )
        raise self.retry(
            countdown=min(30 * (2 ** self.request.retries), 600),
            exc=RuntimeError(result.description),
        )
    finally:
        db.close()


def enqueue_notification(
    user_id: str,
    notif_type: str,
    title: str,
    body: Optional[str] = None,
    data: Optional[dict[str, Any]] = None,
) -> None:
    """Safe enqueue helper — swallow broker errors so we never break the caller.

    The in-app notification has already been committed; a Telegram delivery
    failure must not bubble up to the request that triggered it.
    """
    if notif_type in NOT_PUSHED:
        return
    try:
        send_telegram_notification.delay(
            str(user_id), notif_type, title, body, data
        )
    except Exception:
        logger.error(
            "Failed to enqueue send_telegram_notification (user=%s type=%s)",
            user_id,
            notif_type,
            exc_info=True,
            extra={
                "failure_kind": "telegram_enqueue_failed",
                "user_id": str(user_id),
            },
        )
