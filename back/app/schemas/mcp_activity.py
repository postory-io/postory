"""Safe, user-facing views of the MCP security record."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

#: ``mcp/errors.AUDIT_STATUSES``: ``error`` is Postory's own failure only;
#: ``refused`` a request it declined that the caller can resolve.
McpActivityStatus = Literal["ok", "error", "refused", "denied", "rate_limited", "timeout"]

#: Who is behind a grant (``services/mcp_client_names.ClientIdentity``): an AI
#: app over OAuth or a ``pst_`` API key. The web words the kind in
#: the viewer's language before ``client_label``, the name alone.
McpClientKind = Literal["ai_app", "api_key"]

#: How a tool call came: over MCP or as a ``/api/v1`` request.
McpCallChannel = Literal["mcp", "api"]


class McpActivityApp(BaseModel):
    client_id: str
    #: One English string ("Claude", "API key · n8n") — the admin views read it.
    client_name: str | None = None
    client_kind: McpClientKind | None = None
    client_label: str | None = None
    connected: bool


class McpActivityReply(BaseModel):
    """One reply an ``answer_replies`` call sent or queued, read at request time
    from the delivery the audit row names (``services/mcp_activity_replies``)."""

    slot: int
    #: The handle of the account answered, without ``@``.
    handle: str | None = None
    #: The received reply's platform id.
    reply_to: str | None = None
    #: The reply's text, clipped.
    text: str
    #: ``posted`` · ``posting`` · ``scheduled`` · ``error`` · ``cancelled`` ·
    #: ``skipped`` · ``reminded`` — the product's own status words.
    outcome: str | None = None
    scheduled_at: datetime | None = None
    platform_post_id: str | None = None
    #: The answer's own page on its platform (X, Threads or Bluesky), once posted.
    platform_post_url: str | None = None
    connection_id: str | None = None
    post_id: str | None = None


class McpActivityEvent(BaseModel):
    id: str
    client_id: str | None = None
    #: One English string ("Claude", "API key · n8n") — the admin views read it.
    client_name: str | None = None
    client_kind: McpClientKind | None = None
    client_label: str | None = None
    grant_id: str | None = None
    tool: str
    tool_class: str
    #: None on a Settings or OAuth row, which is not a call.
    channel: McpCallChannel | None = None
    status: str
    error_code: str | None = None
    created_at: datetime
    latency_ms: int | None = None
    metadata: dict[str, str | int | float | bool]
    target_post_id: str | None = None
    target_publish_task_id: str | None = None
    target_scheduled_post_id: str | None = None
    #: ``answer_replies`` only: one line per delivery, in slot order.
    replies: list[McpActivityReply] | None = None


class McpActivityResponse(BaseModel):
    events: list[McpActivityEvent]
    next_cursor: str | None = None
    apps: list[McpActivityApp]
    tools: list[str]
    retention_days: int
