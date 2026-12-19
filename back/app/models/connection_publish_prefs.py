import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ConnectionPublishPrefs(Base):
    """How one connected account publishes, whatever the post.

    1:1 with ``social_connections`` and gone with it. Today the finisher — a
    closing part sent after every thread of at least ``finisher_min_parts``
    parts — read by ``services/post_plan.effective_delivery_plan``. ``slots``
    is the account's posting slots (``[{"weekday": 0..6, "time": "HH:MM"}]``),
    read by the queue (``services/publish/queue.py``). ``slots_enabled`` false
    turns the queue off for the account: no next-slot schedule,
    no free-slot markers; ``slots`` stays as saved so turning it back on restores it.
    """

    __tablename__ = "connection_publish_prefs"

    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("social_connections.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    finisher_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    finisher_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Seconds after the last thread part; NULL = straight after it.
    finisher_delay_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    finisher_min_parts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="2", default=2
    )
    default_settings: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    slots: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default="[]", default=list
    )
    slots_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "finisher_delay_seconds IS NULL OR finisher_delay_seconds BETWEEN 60 AND 7200",
            name="ck_connection_publish_prefs_finisher_delay",
        ),
        CheckConstraint(
            "finisher_min_parts >= 1",
            name="ck_connection_publish_prefs_finisher_min_parts",
        ),
    )
