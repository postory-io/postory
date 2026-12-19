"""A client that hangs up before its request body arrived is no server error.

Starlette raises ``ClientDisconnect`` from ``Request.body()`` / ``stream()`` when
the server's ``receive`` yields ``http.disconnect`` mid-body. Nobody is left to
answer, yet the exception climbed to the global handler: an ``Unhandled
exception`` ERROR, a product analytics ``$exception`` and uvicorn's ``Exception in ASGI
application`` — three alarms for one caller that went away (a client that
closed its connection mid-request, which a proxy logs as 499).

Pure ASGI and added last, so it sits outside every app middleware (and outside
the mounted MCP app, whose own error layer re-raises it): the hang-up is logged
at INFO and the call returns. Uvicorn sends nothing to a disconnected client and
logs nothing for an app that returned without a response after the disconnect.
"""

from __future__ import annotations

import logging

from starlette.requests import ClientDisconnect

from app.services.log_sanitizer import redact_capability_paths

logger = logging.getLogger(__name__)


class _HangUpIsInfo(logging.Filter):
    """The MCP SDK's 2025 (handshake) transport catches the same hang-up itself
    and logs "Error handling POST request" at ERROR with it as ``exc_info``; the
    exception's type, not the text, makes that record one INFO line with no
    traceback (prod-watch reads ``Traceback`` as an error; seen on)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR and record.exc_info and isinstance(record.exc_info[1], ClientDisconnect):
            record.levelno, record.levelname = logging.INFO, "INFO"
            record.msg, record.args = "Client hung up mid-request (MCP transport)", None
            record.exc_info, record.exc_text = None, None
        return True


_MCP_TRANSPORT_LOGGER = "mcp.server.streamable_http"
if not any(isinstance(f, _HangUpIsInfo) for f in logging.getLogger(_MCP_TRANSPORT_LOGGER).filters):
    logging.getLogger(_MCP_TRANSPORT_LOGGER).addFilter(_HangUpIsInfo())


class ClientDisconnectMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        except ClientDisconnect:
            logger.info(
                "Client hung up mid-request: %s %s",
                scope.get("method"),
                redact_capability_paths(scope.get("path") or ""),
            )
