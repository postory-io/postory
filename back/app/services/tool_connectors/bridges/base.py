"""What a bridge raises; ``mcp_client`` turns it into its own errors."""

from __future__ import annotations


class AuthRejected(Exception):
    """The service refused the user's key: the connection needs a new one (Reconnect)."""


class UnknownMethod(Exception):
    """An MCP method the bridge does not speak: a JSON-RPC error, as a server's."""


class Refused(Exception):
    """The service answered with an error: in a call, the tool's error text."""
