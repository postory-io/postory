import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Post(Base):
    """Post model for saved posts."""

    __tablename__ = "posts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
        index=True,
    )
    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="draft",
    )
    model: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
    )
    social_connection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("social_connections.id", ondelete="SET NULL"),
        nullable=True,
    )
    # A Disconnect took the main account: the FK clears the column above, and without this the
    # draft reads as one that never had an account and goes out on another.
    main_account_gone: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False,
    )
    # Durable content lineage for behavior-based repurposing journeys.
    source_post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("posts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_type: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
    )
    topic_tag: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True,
    )
    community_id: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True,
    )
    share_with_followers: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="true",
        default=True,
    )
    per_connection_settings: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        server_default="{}",
        default=dict,
    )
    # True when this post is a thread (has one or more segments). Part 1 is
    # always Post.content; additional parts live in post_segments.
    is_thread: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="false",
        default=False,
    )
    # Threads-only, text-only single-part post published with is_ghost_post=true
    # (Meta auto-archives it 24h after publishing). Mirrors the active
    # connection's per_connection_settings["is_ghost"], like topic_tag.
    is_ghost: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="false",
        default=False,
    )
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
    # Only a Studio shadow edit stamps this marker. Direct draft edits may bump
    # updated_at, but cannot confuse an ambiguous Studio COMMIT probe.
    studio_edit_revision: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True,
    )
    # User-controllable timeline anchor. Defaults to now() on create; existing
    # rows were backfilled to created_at. Drives the posts-page sort and the
    # calendar placement of unscheduled draft cards.
    event_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # Write provenance: web | chat | duplicate | session | mcp | api. NULL on older
    # rows and on any writer not yet taught to stamp it —
    # a backfill cannot invent a provenance it never recorded.
    created_via: Mapped[Optional[str]] = mapped_column(
        String(16),
        nullable=True,
    )
    # Client-minted key that replays a create instead of duplicating it
    # (uq_posts_idempotency, partial on NOT NULL). Used by the MCP create_draft
    # tool; the web composer sends none.
    idempotency_key: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    # Which AI-app grant wrote this post. ``created_via='mcp'`` says an AI app
    # did; this says WHICH one, so revoking a grant in Settings can be
    # reconciled against what it left behind — a draft that is never published
    # gets no publish_task and no scheduled_post, so without this column it is
    # the one MCP write with no grant-bearing row anywhere (the audit trail is
    # best-effort and retained 180 days). NULL for every web/chat/duplicate
    # write and for older rows. ON DELETE SET NULL like its two
    # siblings: a draft outlives the connector that made it.
    mcp_grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_oauth_grants.id", ondelete="SET NULL"),
        nullable=True,
    )

    # The X post this post ANSWERS: the platform id of a reply somebody left on
    # the user's own content (``x_received_replies.platform_post_id``). NULL on
    # every ordinary post, which is nearly all of them.
    #
    # X accepts a programmatic reply only when the target's author @mentioned or
    # quoted the sender (rule change 2026-02-23), which is why the only targets
    # Postory offers are replies the account RECEIVED. The publisher passes it to
    # ``publish_to_x(reply_to=…)`` for part 1; parts 2..N keep chaining from the
    # previous part as they always did.
    reply_to_platform_post_id: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
    )
    # Who and what is being answered, snapshotted when the target is attached and
    # named after the ``x_received_replies`` columns they are copied from
    # (``author_username``, ``text``). Kept on the post so the composer, the API
    # response and the archive write-back can say what this answers without
    # reading the received-reply row, which a re-import or a retention pass may
    # have moved on from.
    reply_to_author_username: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    reply_to_text: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )

    # Historical charge date, retained for the usage breakdown and billing history.
    media_fee_charged_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # The first comment: a reply to part 1, sent after the last
    # part — or ``first_comment_delay_seconds`` after it. A column and not a
    # segment, because every reader of ``segments`` reads a thread part. One
    # account's own comment is ``per_connection_settings[conn]["comment_override"]``
    # ("" = none there). Resolved only by ``services/post_plan.py``.
    first_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    first_comment_delay_seconds: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True
    )

    # Auto-plug (``services/plugs``): once a delivery of this post
    # gets ``plug_min_likes`` likes within ``plug_window_minutes`` of going out,
    # Postory replies ``plug_reply`` under part 1 and/or reposts it — once per
    # delivery (``post_plug_runs``). Active iff ``plug_min_likes`` is set and
    # there is an action; each check reads these live until it fires.
    plug_min_likes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    plug_window_minutes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    plug_reply: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    plug_repost: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    #: The grant (an AI app or API key) that set the plug; NULL: the user's own.
    #: Revoking it, or its publish scope, removes the plug.
    plug_mcp_grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_oauth_grants.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Repeating posts (``services/posts/repeat.py``). On a series'
    # origin: the interval (``repeat.INTERVALS``), an optional end, and the
    # latest occurrence a copy was made for (NULL until the first). On each
    # copy — a new Post per occurrence — its origin and occurrence time; the
    # partial unique index on that pair keeps a spawn idempotent. Set from the
    # web, MCP or /api/v1: ``repeat_mcp_grant_id`` is the
    # grant that set it (NULL: the user's own); revoking it stops the series.
    repeat_interval: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    repeat_until: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    repeat_last_spawned_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    repeat_source_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("posts.id", ondelete="SET NULL"),
        nullable=True,
    )
    repeat_occurrence_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    repeat_mcp_grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_oauth_grants.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Relationships
    # Part-1 media only (segment_id IS NULL). Per-part media for parts 2..N
    # lives on PostSegment.media. Without this filter the joined load would
    # wrongly fold every part's media into part 1. An ``unplaced`` row (a file
    # on a part only the composer has) is on no part.
    media = relationship(
        "PostMedia",
        lazy="joined",
        primaryjoin="and_(Post.id == PostMedia.post_id, PostMedia.segment_id.is_(None), PostMedia.unplaced.is_(False))",
        order_by="PostMedia.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    # selectin (not joined): a second joined collection alongside media would
    # produce a cartesian product per row on list endpoints and break the
    # FOR UPDATE in services.post_status.reconcile_post_scheduled_status.
    segments = relationship(
        "PostSegment",
        lazy="selectin",
        order_by="PostSegment.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        CheckConstraint(
            "first_comment_delay_seconds IS NULL "
            "OR first_comment_delay_seconds BETWEEN 60 AND 7200",
            name="ck_posts_first_comment_delay_seconds",
        ),
        CheckConstraint(
            "plug_min_likes IS NULL OR plug_min_likes BETWEEN 1 AND 100000",
            name="ck_posts_plug_min_likes",
        ),
        CheckConstraint(
            "plug_window_minutes IS NULL OR plug_window_minutes BETWEEN 60 AND 10080",
            name="ck_posts_plug_window_minutes",
        ),
        CheckConstraint(
            "repeat_interval IS NULL OR repeat_interval IN ('1d', '3d', '1w', '2w', '1m')",
            name="ck_posts_repeat_interval",
        ),
        Index(
            "uq_posts_repeat_occurrence",
            "repeat_source_id",
            "repeat_occurrence_at",
            unique=True,
            postgresql_where=text("repeat_source_id IS NOT NULL"),
        ),
        Index(
            "ix_posts_repeat_series",
            "id",
            postgresql_where=text("repeat_interval IS NOT NULL"),
        ),
        Index(
            "ix_posts_repeat_mcp_grant_id",
            "repeat_mcp_grant_id",
            postgresql_where=text("repeat_mcp_grant_id IS NOT NULL"),
        ),
        Index(
            "ix_posts_plug_mcp_grant_id",
            "plug_mcp_grant_id",
            postgresql_where=text("plug_mcp_grant_id IS NOT NULL"),
        ),
        Index("ix_posts_user_id_status", "user_id", "status"),
        Index("ix_posts_user_id_event_date", "user_id", "event_date"),
        # The media-fee meter's only query: this user's charged posts inside a
        # window. Partial, because the rows it must not scan are almost all of
        # them — a charged post is the rare one.
        Index(
            "ix_posts_media_fee_charged",
            "user_id",
            "media_fee_charged_at",
            postgresql_where=text("media_fee_charged_at IS NOT NULL"),
        ),
        # A client-minted UUID replays a create instead of duplicating a draft.
        Index(
            "uq_posts_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )
