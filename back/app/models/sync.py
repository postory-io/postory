"""A copy of Postory linked to a Postory account: what changed on each side, and the copy's link.

``SyncJournal`` and ``SyncChange`` are written on both sides, by database
triggers. ``CloudLink`` and ``SyncAlias`` belong to the copy (``services/cloud_link``).
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.database import Base
from app.utils.encrypted_type import EncryptedText


class Xid8(UserDefinedType):
    """A transaction id that never wraps, as an int."""

    cache_ok = True

    def get_col_spec(self, **_):
        return "xid8"

    def result_processor(self, dialect, coltype):
        return lambda value: None if value is None else int(value)


#: A schema read back from the database (the drift check) knows the type too.
ischema_names["xid8"] = Xid8


class SyncJournal(Base):
    """A user whose changes are noted: without this row the triggers write nothing for them."""

    __tablename__ = "sync_journals"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SyncChange(Base):
    """The last change of one record. Only the triggers write it."""

    __tablename__ = "sync_changes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sync_journals.user_id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    row_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    xid: Mapped[int] = mapped_column(Xid8, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    #: Last written by a sweep that frees room on this side: what it deleted, the other side keeps.
    swept: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False, nullable=False)

    __table_args__ = (Index("ix_sync_changes_feed", "user_id", "xid", "seq"),)


class CloudLink(Base):
    """This copy's user linked to their account on Postory Cloud."""

    __tablename__ = "cloud_links"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column("key_encrypted", EncryptedText, nullable=False)
    #: Made from the server's own settings (POSTORY_CLOUD_KEY), not by hand in Settings.
    from_env: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False, nullable=False)
    use_ai: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True, nullable=False)
    sync_content: Mapped[bool] = mapped_column(Boolean, server_default="true", default=True, nullable=False)
    #: What the cloud last said of itself: the account, its access, the networks it connects.
    state: Mapped[dict] = mapped_column(JSONB, server_default="{}", default=dict, nullable=False)
    pull_cursor: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    push_cursor: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class SyncAlias(Base):
    """One record both sides have, and what each held after the last exchange."""

    __tablename__ = "sync_aliases"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cloud_links.user_id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    local_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    #: None while the cloud refuses the record (``error_code``).
    remote_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    local_rev: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    remote_rev: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    #: A post's deliveries as both sides last agreed on them: ``{id: {at, status}}``.
    deliveries: Mapped[dict] = mapped_column(JSONB, server_default="{}", default=dict, nullable=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tries: Mapped[int] = mapped_column(Integer, server_default="0", default=0, nullable=False)
    retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (UniqueConstraint("user_id", "kind", "remote_id", name="uq_sync_aliases_remote"),)
