import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class ScheduledPost(Base):
    """Scheduled post linking a post to a social account with a publish time."""

    __tablename__ = "scheduled_posts"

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
    social_connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("social_connections.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    scheduled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
    )
    # Publish behavior. 'auto' = the Celery scheduler auto-publishes at
    # scheduled_at (the historical Scheduler behavior). 'reminder' = the row is
    # NEVER auto-dispatched; it renders as a due/overdue reminder in the Calendar
    # and the user publishes it on demand via the publish-now endpoint.
    mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="auto",
        default="auto",
    )
    retry_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )
    last_error: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    # Why it failed, as a code from ``services/publish_failure_codes.py`` —
    # written with status 'failed', cleared with ``last_error`` on re-arm.
    # Readers that decide something read this, never ``last_error``.
    failure_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    # Why the platform refused the media, beside ``failure_code`` client_error
    # (``publish_failure_codes.MEDIA_REASONS``, from the platform's fixed code);
    # written and cleared with ``failure_code``. NULL: unknown or not media.
    media_reason: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    platform_post_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    platform_post_url: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    # For thread posts: ordered list of per-part platform ids produced by the
    # reply chain (part 1 first). platform_post_id/url above mirror part 1 so
    # existing single-post readers keep working.
    platform_post_ids: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        server_default="[]",
        default=list,
    )
    # Resume cursor for the reply-chain loop: how many parts have landed on the
    # platform. A retry resumes from this index, so committed parts are never
    # re-posted.
    published_part_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        default=0,
    )
    # Captured when automatic delivery first begins. Edits before the scheduled
    # time are included; retries after a partial chain use this exact payload.
    resolved_parts: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    # WHEN the snapshot above was agreed, and by whom it counts as agreed.
    # NULL — every web row — means "recorded at publish time": the publisher
    # wrote it as the record of what it was about to send, and the authoritative
    # copy is the user's current draft (the composer's contract). NOT NULL means
    # the snapshot was confirmed by the user BEFORE the row was queued (the MCP
    # handshake's preview), so it is what goes out and a later edit of the draft
    # does not change this delivery. The column exists because the two cases are
    # otherwise indistinguishable — both are "the row has resolved_parts".
    parts_confirmed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Client-minted replay key (MCP `schedule_draft`). Same contract as
    # `publish_tasks.idempotency_key`: unique per user, so a retry of a call
    # whose response was lost answers with the delivery it already created
    # instead of queueing a second one — or burning the confirmation token.
    idempotency_key: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    # The part-chain cursor (``tasks/publisher/chain.py``). Set
    # only in the commit that records a sent part whose NEXT part waits: when
    # that part is due. While set, the row (still ``publishing``) is led by the
    # continuation scanner alone; stuck recovery and the reaper skip it.
    next_part_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The continuation lease: when the scanner dispatched (or the worker that
    # took it restarted) the current continuation. Expired after the task's
    # hard limit + 30 s, then the scanner may dispatch a replacement.
    continuation_claimed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The generation of the current continuation: bumped by every scanner
    # claim, reset to 0 with each recorded part. A task whose generation is no
    # longer the row's sends nothing; 3 claims of one part is the chain's
    # terminal failure.
    continuation_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", default=0
    )
    # When the row's current attempt began: stamped by every claim into
    # ``publishing`` (the scheduler's, Publish now's) and kept across the Celery
    # retries of that attempt. ``delivery_supersede.attempted_at`` reads it to
    # tell a delivery after this attempt from one before it.
    # NULL on rows never claimed since the column exists.
    attempted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Set when a user requests cancellation on a row that's already mid-publish.
    # The publisher checks this after the platform call — if set, it logs a
    # warning that mid-publish cancel cannot be guaranteed and proceeds with
    # status='published' (we cannot un-publish from the platform).
    cancel_requested_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Write provenance: web | chat | duplicate | session | mcp | api. NULL on older
    # rows and on any writer not yet stamping it.
    created_via: Mapped[Optional[str]] = mapped_column(
        String(16),
        nullable=True,
    )
    # The AI-app grant this schedule was created under. Revoking the grant (or
    # dropping its publish scope) cancels the rows still pending; SET NULL, never
    # cascade, so a delivered row survives the connector that asked for it.
    mcp_grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_oauth_grants.id", ondelete="SET NULL"),
        nullable=True,
    )
    # NULL marks legacy/unconfirmed MCP deliveries, which must fail closed.
    confirmed_settings: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    mcp_grant_token_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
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

    # Relationships — selectin avoids the row-multiplication blowup that
    # joined causes on list endpoints (one extra query per relationship,
    # batched, vs. cartesian product per row).
    post = relationship("Post", lazy="selectin")
    social_connection = relationship("SocialConnection", lazy="selectin")

    __table_args__ = (
        Index("ix_scheduled_posts_status_scheduled_at", "status", "scheduled_at"),
        Index("ix_scheduled_posts_user_id", "user_id"),
        Index("ix_scheduled_posts_post_id", "post_id"),
        # The continuation scanner's only query; almost every row has no cursor.
        Index(
            "ix_scheduled_posts_next_part_at",
            "next_part_at",
            postgresql_where=next_part_at.isnot(None),
        ),
        # Partial, like `uq_posts_idempotency` and `uq_publish_tasks_idempotency`:
        # almost every row has no key, and a plain unique index would either
        # collapse a user's NULL-keyed rows into one slot or cost an entry per row.
        Index(
            "uq_scheduled_posts_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=idempotency_key.isnot(None),
        ),
    )
