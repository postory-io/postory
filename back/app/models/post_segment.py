import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class PostSegment(Base):
    """An additional part (2..N) of a thread post.

    Part 1 of a thread lives on ``Post.content``; parts 2..N are stored here,
    ordered by ``position`` (1-indexed). A single (non-thread) post has zero
    segments, so every existing single-post read path stays unchanged.
    """

    __tablename__ = "post_segments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("posts.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Seconds to wait after the previous part went out before this one is sent.
    # NULL: straight after it.
    # The publisher waits on a cursor, never in a worker
    # (``tasks/publisher/chain.py``); ``services/post_plan.py`` reads it.
    delay_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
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

    # Per-part media for this thread part (post_media rows whose segment_id
    # points here). Deleting the segment cascades its media (DB + ORM).
    media = relationship(
        "PostMedia",
        primaryjoin="PostSegment.id == PostMedia.segment_id",
        order_by="PostMedia.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )

    __table_args__ = (
        Index("ix_post_segments_post_id", "post_id"),
        UniqueConstraint("post_id", "position", name="uq_post_segments_post_id_position"),
        CheckConstraint(
            "delay_seconds IS NULL OR delay_seconds BETWEEN 60 AND 7200",
            name="ck_post_segments_delay_seconds",
        ),
    )
