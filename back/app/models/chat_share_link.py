"""A public, read-only link for one Postory Agent chat.

The token is the whole capability: anyone holding ``/share/<token>`` reads the chat as it
stands now (``services/shared_chat_view.py``), and nothing else. One LIVE link per chat (a
partial unique index where ``revoked_at IS NULL``); making the chat private stamps
``revoked_at`` and the token answers 404 from then on. Public again is a new token, so an
old URL never comes back to life.

``session_id`` has no foreign key: ADK owns ``sessions``. A chat's deletion removes its rows
in the same transaction (``adk_session_queries``), and a read of a missing chat is a 404.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ChatShareLink(Base):
    __tablename__ = "chat_share_links"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # ``secrets.token_urlsafe(24)``: 192 random bits, 32 URL-safe characters.
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # The chat's owner, the only one who can make its link.
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_chat_share_links_live_chat",
            "user_id",
            "session_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )
