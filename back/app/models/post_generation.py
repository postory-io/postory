"""A post generation asked for by an AI app or the API (``generate_post``).

One ``post_generations`` row per request, written before its turn exists
(``services/post_generations.claim``): who asked (the user, the grant or API key's
grant, ``created_via``), the caller's own key, what was asked, and how it ended.

* ``status``: ``claimed`` (the row alone: nothing dispatched) → ``queued`` →
  ``running`` → ``succeeded`` · ``partial`` (it saved something and then stopped,
  died, or met a credit refusal) · ``needs_input`` (it saved nothing: a reply alone,
  free) · ``failed``.
* ``task_id`` is chosen with the claim and never changes: the turn's queue record and
  its ``agent_requests`` row are keyed by it, so a claim dispatched again never makes
  a second turn or a second charge.
* ``client_key`` + ``payload_hash``: the caller's idempotency key, unique per user,
  and what it named — the same key with another hash is a conflict.
* ``request``: the request as sent (the user's words). Personal: it goes with the
  account, with its chat, and after the retention window (``tasks/retention``).
* ``refusal_code``: the first structured refusal the run met (``credit_limit``,
  ``budget_exceeded``, …), a refused run's and a partly served one's alike.
* ``refusal``: a credit refusal's numbers, ``{cost, balance}``. No user text.
* ``media``: NULL unless the request brought files (``mcp/generation_media``):
  ``{stored, refusal}``, what it stored for its turn (our ids) and, when a file
  stopped it, the refusal's own body. No link and no user text.

``post_generation_posts`` are its receipts: one row per committed change of a draft,
in that change's own transaction, under a stable ``save_key``. What the run is
billed for, what it answers and what a dead worker's recovery shows read these rows,
never the session's final state. ``acts`` is what the turn had done when that save was
written (``turn_credits``'s own parts): a worker that dies after it bills those.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

CLAIMED, QUEUED, RUNNING = "claimed", "queued", "running"
SUCCEEDED, PARTIAL, NEEDS_INPUT, FAILED = "succeeded", "partial", "needs_input", "failed"
POST_GENERATION_OPEN = (CLAIMED, QUEUED, RUNNING)
POST_GENERATION_ENDED = (SUCCEEDED, PARTIAL, NEEDS_INPUT, FAILED)
#: ``refusal_code`` of a claim whose process died before its turn was queued.
NOT_STARTED = "not_started"
RECEIPT_CREATED, RECEIPT_UPDATED = "created", "updated"


class PostGeneration(Base):
    __tablename__ = "post_generations"
    __table_args__ = (
        UniqueConstraint("user_id", "client_key", name="uq_post_generations_user_key"),
        UniqueConstraint("task_id", name="uq_post_generations_task_id"),
        CheckConstraint(
            "status IN ('claimed', 'queued', 'running', 'succeeded', 'partial', 'needs_input', 'failed')",
            name="ck_post_generations_status",
        ),
        Index("ix_post_generations_user_created", "user_id", "created_at"),
        Index("ix_post_generations_session_id", "session_id"),
        Index("ix_post_generations_parent_id", "parent_id"),
        Index("ix_post_generations_grant_id", "grant_id"),
        Index("ix_post_generations_created_at", "created_at"),
        Index(
            "ix_post_generations_media_open", "claimed_at",
            postgresql_where=text("media IS NOT NULL AND status IN ('claimed', 'queued')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    #: The app's OAuth grant, or the API key's own; NULL once that grant is gone.
    grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mcp_oauth_grants.id", ondelete="SET NULL"), nullable=True
    )
    #: ``mcp`` | ``api`` (``posts.created_via``).
    created_via: Mapped[str] = mapped_column(String(16), nullable=False)
    client_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The chat the turn runs in; NULL until it is made.
    session_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    #: ``reply_to``: the generation this one answers.
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_generations.id", ondelete="SET NULL"), nullable=True
    )
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    request: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=CLAIMED, server_default=text("'claimed'"))
    refusal_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    refusal: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True), nullable=True)
    max_credits: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), nullable=True)
    media: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    #: Moved by each claim that takes a stale one over (``services/post_generations``).
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class PostGenerationPost(Base):
    __tablename__ = "post_generation_posts"
    __table_args__ = (
        UniqueConstraint("save_key", name="uq_post_generation_posts_save_key"),
        CheckConstraint("kind IN ('created', 'updated')", name="ck_post_generation_posts_kind"),
        Index("ix_post_generation_posts_generation_id", "generation_id"),
        Index("ix_post_generation_posts_post_id", "post_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    generation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_generations.id", ondelete="CASCADE"), nullable=False
    )
    #: SET NULL: a draft the user deleted later keeps the run's receipt (it was saved and billed).
    post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    save_key: Mapped[str] = mapped_column(String(200), nullable=False)
    #: The post as this change left it (``services/post_generations.post_version``).
    post_version: Mapped[str] = mapped_column(String(64), nullable=False)
    acts: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
