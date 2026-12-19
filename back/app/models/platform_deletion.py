"""One part of a published delivery the user asked to delete from its platform.

One row per platform post id (part) of a delivery — a ``ScheduledPost`` or a
direct ``PublishTask`` — written when that part is deleted or a delete of it
was attempted (``services/publish/platform_delete.py``). A retry updates the
same row (``attempts``). The delivery row and the archive stay as they were
(no data loss): this table is the record that the post is gone from the
platform, and it outlives the post (``post_id`` and ``delivery_id`` have no FK).
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: ``status`` values. ``already_gone``: the platform no longer had it (a 404,
#: or a record that did not exist) — as good as deleted.
DELETED = "deleted"
ALREADY_GONE = "already_gone"
FAILED = "failed"
DONE_STATUSES = frozenset({DELETED, ALREADY_GONE})


class PlatformDeletion(Base):
    __tablename__ = "platform_deletions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Who asked: the post's owner (web only in Phase 1).
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    social_connection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("social_connections.id", ondelete="SET NULL"), nullable=True
    )
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    post_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # scheduled = scheduled_posts.id, direct = publish_tasks.id.
    delivery_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    delivery_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    platform_post_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # The part's place in the delivery's platform_post_ids (0 = the root).
    part_index: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # Why it failed, as a code (``platform_delete.FAILURE_CODES``); NULL unless failed.
    failure_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # When the part was last tried; for a done row, when it was deleted.
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("delivery_kind IN ('scheduled', 'direct')", name="ck_platform_deletions_kind"),
        CheckConstraint(
            "status IN ('deleted', 'already_gone', 'failed')", name="ck_platform_deletions_status"
        ),
        UniqueConstraint("delivery_id", "platform_post_id", name="uq_platform_deletions_part"),
        Index("ix_platform_deletions_post_id", "post_id"),
        Index("ix_platform_deletions_user_id", "user_id"),
    )
