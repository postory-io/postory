"""Content-free record of a deleted AI Studio chat or Formatter project."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class StudioDeletion(Base):
    __tablename__ = "studio_deletions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # No FK: ADK sessions are allowed to outlive the users row during erasure.
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # ADK session IDs are arbitrary varchar(128), including non-UUID IDs.
    object_id: Mapped[str] = mapped_column(String(128), nullable=False)
    surface: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    user_turns: Mapped[int] = mapped_column(Integer, nullable=False)
    has_first_message: Mapped[bool] = mapped_column(Boolean, nullable=False)
    run_count: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint("kind IN ('ai', 'formatter')", name="ck_studio_deletions_kind"),
        CheckConstraint(
            "surface IS NULL OR surface IN ('posts', 'assistant')",
            name="ck_studio_deletions_surface",
        ),
        CheckConstraint("user_turns >= 0 AND run_count >= 0", name="ck_studio_deletions_counts"),
        UniqueConstraint("kind", "user_id", "object_id", name="uq_studio_deletions_object"),
        Index("ix_studio_deletions_deleted_at", "deleted_at"),
        Index("ix_studio_deletions_user_id", "user_id"),
    )
