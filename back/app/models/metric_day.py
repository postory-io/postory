"""Daily metric history: one row per post per observed day, one per account per day.

The archive (``x_imported_posts`` / ``x_imported_replies``) and the connection
(``followers_count``) keep only the LATEST counts, so "how did this post grow"
and "how did my followers move" had no answer. These two tables keep one row per
day a number was actually read — by an import, a refresh, a scan or a profile
fetch that already happened; nothing here makes a provider call
(``services/x_data/metric_days.py`` is the one writer).

Rows are sparse: a day nobody read the numbers has no row, and readers carry the
last value forward. History starts the day this shipped; the archive cannot
rebuild earlier days (views are kept as a running maximum).

A NULL count means "not read that day" (Bluesky has no views; a payload without
the field), never zero.
"""

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PostMetricDay(Base):
    """A post's or reply's five counts as read on one UTC day."""

    __tablename__ = "post_metric_days"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    social_connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False
    )
    #: ``posts`` | ``replies`` — the archive table the row was read from.
    stream: Mapped[str] = mapped_column(String(8), nullable=False)
    platform_post_id: Mapped[str] = mapped_column(String(100), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    likes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reposts: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    replies: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    quotes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    views: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    #: When the counts were read (the run's start); the latest read of a day wins.
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "social_connection_id", "stream", "platform_post_id", "day",
            name="uq_post_metric_days_post_day",
        ),
        Index("ix_post_metric_days_connection_day", "social_connection_id", "day"),
    )


class AccountMetricDay(Base):
    """An account's audience counts as read on one UTC day."""

    __tablename__ = "account_metric_days"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    social_connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    followers_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    following_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    posts_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("social_connection_id", "day", name="uq_account_metric_days_connection_day"),
    )
