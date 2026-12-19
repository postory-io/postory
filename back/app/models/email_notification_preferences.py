import secrets
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class EmailNotificationPreferences(Base):
    """Per-user email notification preferences."""

    __tablename__ = "email_notification_preferences"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    # Category toggles — one per marketing stream. "onboarding" doubles as
    # the onboarding & tips category for backward compat with old
    # unsubscribe links.
    onboarding_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    digest_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    alerts_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    # New split. ``alerts_enabled`` remains as a compatibility gate until the
    # lifecycle registry moves campaigns onto these independent streams.
    product_alerts_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    retention_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    # Hand-written newsletters/announcements. Its own category so
    # muting the newsletter can never also mute account alerts.
    news_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    # Legacy columns kept for migration compatibility
    welcome_enabled: Mapped[bool] = mapped_column(default=True, nullable=False)
    onboarding_nudge_enabled: Mapped[bool] = mapped_column(default=True, nullable=False)
    inactive_reminder_enabled: Mapped[bool] = mapped_column(default=True, nullable=False)
    re_engagement_enabled: Mapped[bool] = mapped_column(default=True, nullable=False)
    nudge_no_connector_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    first_post_win_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    # Master toggle: mirror in-app notifications to the user's connected
    # Telegram bot. No-op when there is no active TelegramConnection row.
    telegram_enabled: Mapped[bool] = mapped_column(
        default=True, nullable=False, server_default="true",
    )
    unsubscribe_token: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
        default=lambda: secrets.token_urlsafe(32),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
