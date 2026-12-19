"""Wildcard CORS for the MCP surface only.

MCP clients (Inspector, browser-based agents) fetch ``/mcp``, ``/mcp/*`` and
the root ``/.well-known/oauth-*`` discovery documents from arbitrary origins.
Those endpoints are bearer-token based with no cookies, so ``*`` without
credentials is the standard posture — but the app-wide CORSMiddleware is
credentialed and allowlisted, and Starlette's CORSMiddleware cannot be
path-scoped. This wrapper applies a second, wildcard CORSMiddleware to just
the MCP paths.

Origins on the app allowlist (the frontend itself, e.g. the consent page in
dev at :5550) are passed through to the inner credentialed middleware
instead — running both would emit duplicate Access-Control-Allow-Origin
headers, which browsers reject.
"""

from __future__ import annotations

from starlette.middleware.cors import CORSMiddleware
from starlette.responses import Response

#: The MCP server moved from ``/api/mcp`` to ``/mcp``. The three
#: internal REST routers left under ``/api/mcp`` (consent, grants, approvals)
#: keep exactly the treatment the old ``/api/mcp`` prefix gave them; the dead
#: public paths beside them (``/api/mcp``, ``/api/mcp/register``…) get none.
_MCP_EXACT = "/mcp"
_MCP_PREFIXES = (
    "/mcp/",
    "/.well-known/",
    "/api/mcp/oauth",
    "/api/mcp/grants",
    "/api/mcp/approvals",
    # The upload card: an AI host's sandboxed iframe uploads here
    # with an upload token in Authorization, no cookies — so `*` without
    # credentials, like /mcp itself.
    "/api/mcp/uploads",
)

# Methods the MCP surface serves. Used only for the bare-OPTIONS reply below.
_MCP_ALLOW = "GET, POST, DELETE, OPTIONS"


class McpWildcardCORSMiddleware:
    def __init__(self, app, allowlisted_origins: list[str]):
        self.app = app
        self.allowlisted = set(allowlisted_origins)
        self.cors = CORSMiddleware(
            app,
            allow_origins=["*"],
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "mcp-protocol-version",
                "mcp-session-id",
                # The 2026-07-28 wire routes on headers instead of a session:
                # `Mcp-Method` must equal the body's method and `Mcp-Name` names
                # the tool, so a browser client cannot pass preflight without them.
                "mcp-method",
                "mcp-name",
                # `Mcp-Param-<argument>` is NOT listed: the SDK mints one header
                # per tool argument (`MCP_PARAM_HEADER_PREFIX`), so the set is
                # dynamic and CORS takes no prefix wildcard. A browser client that
                # sends them loses only the SDK's header/body cross-check, never
                # the call — and `*` here would widen every MCP request instead.
            ],
            max_age=3600,
        )

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope.get("type") == "http" and (path == _MCP_EXACT or path.startswith(_MCP_PREFIXES)):
            headers = scope.get("headers", [])
            origin = next(
                (v.decode("latin-1") for k, v in headers if k == b"origin"),
                None,
            )
            acrm = any(k == b"access-control-request-method" for k, _ in headers)
            # A *browser* preflight always carries both Origin and
            # Access-Control-Request-Method, and one of the two CORSMiddlewares
            # below short-circuits it. Anything else sending OPTIONS — a scanner,
            # a curl, an HTTP client probing the endpoint — reaches the MCP SDK's
            # DCR handlers instead, which are mounted for ["POST", "OPTIONS"] but
            # unconditionally `await request.json()` and so 500 on the empty body.
            # Answer those here.
            if scope.get("method") == "OPTIONS" and (origin is None or not acrm):
                await Response(
                    status_code=204, headers={"Allow": _MCP_ALLOW}
                )(scope, receive, send)
                return
            if origin is not None and origin not in self.allowlisted:
                await self.cors(scope, receive, send)
                return
        await self.app(scope, receive, send)
