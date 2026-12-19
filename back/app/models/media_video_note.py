"""What an uploaded video says and shows, read once (``services/videos/notes.py``).

One row a library file: the read that is running, its answer, or that it failed. The row is the claim that keeps
one file from being read and paid for twice. ``claim_id`` is the running read's own ``assistant_requests`` row
(its credits): a read that lost its claim writes nothing. Deleted with the file.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class MediaVideoNote(Base):
    __tablename__ = "media_video_notes"

    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="CASCADE"), primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )
    #: ``pending`` · ``ready`` · ``failed``
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    claim_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    details: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    on_screen_text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    transcript: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="", server_default="")
    #: False: some of ``transcript`` is the sense in other words, not what was said word for word.
    is_verbatim: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    #: Why the last read failed (``videos.read``'s codes).
    error_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    reader_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (Index("ix_media_video_notes_user_id", "user_id"),)
