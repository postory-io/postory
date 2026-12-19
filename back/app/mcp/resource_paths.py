"""Both spellings of the MCP endpoint — ``/mcp`` and ``/mcp/`` — served as ONE
protected resource, each without a redirect; and the browser pages that used to
live at those paths sent on to the frontend.

Why: a Starlette ``Mount`` never matches its own bare path, so the bare URL
would answer 307 → the slash one, the 401 point at the slash metadata document,
and that document advertise the slash resource.
Clients compare the advertised resource with the URL they were configured with,
strictly — Claude Code refused the connection ("Protected resource .../api/mcp/
does not match expected .../api/mcp"). Both spellings are in real use, so
neither may break.

The public URL moved from ``/api/mcp`` to ``/mcp`` the same day (clean
cut): nothing answers at ``/api/mcp`` any more, tokens bound to it are refused
(``oauth_policy``), and the internal REST routers under ``/api/mcp/oauth``,
``/api/mcp/grants`` and ``/api/mcp/approvals`` are ordinary APIRoutes.

What this module does, and where each half lives:

- ``_MountEntry`` — host routes at exactly ``/mcp`` (bare, every method),
  ``/mcp/``, ``/mcp/connect`` and ``/mcp/approve``. A browser page load (GET
  whose Accept names ``text/html``) is redirected to its frontend page
  (``BROWSER_PAGES``: the endpoint to the public setup page, the others to
  ``/ai-apps…``, query kept); anything else goes to the mount
  exactly as before. The bare entry hands the request on as ``/mcp/``, marking
  the scope so the sub-app knows the client used the bare spelling. No 307.
- ``follow_request_spelling`` — wraps the sub-app's protected endpoint so its
  401/403 ``WWW-Authenticate: resource_metadata=`` names the metadata document
  of the spelling the client used, and a refused ``pst_`` API key gets a 401
  that speaks of the key, not of an OAuth reconnect.
- ``discovery_routes`` — fastmcp's root well-known routes (authorization-server
  metadata + the slash resource document) plus the bare resource document at
  ``/.well-known/oauth-protected-resource/mcp`` and, as a fallback, the same
  document at the root ``/.well-known/oauth-protected-resource``.

Claude's directory address ``/mcp/claude`` (and ``/mcp/claude/``)
is the same endpoint: its entry marks the scope (``DIRECTORY_SCOPE_KEY``),
its 401 names its own metadata document, which advertises it as the resource,
and a call there gets the catalog Claude's directory allows (``claude_catalog``).

Tokens: ``oauth_policy.mcp_resources()`` accepts both spellings as the RFC 8707
``resource`` and as the access-token audience; tokens are MINTED with the
canonical slash audience (``mcp_resource()``).
"""

from __future__ import annotations

import copy
import json

from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.routes import (
    build_resource_metadata_url,
    create_protected_resource_routes,
)
from pydantic import AnyHttpUrl
from starlette.responses import RedirectResponse
from starlette.routing import Match, Mount, Route

from app.config import settings
from app.mcp.observe_transport import MCPTransport400Observer
from app.mcp.links import api_keys_url
from app.mcp.oauth_policy import MCP_PATH, DIRECTORY_PATH, DIRECTORY_SCOPE_KEY, directory_resources, mcp_issuer
from app.mcp.server_card import WEBSITE_PATH, server_card_routes

MCP_MOUNT_PATH = MCP_PATH
#: ASGI scope key the bare entry sets. Absent means the slash spelling.
BARE_SPELLING_SCOPE_KEY = "postory.mcp_bare_path"

#: Root fallback for clients that skip the path-scoped document (RFC 9728 §3.1
#: allows either); it serves the bare-spelling document.
ROOT_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"

#: Host path → the frontend page a browser opening it lands on. The pages lived
#: at these paths until 2026-09-13; links in sent emails and bookmarks still do.
#: The endpoint itself (both spellings) opens the public setup page, the one
#: ``serverInfo.websiteUrl`` names (a person or a directory scanner
#: pasting the MCP URL into a browser gets how to connect; ``/ai-apps`` is
#: Settings and needs a login). Was ``/ai-apps`` for both.
BROWSER_PAGES = {
    MCP_MOUNT_PATH: WEBSITE_PATH,
    f"{MCP_MOUNT_PATH}/": WEBSITE_PATH,
    DIRECTORY_PATH: WEBSITE_PATH,
    f"{DIRECTORY_PATH}/": WEBSITE_PATH,
    f"{MCP_MOUNT_PATH}/connect": "/ai-apps/connect",
    f"{MCP_MOUNT_PATH}/approve": "/ai-apps/approve",
}


def bare_resource() -> str:
    """The resource as the product page spells it: ``<origin>/mcp``."""
    return mcp_issuer()


def _is_page_load(scope) -> bool:
    """A browser navigation, never an MCP client: MCP's GET asks for
    ``text/event-stream`` and its POST/DELETE carry JSON-RPC."""
    if scope.get("method") != "GET":
        return False
    accept = next((v for k, v in scope.get("headers", []) if k == b"accept"), b"")
    return b"text/html" in accept.lower()


class _MountEntry:
    """One exact host path, served by the mount — or, for a browser page load,
    redirected to the frontend page that replaced it."""

    def __init__(self, mount: Mount, path: str) -> None:
        self.mount = mount
        self.bare = path == MCP_MOUNT_PATH
        # Claude's directory address (``oauth_policy.DIRECTORY_PATH``): served by
        # the same endpoint, marked with the spelling it came by.
        self.directory = path if path.startswith(DIRECTORY_PATH) else None
        self.page = BROWSER_PAGES[path]

    async def __call__(self, scope, receive, send) -> None:
        if _is_page_load(scope):
            url = f"{settings.frontend_url.rstrip('/')}{self.page}"
            query = scope.get("query_string", b"").decode("latin-1")
            target = f"{url}?{query}" if query else url
            await RedirectResponse(target, status_code=302)(scope, receive, send)
            return
        scope = dict(scope)
        if self.directory:
            scope["path"] = f"{MCP_MOUNT_PATH}/"
            if scope.get("raw_path") is not None:
                scope["raw_path"] = scope["path"].encode()
            scope[DIRECTORY_SCOPE_KEY] = self.directory
        elif self.bare:
            scope["path"] = scope["path"] + "/"
            if scope.get("raw_path") is not None:
                scope["raw_path"] = bytes(scope["raw_path"]) + b"/"
            scope[BARE_SPELLING_SCOPE_KEY] = True
        match, child_scope = self.mount.matches(scope)
        if match is not Match.FULL:  # the mount's own regex; cannot differ
            raise RuntimeError(f"{MCP_MOUNT_PATH} mount did not match {scope['path']}")
        scope.update(child_scope)
        await self.mount.handle(scope, receive, send)


class _SpellingChallenge:
    """The protected MCP endpoint, challenging with the requested spelling's
    metadata URL. Two copies of fastmcp's ``RequireAuthMiddleware`` that differ
    only in ``resource_metadata_url``; the inner app and scopes are shared."""

    def __init__(self, slash_app) -> None:
        self.slash = slash_app
        self.bare = copy.copy(slash_app)
        self.bare.resource_metadata_url = build_resource_metadata_url(
            AnyHttpUrl(bare_resource())
        )
        # The directory address, each spelling challenged with its own document.
        self.directory = {}
        for path, resource in zip((DIRECTORY_PATH, f"{DIRECTORY_PATH}/"), directory_resources()):
            self.directory[path] = copy.copy(slash_app)
            self.directory[path].resource_metadata_url = build_resource_metadata_url(AnyHttpUrl(resource))

    async def __call__(self, scope, receive, send) -> None:
        directory = scope.get(DIRECTORY_SCOPE_KEY)
        if directory:
            app = self.directory[directory]
        else:
            app = self.bare if scope.get(BARE_SPELLING_SCOPE_KEY) else self.slash
        if _refused_api_key(scope):
            await _send_api_key_refusal(send, app.resource_metadata_url)
            return
        await app(scope, receive, send)


#: fastmcp's own 401 tells the client to "clear authentication tokens in your
#: MCP client and reconnect" — true for an OAuth token, wrong for a ``pst_`` key
#: the user pasted, which no reconnect renews. ASCII only: it is also a header.
API_KEY_REFUSED = (
    "This API key is invalid or revoked. Check the key, or create a new one "
    "in Postory under Settings > API keys."
)


def _refused_api_key(scope) -> bool:
    """A ``pst_`` Bearer key the auth backend did not accept
    (``oauth_provider.load_access_token`` → ``api_key_auth.verify_api_key``)."""
    if scope.get("type") != "http" or isinstance(scope.get("user"), AuthenticatedUser):
        return False
    return any(
        name.lower() == b"authorization" and value[:11].lower() == b"bearer pst_"
        for name, value in scope.get("headers", [])
    )


async def _send_api_key_refusal(send, resource_metadata_url) -> None:
    challenge = f'Bearer error="invalid_token", error_description="{API_KEY_REFUSED}"'
    if resource_metadata_url:
        challenge += f', resource_metadata="{resource_metadata_url}"'
    body = json.dumps({
        "error": "invalid_token",
        "error_description": API_KEY_REFUSED,
        "settings_url": api_keys_url(),
    }).encode()
    await send({
        "type": "http.response.start",
        "status": 401,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"www-authenticate", challenge.encode()),
        ],
    })
    await send({"type": "http.response.body", "body": body})


def follow_request_spelling(sub_app) -> None:
    """Wrap the sub-app's ``/`` endpoint. Fails at boot, not at a client's
    first connect, if fastmcp stops building that endpoint the way we read it."""
    for route in sub_app.routes:
        if (
            isinstance(route, Route)
            and route.path == "/"
            and hasattr(route.app, "resource_metadata_url")
        ):
            route.app = MCPTransport400Observer(_SpellingChallenge(route.app))
            return
    raise RuntimeError("MCP endpoint route not found in fastmcp http_app()")


def discovery_routes(provider) -> list[Route]:
    """Root well-known routes for both spellings (see the module docstring)."""
    routes = provider.get_well_known_routes(mcp_path="/")
    # Same scope list fastmcp's OAuthProvider.get_routes advertises for the
    # slash document; tests/unit/mcp/test_mcp_resource_spellings.py holds the
    # two documents equal apart from `resource`.
    options = provider.client_registration_options
    scopes = (
        options.valid_scopes
        if options and options.valid_scopes
        else provider.required_scopes
    )
    bare = create_protected_resource_routes(
        resource_url=AnyHttpUrl(bare_resource()),
        authorization_servers=[provider.issuer_url],
        scopes_supported=scopes,
    )
    root = Route(
        ROOT_RESOURCE_METADATA_PATH,
        endpoint=bare[0].endpoint,
        methods=["GET", "OPTIONS"],
    )
    directory = [
        route
        for resource in directory_resources()
        for route in create_protected_resource_routes(
            resource_url=AnyHttpUrl(resource),
            authorization_servers=[provider.issuer_url],
            scopes_supported=scopes,
        )
    ]
    return [*routes, *bare, root, *directory]


def install_mcp_routes(app, mcp_app, provider) -> None:
    """Mount the MCP sub-app at ``/mcp`` with both spellings, the browser-page
    redirects, the Server Card and its root discovery. The exact entries
    precede the mount — a route registered after the mount never wins over it
    (``/mcp/server-card``)."""
    mount = Mount(MCP_MOUNT_PATH, app=mcp_app)
    for path in BROWSER_PAGES:
        app.router.routes.append(Route(path, endpoint=_MountEntry(mount, path)))
    app.router.routes.extend(server_card_routes())
    app.router.routes.append(mount)
    app.router.routes.extend(discovery_routes(provider))
