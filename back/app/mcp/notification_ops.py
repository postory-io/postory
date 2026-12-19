"""Which emails and Telegram alerts the user gets — the four switches of
Settings → General → Notifications (``NotificationsSettings.tsx`` and
``TelegramChannelCard``), read in ``get_me`` / ``GET /api/v1/me`` and changed by
``update_notification_settings`` / ``PATCH /api/v1/me/notifications``.

The engine is the app's: ``services/email_preferences.apply_preference_updates``
writes the field and its change-history row; ``source`` names the transport
(``mcp`` | ``api``; Postory's chat is ``chat``, the web's ``settings``, and the one reader of the column,
``scripts/newsletter_analyze_extract``, only groups by it).

Model-facing names, one per switch the app shows; the columns no switch shows
(``digest_enabled``, ``retention_enabled``, the pre-split ``alerts_enabled``)
are neither read nor written here.

A read writes nothing: no preferences row means the column defaults
(:func:`_defaults`), as every sender reads a missing row.
"""

from __future__ import annotations

import logging
from typing import Optional

from app.mcp.common import invalid_argument
from app.mcp.gates import require_writer

logger = logging.getLogger(__name__)

#: model-facing name -> ``email_notification_preferences`` column.
SWITCHES: dict[str, str] = {
    "setup_guidance_emails": "onboarding_enabled",
    "problem_alert_emails": "product_alerts_enabled",
    "news_emails": "news_enabled",
    "telegram_alerts": "telegram_enabled",
}

#: How the change history names the transport (``EmailPreferenceChange.source``, 32 chars).
SOURCE_BY_TRANSPORT = {"mcp": "mcp", "rest": "api"}


def _source(caller) -> str:
    """Who changed it, as the history names them: Postory's own chat (``caller.in_app``) is ``chat``."""
    if getattr(caller, "in_app", False):
        return "chat"
    return SOURCE_BY_TRANSPORT.get(getattr(caller, "transport", "mcp"), "mcp")


def _defaults() -> dict[str, bool]:
    """What a user with no preferences row gets: the columns' own defaults."""
    from app.models.email_notification_preferences import EmailNotificationPreferences

    columns = EmailNotificationPreferences.__table__.c
    return {name: bool(columns[column].default.arg) for name, column in SWITCHES.items()}


def block(db, user_id) -> dict:
    """``notifications`` as ``get_me`` and the update answer it: the four switches,
    whether Telegram is linked, and the page that holds them (where the user also
    links Telegram, which no tool does). Reads only."""
    from app.mcp.links import notifications_url
    from app.models.email_notification_preferences import EmailNotificationPreferences
    from app.models.telegram_connection import TelegramConnection

    prefs = (
        db.query(EmailNotificationPreferences)
        .filter(EmailNotificationPreferences.user_id == user_id)
        .first()
    )
    values = (
        {name: bool(getattr(prefs, column)) for name, column in SWITCHES.items()}
        if prefs is not None else _defaults()
    )
    telegram = (
        db.query(TelegramConnection.id)
        .filter(TelegramConnection.user_id == user_id, TelegramConnection.is_active.is_(True))
        .first()
        is not None
    )
    return {**values, "telegram_connected": telegram, "settings_url": notifications_url()}


def read_for_me(caller) -> Optional[dict]:
    """``get_me``'s ``notifications``, or None when it cannot be read: the other
    fields of ``get_me`` never fail for it. The failure still reaches error
    tracking (the logging handler)."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return block(db, caller.user_id)
    except Exception:  # noqa: BLE001 — get_me answers without it
        logger.exception("get_me: notification settings unreadable",
                         extra={"failure_kind": "mcp_notifications_read"})
        return None
    finally:
        db.close()


def update(caller, changes: dict[str, Optional[bool]]) -> dict:
    """Set the switches sent (``None`` = not sent); one already so is a success.
    Answers :func:`block` plus ``changed``, the names this call moved."""
    from app.database import SessionLocal
    from app.services.email_preferences import apply_preference_updates, ensure_preferences

    sent = {name: bool(value) for name, value in changes.items() if value is not None}
    unknown = set(sent) - set(SWITCHES)
    if unknown:  # the tool's and the route's own signatures cannot send one
        raise invalid_argument(f"Unknown switch: {', '.join(sorted(unknown))}.")
    if not sent:
        raise invalid_argument(
            "Nothing to change: send at least one of " + ", ".join(f"`{name}`" for name in SWITCHES) + ".",
        )
    db = SessionLocal()
    try:
        # Notification preferences are a write the app lets a lapsed account make;
        # every other check of the gate stands.
        require_writer(db, caller, read_only_ok=True)
        prefs = ensure_preferences(db, caller.user_id)
        moved = apply_preference_updates(
            db, prefs, {SWITCHES[name]: value for name, value in sent.items()},
            source=_source(caller),
        )
        db.commit()
        columns = {change.preference for change in moved}
        changed = [name for name, column in SWITCHES.items() if column in columns]
        return {**block(db, caller.user_id), "changed": changed}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
