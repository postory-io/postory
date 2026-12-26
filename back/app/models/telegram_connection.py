"""Telegram bot connection — one row per Postory user.

A single Telegram chat may be linked to several Postory accounts (e.g. a user
who maintains a personal and a work account both delivered to the same chat),
so ``chat_id`` is indexed but not unique. ``user_id`` stays unique because each
Postory user has at most one active Telegram destination at a time.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class TelegramConnection(Base):
    """A Postory user's Telegram bot connection.

    `is_active` flips to False when the user blocks the bot (detected via the
    `my_chat_member` webhook update, or as a fallback when sendMessage returns
    403 "Forbidden: bot was blocked by the user"). The row stays around so
    re-connecting from the same chat updates it in place. When several rows
    point at the same ``chat_id`` (multi-account), a block or /stop deactivates
    every connection sharing that chat.
    """

    __tablename__ = "telegram_connections"
    # One bot connection a user: the constraint and the index, as the migration built both.
    __table_args__ = (
        UniqueConstraint("user_id", name="telegram_connections_user_id_key"),
        Index("ix_telegram_connections_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    chat_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, index=True
    )
    tg_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tg_username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tg_first_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    connected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    disconnected_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
