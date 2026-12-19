"""Who the MCP server is, said once: ``serverInfo`` and the public Server Card.

(Manufact's MCP quality check): the handshake
named only ``name`` and ``version``, so directories and clients had no title,
description, website or icon to show, and no document described the endpoint
before a client connected. Both now come from the constants below, so the
``initialize`` answer and the card cannot drift apart.

- :func:`apply_server_identity` — the ``serverInfo`` fields FastMCP's
  constructor does not take (``title``, ``description``), set on its low-level
  server before the first handshake; ``website_url`` and ``icons`` go to the
  constructor (``server.py``).
- :func:`server_card` — an MCP Server Card (schema v1): who, which
  version, where (``remotes``: the streamable-http URL users add). OAuth is
  discovered as it always was — the 401 names the RFC 9728 document — and the
  card points at it under its own ``_meta`` key, since the v1 schema has no
  auth field.
- :func:`server_card_routes` — the card at the SEP's recommended
  ``/mcp/server-card`` and at the root ``/.well-known/mcp.json`` and
  ``/.well-known/mcp/server-card.json`` that scanners probe (Manufact reads
  ``/.well-known/mcp.json``). Public and static; ``/.well-known/`` and ``/mcp/``
  are CORS-open (``middleware/mcp_cors.py``) and proxied to the backend by the
  public proxy.

Copy follows: "Your AI social media
studio"; nothing about voice, style or account health, and no
image or video generation (every client reads this, the directory address
``/mcp/claude`` included — engineering.md).
"""

from __future__ import annotations

from urllib.parse import urlsplit

from mcp.server.auth.routes import build_resource_metadata_url
from mcp.types import Icon
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.config import settings
from app.mcp.oauth_policy import MCP_PATH, mcp_issuer
from app.mcp.version import server_version

#: ``serverInfo.name``: stable, what clients key on. Never change it.
SERVER_NAME = "Postory"
#: ``serverInfo.title``: what a client or directory shows a person.
SERVER_TITLE = "Postory"
#: What the server helps an agent do. At most 100 characters: the Server Card
#: schema's cap, and one string serves both documents.
SERVER_DESCRIPTION = (
    "Run your social media with AI: create, schedule and publish posts, "
    "answer replies, read stats."
)
#: The card's name, as the official MCP registry (registry.modelcontextprotocol.io) names a server: its
#: owner's domain reversed, then the server's own name.
CARD_NAME = ".".join(reversed((urlsplit(settings.public_origin()).hostname or "localhost").split("."))) + "/postory"
CARD_SCHEMA = "https://static.modelcontextprotocol.io/schemas/v1/server-card.schema.json"

#: The page that tells a person how to add the server: the site's public one where
#: there is a site (Settings need a login).
WEBSITE_PATH = settings.MCP_GUIDE_PATH
#: Square icons served by the frontend (``front/src/app/icon0.svg``, the
#: favicon; ``front/public/web-app-manifest-512x512.png``).
ICON_FILES = (
    ("/icon0.svg", "image/svg+xml", ["any"]),
    ("/web-app-manifest-512x512.png", "image/png", ["512x512"]),
)

#: Where the card is served (see the module docstring).
CARD_PATHS = (
    f"{MCP_PATH}/server-card",
    "/.well-known/mcp/server-card.json",
    "/.well-known/mcp.json",
)


def _site() -> str:
    return settings.frontend_url.rstrip("/")


def website_url() -> str:
    return f"{_site()}{WEBSITE_PATH}"


def server_icons() -> list[Icon]:
    return [Icon(src=f"{_site()}{path}", mime_type=mime, sizes=sizes) for path, mime, sizes in ICON_FILES]


def apply_server_identity(server) -> None:
    """Set ``serverInfo.title`` and ``.description`` on a FastMCP server.

    FastMCP 4.1's constructor takes ``website_url`` and ``icons`` but not these
    two, while the low-level server it builds reads both into every
    ``initialize`` answer. Fails at boot if that server stops carrying them.
    """
    low = server._mcp_server
    for field in ("title", "description"):
        if not hasattr(low, field):
            raise RuntimeError(f"MCP low-level server has no serverInfo field {field!r}")
    low.title = SERVER_TITLE
    low.description = SERVER_DESCRIPTION


def server_card() -> dict:
    """The MCP Server Card (v1 schema)."""
    return {
        "$schema": CARD_SCHEMA,
        "name": CARD_NAME,
        "title": SERVER_TITLE,
        "description": SERVER_DESCRIPTION,
        "version": server_version(),
        "websiteUrl": website_url(),
        "icons": [icon.model_dump(by_alias=True, exclude_none=True) for icon in server_icons()],
        "remotes": [{"type": "streamable-http", "url": mcp_issuer()}],
        "_meta": {
            "io.postory/auth": {
                "type": "oauth2",
                # The bare spelling's RFC 9728 document, as the 401 for
                # ``/mcp`` names it (``resource_paths``).
                "protectedResourceMetadata": str(build_resource_metadata_url(AnyHttpUrl(mcp_issuer()))),
            },
        },
    }


async def _card(request: Request) -> JSONResponse:
    return JSONResponse(server_card(), headers={"Cache-Control": "public, max-age=3600"})


def server_card_routes() -> list[Route]:
    return [Route(path, endpoint=_card, methods=["GET"]) for path in CARD_PATHS]
