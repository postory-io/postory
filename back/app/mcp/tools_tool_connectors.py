"""MCP tools that manage the user's tool connectors — the outside services
(Notion, Canva, Airtable, a custom MCP server…) Postory's own chat reads for
posts. ``/api/v1/tool-connectors`` runs the same
operations. The SURFACE; the work is ``tool_connector_ops.py``.

Manage only: a connector's own tools are never callable through Postory's MCP
or API. Reads (list, link, activity) sit on the base scope, free; the writes on
``postory:drafts`` as every change of the user's Postory settings does
(``update_instructions``, ``delete_skill``): no new scope.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Optional

import anyio.to_thread
from pydantic import Field

from app.mcp import tool_connector_ops as ops
from app.mcp.auth import resolve_caller
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, ToolClass, mcp_tool
from app.services.tool_connectors.manage import NAME_MAX_CHARS

ConnectionId = Annotated[str, Field(max_length=36, description="Connection Id: from `list_tool_connectors`.")]
Policies = Annotated[Optional[dict[Annotated[str, Field(max_length=128)], ops.Policy]], Field(max_length=200)]


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List tool connectors")
async def list_tool_connectors(connection_id: Annotated[Optional[str], Field(max_length=36)] = None) -> dict:
    """The user's tool connectors: services Postory's chat reads (Notion, Canva…), not callable here. `status` (review: a tool changed); `catalog`: what can connect; `connection_id`: that one's `tools` and `policy`. Free."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(ops.list_connectors, caller, connection_id)


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Get a link to connect a tool")
async def get_tool_connector_link(slug: ops.ConnectorSlug) -> dict:
    """A link (`connect_url`) where the user connects `slug` in Postory, signing in to that service; `custom`: any HTTPS MCP server. Then `list_tool_connectors`."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(ops.connect_link, caller, slug)


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, idempotent=True,
    destructive=True,  # Replaces the connector's switch, its tools' policies or its name.
    title="Change a tool connector",
)
async def update_tool_connector(
    connection_id: ConnectionId,
    enabled: Optional[bool] = None,
    policies: Policies = None,
    name: Annotated[Optional[str], Field(max_length=NAME_MAX_CHARS)] = None,
) -> dict:
    """Turn a tool connector on or off, set tools' `policies` (name: always, ask, off) or rename it; only what is sent changes. `always` on a tool not `read_only` is refused: the user sets it, and approves a `review`, in Settings → Connectors."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        partial(ops.update_connector, caller, connection_id, enabled=enabled, policies=policies, name=name),
    )


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, destructive=True, open_world=True,
    title="Disconnect a tool connector",
)
async def disconnect_tool_connector(connection_id: ConnectionId) -> dict:
    """Disconnect a tool connector: its sign-in revoked at the service where it can be, it and its tokens deleted."""
    caller = resolve_caller()
    return await ops.disconnect_connector(caller, connection_id)


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List tool connector activity")
async def list_tool_connector_activity(
    limit: Annotated[int, Field(ge=1, le=ops.ACTIVITY_MAX)] = ops.ACTIVITY_DEFAULT,
    offset: Annotated[int, Field(ge=0, le=ops.ACTIVITY_MAX_OFFSET)] = 0,
) -> dict:
    """Calls Postory's chat made to the user's tool connectors (`tool`, `status`, `error_code`) and their events, newest first; no arguments or results. Next page: `offset` = `next_offset`. Free."""
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(partial(ops.activity, caller, limit, offset))
