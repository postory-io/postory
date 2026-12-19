"""A photo (or a document) attached in the Studio chat.

Not a library file and not a post's media: a chat photo owns its own object
``{user_id}/chat/{id}.{ext}`` and is temporary. The browser PUTs to
``incoming_key`` (``chat-incoming/{user_id}/{id}``, a presigned URL valid 15
minutes); the confirm re-encodes those bytes without metadata into ``r2_key``
and deletes the incoming object, so the client can never overwrite a confirmed
photo (``services/chat_attachments/uploads.py``).

``status``: ``pending`` (presigned, not confirmed) · ``uploaded`` (confirmed,
attachable) · ``removed`` (its objects are gone: the user deleted it or its chat,
or the cleanup expired it). A removed row keeps its ``file_size`` so the rolling
daily upload quota still counts it until that window passes; the cleanup prunes
it later (``services/chat_attachments/cleanup.py``). Whether a sent photo shows
as expired or is dropped is the chat state's (``registry.resolve``).
``session_id`` and ``sent_at`` are set when a turn sends it (``bind``); a sent
photo lives until ``expires_at`` (30 days).
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ChatAttachment(Base):
    __tablename__ = "chat_attachments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )
    # The ADK session (a string id) the photo was sent in; NULL until sent.
    session_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    r2_key: Mapped[str] = mapped_column(Text, nullable=False)
    incoming_key: Mapped[str] = mapped_column(Text, nullable=False)
    public_url: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    # The bytes the browser sent, before the re-encode: their MD5 and size. The
    # library's dedup matches them (``media_asset.original_etag``), so the photo
    # saved from the chat and the same file uploaded to the library are one file.
    original_etag: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    original_size: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    # The library file a "From library" copy came from (no FK: deleting the
    # library file never touches the chat's copy).
    source_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    # A document's (PDF, DOCX, TXT, MD): its text read once at the confirm, a PDF's page count and the
    # file's name as the user picked it (``services/chat_attachments/documents.py``). NULL on a photo.
    text_content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    page_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    file_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_chat_attachments_user_created", "user_id", "created_at"),
        Index("ix_chat_attachments_session", "session_id"),
        Index("ix_chat_attachments_status_created", "status", "created_at"),
    )
