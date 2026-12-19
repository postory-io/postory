"""What ``GET /api/v1/me`` answers in every edition."""

from __future__ import annotations

from typing import Optional

from pydantic import Field

from app.api.routes.v1._common import Answer


class KeyInfo(Answer):
    name: Optional[str] = None
    kind: Optional[str] = None


class NotificationSettings(Answer):
    """The four switches of Settings → Notifications in Postory."""

    setup_guidance_emails: bool = Field(description="Setup tips and connection help emails.")
    problem_alert_emails: bool = Field(
        description="Emails about the user's own account: a post that failed to publish, an account to reconnect "
        "or ready after connecting, media library space and file deletions, payment problems.",
    )
    news_emails: bool = Field(description="Postory news and announcements.")
    telegram_alerts: bool = Field(
        description="Every in-app notification also sent to the linked Telegram chat; with it on and Telegram "
        "linked, a failed post and an account to reconnect go there instead of email.",
    )
    telegram_connected: bool = Field(description="Whether the user linked Postory's Telegram bot.")
    settings_url: str = Field(description="The page in Postory with these switches, where the user links Telegram.")


class MeBase(Answer):
    user_id: str
    scopes: list[str]
    #: The user's IANA timezone (UTC when none is saved): every
    #: ``scheduled_at_local`` is at its offset (``mcp/user_time.py``).
    timezone: str
    key: Optional[KeyInfo] = None
    #: Null only when they could not be read this time.
    notifications: Optional[NotificationSettings] = None
