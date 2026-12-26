"""Short-lived semantic evidence for Studio and Formatter modal edits."""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AssistantEditLog(Base):
    __tablename__ = "assistant_edit_logs"

    # Exactly one audit result for each metered reservation.
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("assistant_requests.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    caller: Mapped[str] = mapped_column(String(32), nullable=False)
    ref_kind: Mapped[Optional[str]] = mapped_column(String(24))
    ref_id: Mapped[Optional[str]] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    content_state: Mapped[str] = mapped_column(String(16), nullable=False)
    instruction: Mapped[Optional[str]] = mapped_column(Text)
    selected_text: Mapped[Optional[str]] = mapped_column(Text)
    post_before: Mapped[Optional[str]] = mapped_column(Text)
    reply: Mapped[Optional[str]] = mapped_column(Text)
    post_after: Mapped[Optional[str]] = mapped_column(Text)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    __table_args__ = (
        CheckConstraint("content_state IN ('held', 'none', 'expired', 'deleted')", name="ck_assistant_edit_logs_content_state"),
        Index("ix_assistant_edit_logs_user_created", "user_id", "created_at"),
        Index("ix_assistant_edit_logs_ref", "ref_kind", "ref_id", "user_id"),
        Index("ix_assistant_edit_logs_state_created", "content_state", "created_at"),
    )
