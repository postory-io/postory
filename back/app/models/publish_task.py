import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PublishTask(Base):
    """A direct ("publish now") publish to one social account.

    One row per ``POST /publish-tasks/`` dispatch (one connection / platform).
    Exists so direct publishes are countable for the per-cycle plan limit;
    scheduled / reminder publishes live in ``ScheduledPost`` and are NOT recorded
    here, keeping the two meters fully separate.
    """

    __tablename__ = "publish_tasks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # post_id is intentionally NOT a FK: direct publish allows session-only posts
    # that were never persisted to the posts table (see publish_tasks route). A
    # strict FK would reject those. Keep it a bare UUID.
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    # ondelete="SET NULL" (NOT cascade): this row IS the per-cycle direct-publish
    # meter. Cascading would let a user reset their plan counter by disconnecting
    # and reconnecting the account. ``platform`` is stored on the row, so nothing
    # is lost when the connection goes away.
    social_connection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("social_connections.id", ondelete="SET NULL"),
        nullable=True,
    )
    platform: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    # Groups the account-level tasks created by one multi-publish action.
    batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    # pending -> publishing -> success | failed. Only 'failed' releases a slot
    # (see plan_limits._DIRECT_PUBLISH_RELEASED_STATUSES).
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="pending",
        default="pending",
    )
    # Celery task id, for Redis correlation / debugging. Nullable.
    celery_task_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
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
    platform_post_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    platform_post_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Immutable account-specific payload chosen before dispatch. A retry uses
    # the same copy/media even if the saved draft is edited meanwhile.
    resolved_parts: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    platform_post_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default="[]", default=list
    )
    published_part_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", default=0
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
    # Set when the user stops a direct thread mid-chain: checked before every
    # next part; a chain stopped while it waits ends ``success`` with what went out.
    cancel_requested_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Set when the user acknowledges a failure they are not going to retry. The
    # row is never deleted (it is the per-cycle publish meter); only the
    # "needs attention" view hides it.
    dismissed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Write provenance: web | chat | duplicate | session | mcp | api. NULL on older
    # rows and on any writer not yet stamping it.
    created_via: Mapped[Optional[str]] = mapped_column(
        String(16),
        nullable=True,
    )
    # Client-minted key that replays a dispatch instead of publishing twice
    # (uq_publish_tasks_idempotency, partial on NOT NULL).
    idempotency_key: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    # The AI-app grant this delivery was asked for under. SET NULL, never
    # cascade: a published delivery is history and outlives the connector.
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
    # When the CURRENT attempt began — not when the delivery was first asked
    # for. Every writer of a pending row stamps it (the dispatch, the batch
    # retry's re-arm, the scheduled publish-now claim) and the Celery task
    # re-stamps it at the start of EVERY execution, retries included, because a
    # 60 s + 300 s backoff chain can carry a live attempt past the reaper's
    # ten-minute cutoff while `created_at` stands still. `reaper.
    # reap_stale_publish_tasks` filters on this column for exactly that reason.
    attempt_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    # When the current ATTEMPT began, for "was this delivery before or after
    # that one": stamped by the dispatch (the insert) and the batch retry's
    # re-arm (``publish/direct.rearm_publish_task``) only, and kept across that
    # attempt's Celery retries and thread parts — unlike ``attempt_started_at``,
    # the reaper's clock, which every execution re-stamps
    # (``delivery_supersede.task_attempt_time``). NULL on older
    # rows; readers fall back to ``created_at``.
    attempted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        # Period-scoped counting filters by (user_id, created_at) and status.
        Index("ix_publish_tasks_user_created", "user_id", "created_at"),
        Index("ix_publish_tasks_status", "status"),
        # "which accounts has this post already gone out to" —
        # `posts/serialize.load_delivered_connection_ids` and
        # `mcp/publish_guards.already_delivered_to`, both `post_id IN (…) AND
        # status = 'success'`. The only other post_id index is partial on the
        # two ACTIVE statuses, so a `success` lookup could not use it and fell
        # back to `ix_publish_tasks_status` — every user's success rows, a set
        # that only grows. Plain, not partial on `status = 'success'`: the same
        # column is also read for `failed` and for history.
        Index("ix_publish_tasks_post_id", "post_id"),
        # The continuation scanner's only query; almost every row has no cursor.
        Index(
            "ix_publish_tasks_next_part_at",
            "next_part_at",
            postgresql_where=text("next_part_at IS NOT NULL"),
        ),
        Index(
            "uq_publish_tasks_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        # One active delivery per (post, account). A `failed` or
        # `success` row leaves the index so a retry is still possible, and the
        # NULL-connection meter rows a disconnected account leaves behind never
        # collide (NULLs are distinct in a unique index). The advisory lock in
        # `services/publish/locks.py` is what turns a lost race into
        # `already_publishing` instead of an IntegrityError.
        Index(
            "uq_publish_tasks_active",
            "post_id",
            "social_connection_id",
            unique=True,
            postgresql_where=text(
                "status IN ('pending', 'publishing') AND post_id IS NOT NULL"
            ),
        ),
    )
