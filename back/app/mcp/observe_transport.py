"""Content-free diagnostics for MCP HTTP rejections before FastMCP hooks run.

The SDK may reject a POST before it dispatches a JSON-RPC method. This ASGI
wrapper observes the wire without pre-reading or replaying either stream.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app.mcp.registry import TOOL_MANIFEST

logger = logging.getLogger(__name__)

_MAX_CAPTURE = 16_384
_METHODS = frozenset({
    "initialize", "ping", "server/discover", "tools/list", "tools/call",
    "resources/list", "resources/read", "resources/templates/list",
    "prompts/list", "prompts/get", "completion/complete",
    "logging/setLevel", "subscriptions/listen",
    "notifications/initialized", "notifications/cancelled",
})
_ERROR_CLASSES = {
    -32700: "parse_error",
    -32600: "invalid_request",
    -32601: "method_not_found",
    -32602: "invalid_params",
    -32603: "internal_error",
}
# Only literal SDK messages may be logged. A provider's or user's text never is.
_FIXED_MESSAGES = frozenset({
    "Parse error",
    "Invalid request",
    "Invalid params",
    "Body must be a single JSON-RPC request or notification object",
})
_FIXED_HTTP_BODIES = {
    b"Invalid Content-Type header": "invalid_content_type",
}


def _json_object(body: bytes, *, complete: bool) -> dict[str, Any]:
    if not complete:
        return {}
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _known_method(value: Any) -> str | None:
    return value if isinstance(value, str) and value in _METHODS else None


def _facts(scope: dict, request: bytes, request_complete: bool,
           response: bytes, response_complete: bool) -> dict[str, Any]:
    req = _json_object(request, complete=request_complete)
    headers = dict(scope.get("headers") or [])
    raw_header = headers.get(b"mcp-method", b"")
    try:
        header_method = _known_method(raw_header.decode("ascii"))
    except UnicodeError:
        header_method = None
    body_method = _known_method(req.get("method"))
    method = body_method or header_method
    params = req.get("params") if isinstance(req.get("params"), dict) else {}
    raw_tool = params.get("name") if method == "tools/call" else None
    tool = raw_tool if isinstance(raw_tool, str) and raw_tool in TOOL_MANIFEST else None

    reply = _json_object(response, complete=response_complete)
    error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
    raw_code = error.get("code")
    code = raw_code if type(raw_code) is int and -100_000 <= raw_code <= 100_000 else None
    raw_message = error.get("message")
    message = raw_message if isinstance(raw_message, str) and raw_message in _FIXED_MESSAGES else None
    http_body_class = _FIXED_HTTP_BODIES.get(response) if response_complete else None
    return {
        "failure_kind": "mcp_transport_400",
        "http_status": 400,
        "jsonrpc_method": method or "unparsed_or_unknown",
        "mcp_header_method": header_method or "unparsed_or_unknown",
        "mcp_method_mismatch": bool(body_method and header_method and body_method != header_method),
        "mcp_tool": tool or ("unknown_or_unparsed" if method == "tools/call" else None),
        "jsonrpc_error_code": code,
        "error_class": _ERROR_CLASSES.get(code, "other_jsonrpc_error" if code is not None else
                                          (http_body_class or "http_400")),
        "error_message": message or ("Invalid Content-Type header" if http_body_class else None),
    }


class MCPTransport400Observer:
    """Observe only HTTP 400 on the protected MCP root endpoint."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request = bytearray()
        response = bytearray()
        request_complete = False
        response_complete = False
        request_truncated = False
        response_truncated = False
        status: int | None = None

        async def watching_receive():
            nonlocal request_complete, request_truncated
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                room = _MAX_CAPTURE - len(request)
                if room > 0:
                    request.extend(chunk[:room])
                request_truncated |= len(chunk) > room
                request_complete = not message.get("more_body") and not request_truncated
            return message

        async def watching_send(message):
            nonlocal status, response_complete, response_truncated
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body" and status == 400:
                chunk = message.get("body", b"")
                room = _MAX_CAPTURE - len(response)
                if room > 0:
                    response.extend(chunk[:room])
                response_truncated |= len(chunk) > room
                response_complete = not message.get("more_body") and not response_truncated
            await send(message)

        try:
            await self.app(scope, watching_receive, watching_send)
        finally:
            if status == 400:
                try:
                    facts = _facts(scope, bytes(request), request_complete,
                                   bytes(response), response_complete)
                    logger.warning("MCP transport answered HTTP 400: %s",
                                   json.dumps(facts, sort_keys=True, separators=(",", ":")), extra=facts)
                except Exception:  # noqa: BLE001 — observability cannot break a call
                    logger.debug("MCP transport observer failed", exc_info=True)
