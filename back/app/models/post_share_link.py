"""A public, read-only preview link for one post.

The token is the whole capability: anyone holding ``/p/<token>`` sees the
post's effective per-account versions (``services/post_share_links.py``), and
nothing else. One LIVE link per post (a partial unique index on ``post_id``
where ``revoked_at IS NULL``); revoking stamps ``revoked_at`` and the token
answers 404 from then on. A new link after a revoke is a new token, so a
revoked URL never comes back to life.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PostShareLink(Base):
    __tablename__ = "post_share_links"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # ``secrets.token_urlsafe(24)``: 192 random bits, 32 URL-safe characters.
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    # The post's owner who made it (the web button, MCP or the public API).
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_post_share_links_live_post",
            "post_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_post_share_links_created_by", "created_by"),
    )
