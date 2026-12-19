"""Replies OTHER people left on an X account's posts and replies.

``x_imported_posts`` / ``x_imported_replies`` are the account's OWN writing.
This module is the other direction: what people said back, fetched by the
``received_replies`` stream of an ordinary account-data run
(``services/x_data/received_stream.py``) so the Data page and an AI app can
list the unanswered ones and draft answers in the user's voice. Postory never
publishes those answers.

Two tables:

* ``x_received_replies`` — one row per incoming reply, with the post or answer
  of the user's it replies to, up to four ancestors of context, and whether the
  user has answered it. "Answered" is ``answered_reply_id`` OR, at read time, an
  archived reply of the user's whose ``parent_post_id`` is this row.
* ``x_reply_anchors`` — the delta state that keeps a check cheap: per tweet of
  the user's, the ``reply_count`` last observed and how much of it a walk has
  already covered. Only ``observed - walked`` is ever walked again.

Every row here is third-party content. It is shown to the account owner only,
and ``CASCADE`` on the connection removes it with the account.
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
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class XReceivedReply(Base):
    """One reply someone else left on a post or reply of the user's."""

    __tablename__ = "x_received_replies"
    __table_args__ = (
        UniqueConstraint(
            "social_connection_id", "platform_post_id",
            name="uq_x_received_replies_connection_post",
        ),
        CheckConstraint(
            "parent_kind IN ('post', 'reply')", name="ck_x_received_replies_parent_kind"
        ),
        Index("ix_x_received_replies_connection_posted", "social_connection_id", "posted_at"),
        # The default listing: unanswered, newest first.
        Index(
            "ix_x_received_replies_unanswered",
            "social_connection_id",
            "posted_at",
            postgresql_where=text("answered_reply_id IS NULL"),
        ),
        Index("ix_x_received_replies_connection_parent", "social_connection_id", "parent_post_id"),
        Index(
            "ix_x_received_replies_connection_conversation",
            "social_connection_id",
            "conversation_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    social_connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False
    )
    # The run that FIRST saw the row; a later sighting never moves it, so
    # `list_received_replies(run_id=...)` means "new in that run".
    import_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("x_import_runs.id", ondelete="SET NULL"), nullable=True
    )

    # --- identity --------------------------------------------------------- #
    platform_post_id: Mapped[str] = mapped_column(String(100), nullable=False)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    parent_post_id: Mapped[str] = mapped_column(String(100), nullable=False)
    # post | reply — whether the user's tweet being answered is a post or a reply.
    parent_kind: Mapped[str] = mapped_column(
        String(8), nullable=False, default="post", server_default="post"
    )
    parent_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parent_posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    root_is_mine: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    # --- author ----------------------------------------------------------- #
    author_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    author_username: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    author_display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    author_avatar_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    author_followers: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    author_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    # --- content ---------------------------------------------------------- #
    text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    lang: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    # Never NULL: a missing timestamp falls back to the snowflake's own time,
    # so the keyset listing has a total order.
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    likes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    reposts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    replies: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    quotes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    views: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    media_type: Mapped[str] = mapped_column(String(20), nullable=False, default="TEXT", server_default="TEXT")
    media_urls: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    is_quote_post: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    permalink: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # --- thread ----------------------------------------------------------- #
    # Up to four ancestors, root-most first: [{id, author_username, text, is_mine, posted_at}].
    context: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    # X's conversationSection; `LowQuality` is the "probable spam" tier.
    section: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    # --- state ------------------------------------------------------------ #
    answered_reply_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set when X tombstoned the reply ("This Post is unavailable"); cleared if it renders again.
    unavailable_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class XReplyAnchor(Base):
    """How many replies one tweet of the user's had, and how many a walk covered."""

    __tablename__ = "x_reply_anchors"
    __table_args__ = (
        UniqueConstraint(
            "social_connection_id", "tweet_id", name="uq_x_reply_anchors_connection_tweet"
        ),
        CheckConstraint("kind IN ('post', 'reply')", name="ck_x_reply_anchors_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    social_connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False
    )
    tweet_id: Mapped[str] = mapped_column(String(100), nullable=False)
    # post | reply
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    tweet_posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Direct replies by OTHER people, as X last counted them (the user's own
    # self-thread replies subtracted). NULL = forced: search saw a reply the
    # store does not hold, so the next check walks it whatever the count says.
    observed_reply_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    walked_reply_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_observed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_walked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # complete | capped | failed | abandoned
    last_walk_status: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    # Where a capped walk stopped (X's Bottom cursor). The next walk of this
    # anchor resumes there, so a conversation deeper than one walk's page budget
    # is finished across runs instead of re-reading its first pages for ever.
    resume_cursor: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # `observed_reply_count` when the walk that set `resume_cursor` capped. A
    # resumed walk that reaches the end covers at least this much, so a thread
    # X never fully renders converges instead of cycling head walk / resume.
    observed_at_cap: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Failed walks in a row; any walk that lands resets it. At
    # `received_anchors.MAX_WALK_FAILURES` the anchor is abandoned (covered),
    # so a tweet whose walk always fails stops costing calls every check.
    walk_failures: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
