import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _current_price() -> Decimal:
    # Read at insert time (not import time) so the row takes today's price.
    from app.plans import CREDIT_COST_POST_ASSISTANT

    return Decimal(str(CREDIT_COST_POST_ASSISTANT))


class AssistantRequest(Base):
    """Tracks every post-assistant request and every video read (``kind``) per user for limiting and analytics.

    Deliberately separate from ``AgentRequest`` (AI generations): the in-modal
    post assistant is metered as its own quota, so its rows must never mix into
    the generation count. One billable assistant call = one row with
    ``status="success"``.

    ``credits`` is what that row costs: the price at the moment of the request,
    so a later price change never reprices a charge already made (older rows
    were charged 5).
    """

    __tablename__ = "assistant_requests"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    model: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    error_message: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    credits: Mapped[Decimal] = mapped_column(
        Numeric(6, 2),
        nullable=False,
        default=_current_price,
        server_default=text("3.0"),
    )
    #: What it paid for: an edit or a format (``post_assistant``), or a video read (``video_read``).
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="post_assistant", server_default="post_assistant",
    )
    #: The post generation whose run asked for it (``post_generations``); NULL on any other request.
    generation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_generations.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        Index(
            "ix_assistant_requests_user_status_created",
            "user_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_assistant_requests_generation_id", "generation_id",
            postgresql_where=text("generation_id IS NOT NULL"),
        ),
    )
