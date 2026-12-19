"""SQLAlchemy models for an X account's data archive.

``x_imported_posts`` / ``x_imported_replies`` are THE store for an X account's
own posts and replies: connect, a channel refresh and every scan feed the
same two tables, and the AI voice reads them. A refresh keeps the last 90 days;
the tables hold no vector columns.

``XImportRun`` is the ACTIVITY row for every one of those paths — connect,
import, update, scan, voice_refresh, reset — carrying the credit hold
(``credit_budget``) and the settled charge (``credits_charged``) a derived
meter sums. It keeps the run-lifecycle
shape of the retired account-scan rows (status/progress/error/celery_task_id) plus
a heartbeat and a cancel flag, so one reaper and one poll loop cover them all.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class XImportRun(Base):
    __tablename__ = "x_import_runs"
    __table_args__ = (
        # One active run per connection — overlapping create requests race the
        # pre-check, so the loser must die on this index (route maps it to 409).
        # Shared by every kind; a scan row is inserted already `completed`, so a
        # scan never collides with a running import.
        Index(
            "uq_x_import_runs_active",
            "social_connection_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        # The charge can never exceed the hold — same guard the following audit
        # carries, and the reason `settle` clamps in SQL instead of in Python.
        CheckConstraint(
            "credits_charged <= credit_budget", name="ck_x_import_runs_charge_le_budget"
        ),
        # A client-minted UUID replays a create instead of double-charging.
        Index(
            "uq_x_import_runs_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        # The drawer's keyset history list.
        Index("ix_x_import_runs_connection_created", "social_connection_id", "created_at"),
        # The credit meter's window scan.
        Index("ix_x_import_runs_user_status_created", "user_id", "status", "created_at"),
        # The reaper only ever looks at live rows.
        Index(
            "ix_x_import_runs_active_heartbeat",
            "heartbeat_at",
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # ondelete mirrors the DB constraint so metadata.create_all() test fixtures
    # build the same cascade the migration does.
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # SET NULL, not CASCADE: the row carries the hold and the settled charge, so
    # a disconnect that erased it would hand the credits back through the derived
    # meter. `x_imported_*.import_run_id` is SET NULL for the mirror reason.
    social_connection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("social_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    requested_posts: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_replies: Mapped[int] = mapped_column(Integer, nullable=False)
    # Received replies to LOOK AT in an import.
    requested_received_replies: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    # --- Activity columns ------------------------------------------------ #
    # connect | import | update | scan | voice_refresh | reset
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="import", server_default="import"
    )
    # user | auto | admin | scan
    trigger: Mapped[str] = mapped_column(
        String(16), nullable=False, default="user", server_default="user"
    )
    # import | update | None. `import` is the user's "last N" run, `update` the
    # head catch-up (the hourly sweep). Older rows read the same
    # labels, so history stays readable.
    mode: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    # The scan / audit this ingestion came from. Deliberately no FK: deleting a
    # scan must not block on its activity row.
    source_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    # Who clicked. `user_id` is the corpus OWNER (who is billed); a caller acting
    # on another user's connection is recorded here and charged nothing.
    initiated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    credit_budget: Mapped[float] = mapped_column(
        Numeric(10, 2), nullable=False, default=0, server_default="0"
    )
    credits_charged: Mapped[float] = mapped_column(
        Numeric(10, 2), nullable=False, default=0, server_default="0"
    )
    new_posts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    new_replies: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # The `received_replies` stream: replies OTHER people left on the
    # user's posts. `new_` is rows genuinely INSERTED into `x_received_replies`
    # and what the stream bills on; `pages_` is its provider calls (timeline
    # pages it fetched itself, search, conversations) — `finalize_run`'s evidence.
    new_received_replies: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    pages_received_replies: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    pages_posts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    pages_replies: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    idempotency_key: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    # LEGACY (the old import). Kept as history; nothing writes
    # them any more.
    rewrite_existing: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # Delete ALL of the connection's imported posts/replies before the import
    # started.
    purge_posts: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    purge_replies: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    # pending | running | completed | partial | failed | cancelled
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending", index=True
    )
    progress_step: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    imported_posts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    imported_replies: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    skipped_reply_to_reply: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    skipped_stub_parent: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    skipped_duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    # at_capacity | fetch_failed | embedding_failed | timeout | enqueue_failed |
    # internal | stale | cancelled
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # Extras that don't need columns: fetch_status, skipped_self_thread,
    # skipped_empty_text, skipped_reposts, ...
    result_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class _XImportedContentColumns:
    """Content columns shared by imported posts and replies (declarative mixin)."""

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    platform_post_id: Mapped[str] = mapped_column(String(100), nullable=False)
    # Nullable: a media-only post is kept with no text — listed
    # and counted, invisible to a text search.
    text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    likes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    reposts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    replies: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    quotes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    views: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    media_type: Mapped[str] = mapped_column(String(20), nullable=False, default="TEXT", server_default="TEXT")
    # Thumbnails / images. Videos live in `video_urls` (highest-bitrate mp4 per
    # video) so the FE can use one as <video src> and the other as its poster.
    media_urls: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    video_urls: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    is_quote_post: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    permalink: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # True while this row is Postory's own write-back of a post we just
    # published: metrics are zeros until the next refresh upgrades it from the
    # provider. Only provider ingestion clears it.
    provisional: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class XImportedPost(_XImportedContentColumns, Base):
    """An imported original post of the account's own."""

    __tablename__ = "x_imported_posts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    social_connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False
    )
    # SET NULL: deleting a run's tracking row must not delete the corpus it built.
    import_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("x_import_runs.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint(
            "social_connection_id", "platform_post_id", name="uq_x_imported_posts_connection_post"
        ),
        Index("ix_x_imported_posts_connection_posted", "social_connection_id", "posted_at"),
    )


class XImportedReply(_XImportedContentColumns, Base):
    """An imported reply of the account's own, with the post it answers."""

    __tablename__ = "x_imported_replies"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    social_connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False
    )
    import_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("x_import_runs.id", ondelete="SET NULL"), nullable=True
    )

    parent_post_id: Mapped[str] = mapped_column(String(100), nullable=False)
    # Nullable: a stub parent (no text in the payload) is kept,
    # with `parent_text` null.
    parent_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Reply to a reply / continuation of the user's own thread. Both are kept
    # now (the archive is the voice corpus, not a retrieval index).
    is_nested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_self_thread: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    parent_author_username: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    parent_author_display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    parent_author_avatar_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parent_posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "social_connection_id", "platform_post_id", name="uq_x_imported_replies_connection_post"
        ),
        Index("ix_x_imported_replies_connection_posted", "social_connection_id", "posted_at"),
        # "Has the user answered this received reply?" and the self-thread
        # subtraction of the received-replies walk both look replies up by parent.
        Index("ix_x_imported_replies_connection_parent", "social_connection_id", "parent_post_id"),
    )
