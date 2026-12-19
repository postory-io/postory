"""Postory's OAuth app on one Mastodon server.

Mastodon has no central developer portal: an app registers itself on each
server through ``POST /api/v1/apps`` and gets its ``client_id`` and
``client_secret`` at once. One row per (server, redirect URI) — dev, a
worktree stack and prod each call back to their own address, and a server
holds the redirect URIs an app registered with. The secret is a password:
encrypted at rest like every connection token (``EncryptedText``).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.encrypted_type import EncryptedText


class MastodonApp(Base):
    """The client credentials Postory registered on one Mastodon server."""

    __tablename__ = "mastodon_apps"
    __table_args__ = (UniqueConstraint("instance", "redirect_uri", name="uq_mastodon_apps_instance_redirect"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    #: The server's host, lower-case and IDNA-encoded (``mastodon.social``).
    instance: Mapped[str] = mapped_column(String(255), nullable=False)
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    client_id: Mapped[str] = mapped_column(Text, nullable=False)
    client_secret: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    #: The space-separated scopes the app registered with; a connect asks for these.
    scopes: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
