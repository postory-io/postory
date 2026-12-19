"""A client's review of one frozen draft.

The owner asks for approval: ``/r/<token>`` opens a FROZEN snapshot of the
draft's per-account versions (``services/post_review``), where someone with no
Postory account comments and approves or asks for changes. The decision is a
mark the owner sees beside the post (``client_review``), never a delivery gate.

One LIVE request per post (a partial unique index on ``post_id`` where
``revoked_at IS NULL``); a new request revokes the previous one, so an old URL
never comes back to life. A request expires ``expires_at`` (14 days) after it
is made. ``fingerprint`` is the draft's at request time: the owner's
``changed_since`` compares it with the draft's fingerprint now.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: The client's answer, as stored. ``expired`` and ``revoked`` are read off
#: ``expires_at``/``revoked_at`` (``services/post_review.status_of``).
REVIEW_STATUSES = ("waiting", "approved", "changes_requested")


class PostReviewRequest(Base):
    __tablename__ = "post_review_requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    # The post's owner who asked (the composer's "Request approval").
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # ``secrets.token_urlsafe(24)``: 192 random bits, 32 URL-safe characters,
    # kept so the owner can copy the link again (as ``post_share_links``).
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # What the client sees: the public projection per account, plus each
    # media's private ref (``services/post_review/snapshot.py``).
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # S hex of the draft's private canonical content at request time.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="waiting", server_default="waiting"
    )
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index(
            "uq_post_review_requests_live_post",
            "post_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_post_review_requests_post_id", "post_id"),
        Index("ix_post_review_requests_created_by", "created_by"),
    )


class PostReviewComment(Base):
    """A client's plain-text comment on one request: on the whole post, or on
    one account of its snapshot (``account_ref``: the snapshot's own opaque
    account key, never a connection id)."""

    __tablename__ = "post_review_comments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_review_requests.id", ondelete="CASCADE"), nullable=False
    )
    account_ref: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    author_name: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_post_review_comments_request_created", "request_id", "created_at"),)
