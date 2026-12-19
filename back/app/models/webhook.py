"""Outgoing webhooks: a user's HTTPS
endpoints, the events Postory emitted for them, and one delivery row per
(event, endpoint).

The three tables are a transactional outbox (``services/webhooks/events.emit``):
an event and its deliveries are written in the same commit as the change they
report, then sent by ``tasks/webhooks`` — right after the commit, and by the
60-second sweep for anything that missed it or is due for a retry.

* ``webhook_endpoints`` — the user's target. ``secret`` is the Standard
  Webhooks signing secret (``whsec_…``), encrypted at rest (``EncryptedText``).
  ``events`` is the subscribed event types; ``connection_ids`` limits the post
  and reply events to some accounts (``NULL`` = every account). An endpoint
  made through an API key keeps the key's grant (``mcp_grant_id``) so revoking
  the key disables it (``disabled_reason='revoked'``).
* ``webhook_events`` — one row per event, ``dedupe_key`` unique: a reported
  outcome reached twice is emitted once. ``id`` is the ``webhook-id`` header.
* ``webhook_deliveries`` — ``pending`` until it is ``succeeded``, ``failed``
  (retries spent) or ``abandoned`` (the endpoint was disabled first);
  ``next_attempt_at`` is when the next attempt is due.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.encrypted_type import EncryptedText


class WebhookEndpoint(Base):
    __tablename__ = "webhook_endpoints"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    #: ``whsec_<base64 key>``; never answered after create and rotate.
    secret: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    events: Mapped[list] = mapped_column(JSONB, nullable=False)
    connection_ids: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    #: ``user`` | ``revoked`` (its key's grant ended) | ``gone`` (answered 410)
    #: | ``failing`` (no success for 3 days). NULL while enabled. One past the plan is
    #: answered as off with ``plan`` and never stored so (``webhooks.events.past_plan``).
    disabled_reason: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    #: ``web`` | ``api`` | ``mcp`` (``McpCaller.created_via``).
    created_via: Mapped[str] = mapped_column(String(8), nullable=False, default="web", server_default="web")
    mcp_grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mcp_oauth_grants.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())
    last_success_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_failure_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    #: The whole signed body: ``{id, type, timestamp, data}``.
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        UniqueConstraint("event_id", "endpoint_id", name="uq_webhook_deliveries_event_endpoint"),
        Index("ix_webhook_deliveries_endpoint_created", "endpoint_id", "created_at"),
        Index(
            "ix_webhook_deliveries_due", "next_attempt_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("webhook_events.id", ondelete="CASCADE"), nullable=False
    )
    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("webhook_endpoints.id", ondelete="CASCADE"), nullable=False
    )
    #: ``pending`` | ``succeeded`` | ``failed`` | ``abandoned``.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    #: Attempts made so far.
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    #: A fixed code: ``timeout`` | ``connect`` | ``private_address`` | ``http_<status>`` …
    last_error: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    response_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
