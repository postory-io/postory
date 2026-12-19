"""The ``/api/v1`` public routers' credential: a ``pst_`` API key, nothing else.

``require_api_key`` reads ``Authorization: Bearer pst_…`` only — never a cookie,
never a login JWT, never an MCP JWT (those stay bound to ``/mcp``) — verifies it
(``mcp/api_key_auth.caller_for_key``: scope, pause and revoke honoured exactly
as for an OAuth grant) and puts the principal in ``auth.acting_as_caller`` for
the rest of the request, so an operation body's own ``resolve_caller()`` finds
it. Any refusal is one 401 with ``WWW-Authenticate: Bearer realm="postory-api"``.

Use it per router (``dependencies=`` or a parameter), never on the ``/api/v1``
prefix: ``/api/v1/calendar``, ``/api/v1/planner`` and ``/api/v1/scheduled-posts``
are app routes on the user session.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Annotated, AsyncIterator, Optional

import anyio.to_thread
from fastapi import Depends, HTTPException, Request, status

from app.api import integration_client
from app.mcp.api_key_auth import caller_for_key
from app.mcp.auth import McpCaller, acting_as_caller

_CHALLENGE = {"WWW-Authenticate": 'Bearer realm="postory-api"'}


def _bearer_key(request: Request) -> Optional[str]:
    scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and token.startswith("pst_") else None


async def caller_if_valid(request: Request) -> Optional[McpCaller]:
    """The key's caller, or ``None`` (no key, or an invalid one) — for a
    refusal raised before the dependency ran (a body that is not JSON is
    refused while the request is read), so it can still carry ``acting_as``."""
    token = _bearer_key(request)
    if token is None:
        return None
    return await anyio.to_thread.run_sync(caller_for_key, token)


async def require_api_key(request: Request) -> AsyncIterator[McpCaller]:
    async with _require(request, None) as caller:
        yield caller


async def require_copy_key(request: Request) -> AsyncIterator[McpCaller]:
    """``/api/copy``'s: a key made for one's own copy of Postory, which opens nothing else."""
    from app.services.api_keys import COPY_KIND

    async with _require(request, COPY_KIND) as caller:
        yield caller


@asynccontextmanager
async def _require(request: Request, kind: Optional[str]) -> AsyncIterator[McpCaller]:
    token = _bearer_key(request)
    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="An API key is required: send Authorization: Bearer pst_…",
            headers=_CHALLENGE,
        )
    caller = await anyio.to_thread.run_sync(caller_for_key, token, kind)
    if caller is None and kind is not None and await anyio.to_thread.run_sync(caller_for_key, token) is not None:
        from app.services.coded_http_error import CodedHTTPException

        raise CodedHTTPException(
            403, "This key is not for a copy of Postory: make one for your own copy in Settings → API keys.",
            code="copy_key_required")
    if caller is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked API key",
            headers=_CHALLENGE,
        )
    # For a refusal raised before the handler runs (a body or query that does
    # not validate): ``v1_invoke.ProblemRoute`` reads it for ``acting_as``.
    request.state.api_caller = caller
    # Our own integrations name themselves (``integration_client``): counted apart, never trusted.
    token_ = integration_client.current.set(integration_client.integration_of(request.headers.get("user-agent")))
    try:
        with acting_as_caller(caller):
            yield caller
    finally:
        integration_client.current.reset(token_)


ApiCaller = Annotated[McpCaller, Depends(require_api_key)]
