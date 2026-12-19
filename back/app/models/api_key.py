"""API keys: a ``pst_`` key is one MCP grant (plan "…").

Each row is 1:1 with an ``McpOAuthGrant`` of kind ``api_key``
(``client_id = "apikey:<this id>"``), so a key inherits everything that already
hangs off a grant: its scopes, the per-app pause, revoke with its queued
deliveries cancelled (``mcp/grant_lifecycle.revoke_row``), ``last_used_at`` and
the audit trail. The grant is the authority on what the key may do and whether
it is still live; this row holds only how the key is recognised.

The key is ``pst_<lookup_id>_<secret>``: ``lookup_id`` is the public, indexed
half; only the S of the 256-bit secret is stored, and the plaintext is
shown once (``services/api_keys.py``). A rotation keeps the same grant and the
same lookup id, moving the old hash to ``previous_secret_hash`` until
``previous_valid_until`` (24 h), so a script can switch over without a gap and
nothing queued under the grant is lost.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_oauth_grants.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    #: The public half of the key — unique, so verification is one indexed read.
    lookup_id: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    #: sha256 hex of the secret half. Never the secret.
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The secret replaced by the last rotation, valid until ``previous_valid_until``.
    previous_secret_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    previous_valid_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The secret's last four characters, so the list can tell two keys apart.
    last_four: Mapped[str] = mapped_column(String(4), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    rotated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
