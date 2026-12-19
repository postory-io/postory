import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import Boolean, DateTime, Index, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AgentRequest(Base):
    """Tracks every AI agent request per user for limiting and analytics."""

    __tablename__ = "agent_requests"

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
    session_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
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
    # Enrichment metadata. A request still counts as ONE generation regardless;
    # these record whether external sources were used (web/youtube/etc.) for
    # usage visibility and the "≤1/3 enriched" fair-use assumption.
    enriched: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="false",
        default=False,
    )
    external_apis: Mapped[Optional[list]] = mapped_column(
        JSONB,
        nullable=True,
    )
    # Network versions the run wrote for a chat's extra accounts (Studio);
    # its price is in ``charges``.
    network_versions: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        default=0,
    )
    # What the row was charged, and its parts (``plans.turn_price``), written once with it:
    # a later price never reprices it. 0 on a row that bills nothing; NULL on an older
    # row (priced for good by plan_limits.turn_charges).
    credits: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 2), nullable=True)
    charges: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # The turn's task id (turn_queue): one row per turn, whichever of the worker, a Stop,
    # the orphan rescue or the dead-worker recovery writes it (ON CONFLICT DO NOTHING in
    # agent_requests.record_agent_request). NULL on rows from before it and on non-turn rows.
    task_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    __table_args__ = (
        Index("uq_agent_requests_task_id", "task_id", unique=True),
        Index("ix_agent_requests_user_id_status", "user_id", "status"),
        Index(
            "ix_agent_requests_user_status_created",
            "user_id",
            "status",
            "created_at",
        ),
    )
