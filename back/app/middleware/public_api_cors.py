"""The app's CORS layer: credentialed for the web app, credential-less for the public API.

The web app's routes answer only its own origins, with credentials: that is the
app-wide policy and it stays exactly as it was. The public ``/api/v1`` routes
authenticate with a ``pst_`` API key sent as a bearer
token, never a cookie, so a browser tool on any origin may call them:
``Access-Control-Allow-Origin: *`` and never ``Access-Control-Allow-Credentials``
— from an app origin too (plan: "/api/v1 must not accept cookies and must send
no CORS headers for credentials").

Starlette's CORSMiddleware cannot be path-scoped, and running two of them on one
request would emit two ``Access-Control-Allow-Origin`` headers (browsers reject
that) and the credentialed one adds ``Access-Control-Allow-Credentials`` to every
response that carries an ``Origin``. So this one layer picks one of two
CORSMiddlewares per request.

A public route is one marked ``x-postory-operation`` (the marker
``public_openapi`` collects), plus ``/api/v1/openapi.json`` — never the
``/api/v1`` prefix: ``/api/v1/calendar``, ``/planner``, ``/scheduled-posts`` and
``/notifications`` are the web app's session routes under the same prefix. The
marked routes' path patterns are read from the app on its first request, so a
new public route needs no list here.

The MCP surface keeps its own layer outside this one (``mcp_cors.py``).
"""

from __future__ import annotations

import re
from typing import Any

from starlette.middleware.cors import CORSMiddleware

PUBLIC_PREFIX = "/api/v1/"
OPENAPI_PATH = "/api/v1/openapi.json"

PUBLIC_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
PUBLIC_HEADERS = ["Authorization", "Content-Type", "Idempotency-Key"]
# Headers the docs tell a client to read; a browser script cannot read one unless
# exposed: Retry-After (429), Idempotent-Replayed (an Idempotency-Key replay),
# Allow (405).
PUBLIC_EXPOSE = ["Retry-After", "Idempotent-Replayed", "Allow"]


class AppCORSMiddleware:
    def __init__(self, app, **credentialed: Any):
        self.app = app
        self.credentialed = CORSMiddleware(app, **credentialed)
        self.public = CORSMiddleware(
            app,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=PUBLIC_METHODS,
            allow_headers=PUBLIC_HEADERS,
            expose_headers=PUBLIC_EXPOSE,
            max_age=3600,
        )
        self._public_paths: list[re.Pattern[str]] | None = None

    def _is_public(self, scope) -> bool:
        path = scope.get("path", "")
        if not path.startswith(PUBLIC_PREFIX):
            return False
        if path == OPENAPI_PATH:
            return True
        if self._public_paths is None:
            app = scope.get("app")
            if app is None:
                return False
            from app.api.routes.v1 import public_routes

            self._public_paths = [r.path_regex for r in public_routes(app)]
        return any(p.match(path) for p in self._public_paths)

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and self._is_public(scope):
            await self.public(scope, receive, send)
            return
        await self.credentialed(scope, receive, send)
