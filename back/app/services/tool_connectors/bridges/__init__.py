"""Connectors we serve ourselves: a service with an API but no hosted MCP server.

A bridge answers the few MCP messages ``mcp_client`` speaks (``initialize``,
``tools/list``, ``tools/call``) in process, over the service's own REST API with
the user's key: the broker, approvals, snapshots, Activity and the save to Media
run on it as on any remote server. ``mcp_client._open`` asks :func:`find` first.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.services.tool_connectors.bridges import minimax


class Bridge(Protocol):
    SERVER_URL: str

    async def rpc(self, method: str, params: dict | None, bearer: str | None, deadline_at: float) -> dict[str, Any]: ...


_BRIDGES: dict[str, Any] = {minimax.SERVER_URL: minimax}


def find(server_url: str) -> Bridge | None:
    return _BRIDGES.get(server_url)
