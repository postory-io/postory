"""How a stored connection authenticates to its server — the one reader of its secrets.

Runs in the ``back`` role only: the agent-worker has no TOKEN_ENCRYPTION_KEY
and must never call this. A1 hands back what is stored; A2 adds the
refresh here (under a row lock: Notion's refresh token is single-use, a reuse
revokes the grant), so every caller — the routes and the broker — gets a fresh
token through this one function.
"""

from __future__ import annotations

from app.config import settings
from app.models.tool_connector import ToolConnection
from app.services.tool_connectors.errors import ENCRYPTION_UNAVAILABLE, ToolConnectorError
from app.services.tool_connectors.mcp_client import ServerAuth


def require_key() -> None:
    """Refuse to store or read a token where it would not be encrypted."""
    if not settings.token_encryption_key or settings.is_agent_worker:
        raise ToolConnectorError(ENCRYPTION_UNAVAILABLE, "Connectors are not available right now.")


def known(connection: ToolConnection, *more: str | None) -> tuple[str, ...]:
    """Every secret value of the connection (and ``more``): what an answer may not echo."""
    values = (connection.access_token, connection.refresh_token, connection.api_key, connection.client_secret, *more)
    return tuple(v for v in values if v)


def server_auth(connection: ToolConnection) -> ServerAuth:
    """The bearer the server expects: the OAuth access token, the user's API key, or
    none — with the connection's secrets to scrub from its answers."""
    require_key()
    if connection.auth_kind == "oauth":
        return ServerAuth(bearer=connection.access_token, known=known(connection))
    if connection.auth_kind == "api_key":
        return ServerAuth(bearer=connection.api_key, known=known(connection))
    return ServerAuth(known=known(connection))
