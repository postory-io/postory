"""Tool connectors: the Postory Agent as an MCP client to a user's outside services.

``tool_connections`` is one user's connection to one MCP server (a catalog entry
such as Notion, or a custom HTTPS URL). Every secret on it — the access and
refresh token, an API key, a client secret — is ``EncryptedText`` and is read
only in the ``back`` role (the agent-worker has no TOKEN_ENCRYPTION_KEY, audit
A22). ``oauth_meta`` holds the non-secret facts a later refresh needs (issuer,
token endpoint, resource). ``tools_snapshot`` is the approved tool list the model
may see (name, description, input schema, annotations, hash, policy);
``pending_snapshot`` is the live list when it differs, for the user's review.

``tool_connector_oauth_clients`` caches our registration at an authorization
server per (issuer, redirect URI), so one environment registers once per server.

``tool_connector_calls`` is the call log the broker writes (content cut to 16 KB,
30 days); ``tool_connector_pending_calls`` holds a write the model asked for and
the user must approve (A2's approval state machine); ``tool_connector_events`` is the content-free security record
(connected, disconnected, refresh_failed, tool_changed, ssrf_refused,
snapshot_approved). Neither ever holds a token.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.encrypted_type import EncryptedText


def _now() -> datetime:
    return datetime.now(UTC)


class ToolConnection(Base):
    """One user's connection to one MCP server."""

    __tablename__ = "tool_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "server_url", name="uq_tool_connections_user_server"),
        Index("uq_tool_connections_user_chat_slug", "user_id", "chat_slug", unique=True,
              postgresql_where=text("chat_slug IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: A catalog slug (``notion``) or ``custom``.
    provider_slug: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    #: The ``@slug`` a chat names it by, chosen once at connect and never recomputed
    #: (``services/at_namespace.allocate_chat_slug``).
    chat_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    server_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    #: ``connected`` | ``reconnect`` | ``review`` | ``error``.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="connected", server_default="connected")
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    #: ``oauth`` | ``api_key`` | ``none`` (a custom server that asks for no auth).
    auth_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    client_id: Mapped[Optional[str]] = mapped_column(String(2048), nullable=True)
    client_secret: Mapped[Optional[str]] = mapped_column(EncryptedText, nullable=True)
    #: ``pre`` | ``cimd`` | ``dcr``.
    registration_method: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    access_token: Mapped[Optional[str]] = mapped_column(EncryptedText, nullable=True)
    refresh_token: Mapped[Optional[str]] = mapped_column(EncryptedText, nullable=True)
    api_key: Mapped[Optional[str]] = mapped_column(EncryptedText, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    scopes: Mapped[Optional[str]] = mapped_column(String(2048), nullable=True)
    #: Non-secret facts a refresh or a revoke needs: issuer, token_endpoint,
    #: revocation_endpoint, resource, token_endpoint_auth_method.
    oauth_meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    tools_snapshot: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    pending_snapshot: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    tools_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    #: A fresh random value at every connect and reconnect: the grant behind the row.
    #: A pending approval made under one identity never runs under another (a
    #: reconnect may be another account at the same server).
    identity: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ToolConnectorOAuthClient(Base):
    """Our client registration at one authorization server, for one redirect URI."""

    __tablename__ = "tool_connector_oauth_clients"
    __table_args__ = (
        UniqueConstraint("issuer", "redirect_uri", name="uq_tool_connector_oauth_clients_issuer_redirect"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    issuer: Mapped[str] = mapped_column(String(2048), nullable=False)
    redirect_uri: Mapped[str] = mapped_column(String(2048), nullable=False)
    client_id: Mapped[str] = mapped_column(String(2048), nullable=False)
    client_secret: Mapped[Optional[str]] = mapped_column(EncryptedText, nullable=True)
    registration_method: Mapped[str] = mapped_column(String(8), nullable=False)
    token_endpoint_auth_method: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ToolConnectorCall(Base):
    """One tool call the agent made through a connection (the broker writes it)."""

    __tablename__ = "tool_connector_calls"
    __table_args__ = (
        Index("ix_tool_connector_calls_user_created", "user_id", "created_at"),
        Index("ix_tool_connector_calls_created", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    connection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tool_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: The connection's name at call time, so the Activity tab reads after a disconnect.
    connection_name: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    #: The model's tool-call id, claimed once (a retry returns the stored outcome).
    call_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, unique=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    turn_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    tool: Mapped[str] = mapped_column(String(128), nullable=False)
    #: ``read`` | ``write``.
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    #: ``auto`` | ``approved`` | ``denied`` | ``pending``.
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    result_size: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    args_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    #: A write's whole arguments (``broker_results.args_hash``), written before it is sent: ``args_json`` is masked and
    #: cut. The same write asked again in the chat is known by it (``broker_checks.same_write``).
    args_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    result_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # The wall clock, not the transaction's now(): two rows of one transaction keep their order.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, server_default=func.now(), nullable=False,
    )


class ToolConnectorPendingCall(Base):
    """A write the model asked for that waits on the user's Approve or Deny.

    Bound to the user, the connection and its identity, the originating turn and
    model call, the canonical arguments (their hash) and the tool's approved
    snapshot hash: an approval runs exactly this call, once, and only while the
    tool and the grant are what they were. ``status``: ``pending`` -> ``approved``
    -> ``executing`` -> ``done``, or ``denied`` | ``expired`` | ``stale``.
    """

    __tablename__ = "tool_connector_pending_calls"
    __table_args__ = (
        Index("ix_tool_connector_pending_calls_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tool_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    connection_identity: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    origin_turn_id: Mapped[str] = mapped_column(String(128), nullable=False)
    origin_call_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    #: The server's own tool name (not the model-facing ``<prefix>__<tool>``).
    tool: Mapped[str] = mapped_column(String(128), nullable=False)
    tool_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    args_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    args_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    #: The approval's execution claim (a new call id from the card-button turn).
    exec_call_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, unique=True)
    approval_turn_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    #: What the approved run answered, returned as-is to a retry.
    outcome_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, server_default=func.now(), nullable=False,
    )


class ToolConnectorEvent(Base):
    """A content-free security or audit event of a user's tool connections."""

    __tablename__ = "tool_connector_events"
    __table_args__ = (
        Index("ix_tool_connector_events_user_created", "user_id", "created_at"),
        Index("ix_tool_connector_events_created", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    connection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tool_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: The connection's name when the event was written: Activity still names it after a disconnect.
    connection_name: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, server_default=func.now(), nullable=False,
    )
