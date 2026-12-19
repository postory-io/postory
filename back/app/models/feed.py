"""RSS / Atom feeds to Studio drafts.

* ``feed_sources`` — a feed a user follows: its URL, the accounts a draft is
  written for (``connection_ids``), what happens to a draft (``mode``) and the
  poll state (conditional GET validators, back-off, pause).
* ``feed_entries`` — every item the feed has shown, one row per
  ``(source_id, guid_hash)`` (the item's guid, else its link): the dedupe key.
  An entry seen on the first poll is ``skipped`` (no back catalogue); a later
  one is ``new`` until the Studio turn for it runs (``drafting``) and its post
  is saved (``drafted``), or it is ``skipped`` (stale) or ``failed``.

The flow is ``services/feeds`` (fetch, parse, ingest, drafts) and
``tasks/feeds`` (the hourly poll).
"""

from __future__ import annotations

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
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: What happens to a feed's draft. ``draft``: saved to Drafts. ``queue``: saved
#: and placed in the account's next free posting slot, still a draft. ``auto_publish``:
#: saved and scheduled into a free slot at least an hour ahead (the normal schedule
#: path and its guards) — only when the user chose it.
FEED_MODES = ("draft", "queue", "auto_publish")
#: Why the system paused a feed (``NULL`` while it runs). ``credits``: the
#: user's balance ran out (resumes on the first poll with credits); ``failing``:
#: the feed failed ``ingest.MAX_FAILURES`` polls in a row (resumes when the user
#: turns it on again).
FEED_PAUSE_REASONS = ("credits", "failing")
FEED_ENTRY_STATUSES = ("new", "drafting", "drafted", "skipped", "failed")


class FeedSource(Base):
    __tablename__ = "feed_sources"
    __table_args__ = (
        UniqueConstraint("user_id", "url", name="uq_feed_sources_user_url"),
        CheckConstraint("mode IN ('draft', 'queue', 'auto_publish')", name="ck_feed_sources_mode"),
        CheckConstraint(
            "paused_reason IS NULL OR paused_reason IN ('credits', 'failing', 'plan')",
            name="ck_feed_sources_paused_reason",
        ),
        Index("ix_feed_sources_due", "next_poll_at"),
        Index(
            "ix_feed_sources_mcp_grant_id",
            "mcp_grant_id",
            postgresql_where=text("mcp_grant_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    site_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: The accounts (social_connections ids, as strings) a draft is written for;
    #: the first is the Studio session's account, the rest the draft's targets.
    connection_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="draft", server_default="draft")
    #: The grant (an AI app or API key) that created this auto-publish feed or
    #: armed its publishing (mode, accounts, turning it on); NULL: the user's own.
    #: Set only while ``mode`` is ``auto_publish``. The deliveries
    #: the feed queues are that grant's; revoking it, or its publish scope, turns
    #: the feed off (``sources.stop_grant_feeds``).
    mcp_grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mcp_oauth_grants.id", ondelete="SET NULL"), nullable=True
    )
    #: The user's switch.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    paused_reason: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    paused_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    etag: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    last_modified: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    #: A fixed code (``fetch.FeedFetchError.code`` or ``not_a_feed``), never prose.
    last_error: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    last_polled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    #: NULL until the first successful poll — the one that seeds the back catalogue.
    last_success_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    next_poll_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class FeedEntry(Base):
    __tablename__ = "feed_entries"
    __table_args__ = (
        UniqueConstraint("source_id", "guid_hash", name="uq_feed_entries_source_guid"),
        CheckConstraint(
            "status IN ('new', 'drafting', 'drafted', 'skipped', 'failed')",
            name="ck_feed_entries_status",
        ),
        Index("ix_feed_entries_source_status", "source_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("feed_sources.id", ondelete="CASCADE"), nullable=False
    )
    #: sha256 of the item's guid, else its link.
    guid_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    guid: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    title: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: Plain text, capped (``parse.SUMMARY_MAX``): the Studio brief's body.
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="new", server_default="new")
    #: A fixed code when ``skipped`` / ``failed`` (``stale``, ``no_post``, ``timeout`` …).
    error: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    #: The Studio session the draft was written in, and its turn's task id.
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())
