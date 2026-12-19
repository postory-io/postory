import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PostMedia(Base):
    """Media attachment for a post (image or video)."""

    __tablename__ = "post_media"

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
    # Which thread part this media belongs to. NULL = part 1 (the parent post);
    # set = that segment (part 2..N). post_id always points at the parent post.
    segment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("post_segments.id", ondelete="CASCADE"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )
    r2_key: Mapped[str] = mapped_column(Text, nullable=False)
    public_url: Mapped[str] = mapped_column(Text, nullable=False)
    media_type: Mapped[str] = mapped_column(String(20), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending"
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # True while the row belongs to a thread part that exists only in the
    # composer (a new, unsaved part). ``segment_id`` is NULL then,
    # yet the row is on NO part: every reader that groups media by part skips it
    # (``Post.media``, ``unplaced_excluded``), until a save lists its id
    # (``posts.parts.apply_thread_parts`` clears it) — else the hourly sweep drops
    # it after ``UNPLACED_TTL`` (``media_cleanup``). Never sent.
    unplaced: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Why a ``removed`` row lost its file: "retention" when the user's media
    # auto-delete took it (``media_retention``), None otherwise. The row stays
    # as the post's placeholder; preflight refuses to send a post holding one.
    removed_reason: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    # What a video's moov box says, read once at confirm
    # (services/media_video.py). NULL for images, for a file whose moov could
    # not be read, and for rows confirmed before 2026-11-13: an absent fact
    # skips its platform check, never fails it. Width/height are as displayed
    # (a 90/270 degree rotation matrix swaps them); frame_rate is the video
    # track's average.
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    frame_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    uploaded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Alt text sent with the file (X media metadata, Bluesky image ``alt``,
    # Threads ``alt_text``); NULL = none. Capped at ALT_TEXT_MAX
    # (services/media_library), which every network accepts.
    alt_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # The library file this attachment was copied from or into (models/
    # media_asset.py): the library's usage count and the expired tile's Restore
    # from library read it. Always a live file or NULL: deleting the file
    # unlinks it. The post holds its own object either way.
    asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("media_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    # The row a server-side copy was made from (``services/media.copy_post_media``);
    # NULL for an upload. No foreign key: the source may be deleted first.
    copied_from_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("ix_post_media_post_id", "post_id"),
        Index("ix_post_media_segment_id", "segment_id"),
        Index("ix_post_media_expires_at_status", "expires_at", "status"),
        Index("ix_post_media_user_id", "user_id"),
        Index("ix_post_media_asset_id", "asset_id"),
        Index("ix_post_media_unplaced_created_at", "created_at", postgresql_where=text("unplaced")),
    )
