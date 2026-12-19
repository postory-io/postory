"""The one channel check for "Telegram when connected, email otherwise"."""

from uuid import UUID

from sqlalchemy.orm import Session

from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.telegram_connection import TelegramConnection


def telegram_channel_open(db: Session, user_id: UUID, prefs=None) -> bool:
    """True when a Telegram message enqueued now can actually reach the user.

    Mirrors the two gates of ``tasks/telegram_send.send_telegram_notification``:
    the Telegram toggle is not off (a missing prefs row reads as enabled there,
    so it does here) AND an active ``TelegramConnection`` exists. ``prefs`` is
    the caller's already-loaded ``EmailNotificationPreferences`` row; when None
    it is loaded here. The bell row is not a delivery, so this is the strongest
    synchronous statement available about the Telegram fan-out.
    """
    if prefs is None:
        prefs = (
            db.query(EmailNotificationPreferences)
            .filter(EmailNotificationPreferences.user_id == user_id)
            .first()
        )
    if prefs is not None and not prefs.telegram_enabled:
        return False
    return (
        db.query(TelegramConnection.id)
        .filter(
            TelegramConnection.user_id == user_id,
            TelegramConnection.is_active.is_(True),
        )
        .first()
        is not None
    )
