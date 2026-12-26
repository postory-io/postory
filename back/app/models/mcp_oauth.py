"""OAuth 2.1 authorization-server storage for the MCP server.

Clients come from RFC 7591 dynamic registration (Claude, ChatGPT, Inspector);
``client_data`` holds the serialized ``OAuthClientInformationFull``. A
DCR-generated ``client_secret`` (only for clients that don't register as
public) lives in that JSONB in plaintext — the SDK's ``ClientAuthenticator``
compares the stored value, so it cannot be hashed.

``mcp_oauth_grants`` is the authority on what a connector may do. One LIVE
grant per ``(user_id, client_id)`` — a partial unique index holds that, it is
not a convention — created when the user approves the consent page and revoked
when they disconnect, when they re-consent (the earlier grant is replaced), or
when a refresh token is replayed. Every MCP call re-reads the grant row, so a
scope change or a revoke applies to the next call in both directions. The JWT's
own ``scp`` claim never decides the ceiling: that comes from ``client_data``'s
registered ``scope`` (``mcp/auth._registered_scopes``), with ``scp`` only as a
floor and as the fallback when the client row has been swept.

Refresh tokens are stored as S hashes and rotated on every use; a
rotation chain stays inside one grant (``grant_id`` NOT NULL, CASCADE).
``token_version`` is the user's ``users.token_version`` at consent time; a
mismatch means the grant was invalidated ("log out everywhere", password
reset, ban) and the token must be rejected — that is how those three events
kill every connector without touching a grant row.

``mcp_audit_events`` is the security record of what an agent did: one row per
tool call, written best-effort from the registry decorator. It holds ids,
counts, lengths and hashes — never post content, never a full URL.

``mcp_call_logs`` is the opposite on purpose: the CONTENT of each tool call and
public API request (what was sent, what was answered), kept 30 days for
Postory's own product analysis (``mcp/call_log.py``). Never a security record,
never read back into a model's context.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class McpOAuthClient(Base):
    __tablename__ = "mcp_oauth_clients"

    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_data: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    last_used_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class McpOAuthGrant(Base):
    """What one MCP client may do on one user's behalf, right now."""

    __tablename__ = "mcp_oauth_grants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # No FK to mcp_oauth_clients: clients are swept independently (an abandoned
    # DCR registration is junk), and losing the client row must not cascade the
    # security record of what its grant was allowed to do.
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ``oauth`` (an AI app through the consent page) | ``api_key`` —
    #: a ``pst_`` key is a grant too (``models/api_key.py``), with
    #: ``client_id = "apikey:<key id>"`` and no ``McpOAuthClient`` row. The AI
    #: apps list shows ``oauth`` only; the API keys tab shows ``api_key``.
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="oauth", server_default="oauth"
    )
    #: The effective scopes. Read on EVERY call — never the token's ``scp``.
    scopes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    #: ``users.token_version`` at consent. A bump elsewhere kills this grant.
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    #: Written at most once per 5 minutes per grant (see mcp/auth.py) — a chatty
    #: agent must not turn every tool call into a write.
    last_used_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_used_tool: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    #: The owner paused THIS app (Settings → AI apps). Not a revoke: the grant,
    #: its scopes and its token chain all survive, so resuming needs no
    #: reconnect. While it is set every tool call is refused with ``app_paused``
    #: and a queued delivery is skipped exactly as under the account-wide pause
    #: (``mcp/registry``, ``services/publish/mcp_authorization``). NULL = live.
    paused_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: user | reconsent | client_revoke | refresh_reuse
    revoked_reason: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    __table_args__ = (
        Index("ix_mcp_oauth_grants_user_revoked", "user_id", "revoked_at"),
        # One LIVE grant per client, held by the database. Revoked rows stay
        # (they are the history Settings and the audit trail read), so the
        # uniqueness has to be partial.
        Index(
            "uq_mcp_grants_live",
            "user_id",
            "client_id",
            unique=True,
            postgresql_where=revoked_at.is_(None),
        ),
    )


class McpOAuthRefreshToken(Base):
    __tablename__ = "mcp_oauth_refresh_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: A rotation chain never leaves its grant — revoking the grant kills the
    #: whole chain, and the chain cannot outlive it.
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_oauth_grants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Snapshot at mint time, kept for forensics. NOT the authority on what the
    #: connector may do — ``mcp_oauth_grants.scopes`` is (see oauth_store).
    scopes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class McpAuditEvent(Base):
    """One row per MCP tool call. Security record, not a product surface."""

    __tablename__ = "mcp_audit_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Deliberately no FK on grant_id / the three target ids: the audit row is
    # evidence and must survive the thing it describes being deleted.
    grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    client_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_class: Mapped[str] = mapped_column(String(16), nullable=False)
    #: How the call arrived: ``mcp`` | ``rest`` (``mcp/guard.py``). NULL on rows
    #: written before the column existed (all of them MCP) and on Settings and
    #: OAuth rows, which are not tool calls.
    transport: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    #: ok | error | refused | denied | rate_limited | timeout — ``error`` is our
    #: failure only, ``refused`` a request we declined that the caller can
    #: resolve (``mcp/errors.AUDIT_STATUSES``).
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    #: Ids, counts, lengths, a URL's HOST only, sha256 of content. Never
    #: content, never a full URL (prompt-injection rule 1).
    args_summary: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    target_post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    target_publish_task_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    target_scheduled_post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_mcp_audit_events_user_created", "user_id", "created_at"),
        Index("ix_mcp_audit_events_created", "created_at"),
    )


class McpCallLog(Base):
    """One row per MCP tool call, WITH its content: what the AI app sent and
    what Postory answered. Product-improvement log, 30 days (``mcp/call_log``).
    """

    __tablename__ = "mcp_call_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # No FK, like the audit row: a revoked grant or a swept client must not
    # take the log with it before its 30 days are up.
    grant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    client_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    #: Snapshot of the DCR ``client_name`` — the client row is purged later.
    client_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ok | error | refused | denied | rate_limited | timeout | rejected (FastMCP
    #: refused the call before the tool wrapper ran: unknown tool, invalid
    #: arguments) — as the audit row's (``mcp/errors.AUDIT_STATUSES``)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    #: The arguments as sent, JSON-safe; over the cap, a truncated JSON string.
    args: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    #: The text the model received (result or error body), capped.
    response_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: True when ``args`` or ``response_text`` was cut to the cap.
    truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_mcp_call_logs_user_created", "user_id", "created_at"),
        Index("ix_mcp_call_logs_created", "created_at"),
    )
