"""One delivery's Auto-plug watch (``services/plugs``).

Written when a delivery of a post with an active plug reaches published —
a ``scheduled_posts`` row or a direct ``publish_tasks`` row, each at most once
(the partial unique indexes keep creation idempotent). Beat ``check-auto-plugs``
reads the likes of the delivery's part 1 on a schedule (``next_check_at``) and,
once they reach the post's threshold, sends the reply and/or the repost.

Exactly once: an action is set ``sending`` and committed before its network
call, and recorded ``done`` after. A run claimed again (``claimed_at`` lease
expired) with an action still ``sending`` makes it ``unknown`` — never resent.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: ``status``: watching (likes read on a schedule) → firing (the actions going
#: out) → fired | failed; not_reached at the deadline; canceled when the plug
#: was removed, the network no longer takes it, or the post is gone.
WATCHING = "watching"
FIRING = "firing"
FIRED = "fired"
NOT_REACHED = "not_reached"
FAILED = "failed"
CANCELED = "canceled"
RUN_STATUSES = (WATCHING, FIRING, FIRED, NOT_REACHED, FAILED, CANCELED)
LIVE_STATUSES = (WATCHING, FIRING)

#: Each action's state (``reply_status`` / ``repost_status``).
ACTION_NONE = "none"
ACTION_PENDING = "pending"
ACTION_SENDING = "sending"
ACTION_DONE = "done"
ACTION_FAILED = "failed"
ACTION_UNKNOWN = "unknown"
ACTION_STATUSES = (ACTION_NONE, ACTION_PENDING, ACTION_SENDING, ACTION_DONE, ACTION_FAILED, ACTION_UNKNOWN)


def _in(column: str, values) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class PostPlugRun(Base):
    __tablename__ = "post_plug_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    social_connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False
    )
    # The delivery it watches: exactly one of the two.
    scheduled_post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("scheduled_posts.id", ondelete="CASCADE"), nullable=True
    )
    publish_task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("publish_tasks.id", ondelete="CASCADE"), nullable=True
    )
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    # Part 1 on the network (Bluesky: its at:// URI) and, on Bluesky, its CID —
    # read with the likes, a repost's subject needs it.
    root_post_id: Mapped[str] = mapped_column(String(255), nullable=False)
    root_cid: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # started_at + the post's window, rewritten when a check reads an edited window.
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # When the next check is due; NULL once the run is settled.
    next_check_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    checks: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_likes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # The lease of the worker handling it (expired after the task's hard limit + 30 s).
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=WATCHING, server_default=WATCHING)
    threshold_reached_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    likes_at_fire: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    reply_status: Mapped[str] = mapped_column(String(16), nullable=False, default=ACTION_NONE, server_default=ACTION_NONE)
    reply_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # When the reply was handed to the network (its reply-lane instant, ``publish/pacing``).
    reply_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reply_platform_post_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reply_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reply_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    repost_status: Mapped[str] = mapped_column(String(16), nullable=False, default=ACTION_NONE, server_default=ACTION_NONE)
    repost_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    repost_platform_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    repost_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Why the run failed or was canceled (``services/plugs/codes.py``).
    error_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(_in("status", RUN_STATUSES), name="ck_post_plug_runs_status"),
        CheckConstraint(_in("reply_status", ACTION_STATUSES), name="ck_post_plug_runs_reply_status"),
        CheckConstraint(_in("repost_status", ACTION_STATUSES), name="ck_post_plug_runs_repost_status"),
        CheckConstraint(
            "(scheduled_post_id IS NULL) <> (publish_task_id IS NULL)",
            name="ck_post_plug_runs_one_delivery",
        ),
        Index(
            "uq_post_plug_runs_scheduled_post", "scheduled_post_id", unique=True,
            postgresql_where=text("scheduled_post_id IS NOT NULL"),
        ),
        Index(
            "uq_post_plug_runs_publish_task", "publish_task_id", unique=True,
            postgresql_where=text("publish_task_id IS NOT NULL"),
        ),
        Index("ix_post_plug_runs_next_check", "next_check_at", postgresql_where=text("next_check_at IS NOT NULL")),
        Index("ix_post_plug_runs_post_id", "post_id"),
        # The reply lane's instants (``publish/pacing.account_delivery_instants``).
        Index(
            "ix_post_plug_runs_reply_sent", "social_connection_id", "reply_sent_at",
            postgresql_where=text("reply_sent_at IS NOT NULL"),
        ),
    )
