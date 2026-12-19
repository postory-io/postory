"""A public API request refused before any operation ran is still a call.

``mcp/guard.py`` records every operation. A request that never reaches one — a
body or query that does not validate, a path or method that does not exist, an
``Idempotency-Key`` conflict — would leave no trace but an access-log line, and
that is where a script gets stuck or looks for something Postory lacks. For a
request carrying a live ``pst_`` key whose answer is 4xx/5xx and that no
operation recorded, this writes the same two rows the guard writes: the audit row
and the 30-day content log (``mcp/call_log.py``). The tool is the route's
operation, or ``unknown_route``.

Pure ASGI: it reads neither stream ahead, only copies what passes.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional
from urllib.parse import parse_qs

import anyio.to_thread

from app.api import integration_client
from app.mcp import audit, call_log, telemetry

logger = logging.getLogger(__name__)

UNKNOWN_ROUTE = "unknown_route"
_MAX_BYTES = call_log.MAX_TEXT_CHARS


def _header(scope, name: bytes) -> str:
    return next((v.decode("latin-1") for k, v in scope.get("headers") or [] if k == name), "")


def _api_key(scope) -> Optional[str]:
    if scope.get("type") != "http" or not scope.get("path", "").startswith("/api/"):
        return None
    scheme, _, token = _header(scope, b"authorization").partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and token.startswith("pst_") else None


def _parsed(body: bytes) -> Any:
    if not body:
        return None
    try:
        return json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        return body.decode("utf-8", "replace")


def _status_word(status: int) -> str:
    """The audit ``status`` of an HTTP refusal (``mcp/errors.audit_status``'s rule)."""
    if status >= 500:
        return "error"
    return {401: "denied", 403: "denied", 429: "rate_limited"}.get(status, "refused")


def _record(token: str, scope: dict, status: int, sent: bytes, answer: bytes, latency_ms: int) -> None:
    from app.api.v1_invoke import operation_spec
    from app.mcp.api_key_auth import caller_for_key
    from app.mcp.registry import ToolClass

    caller = caller_for_key(token)
    if caller is None:  # a dead key: no account to file it under (Product analytics has `mcp_auth_rejected`)
        return
    operation = (getattr(scope.get("route"), "openapi_extra", None) or {}).get("x-postory-operation")
    try:
        tool_class = operation_spec(operation).tool_class if operation else ToolClass.READ
    except LookupError:
        tool_class = ToolClass.READ
    tool = operation or UNKNOWN_ROUTE
    parsed = _parsed(answer)
    code = parsed.get("code") if isinstance(parsed, dict) else None
    code = str(code or f"http_{status}")
    outcome = _status_word(status)
    integration = integration_client.integration_of(_header(scope, b"user-agent"))
    summary = audit.summarize(http_status=status, integration=integration)
    ids = {"user_id": caller.user_id, "grant_id": caller.grant_id, "client_id": caller.client_id}
    audit.record(
        **ids, tool=tool, tool_class=tool_class.value, transport="rest", status=outcome, error_code=code,
        args_summary=summary, latency_ms=latency_ms,
    )
    query = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(scope.get("query_string", b"").decode("latin-1")).items()}
    call_log.record(
        **ids, tool=tool, status="error" if outcome == "error" else "rejected", error_code=code,
        args={"method": scope.get("method"), "path": scope.get("path"), "query": query or None, "body": _parsed(sent)},
        response=parsed, latency_ms=latency_ms,
    )
    telemetry.tool_call(
        **ids, tool=tool, status=outcome, error_code=code, duration_ms=latency_ms, args_summary=summary,
        extra={"transport": "rest", "credential": caller.credential},
    )


class ApiRefusalLogMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        token = _api_key(scope)
        if token is None:
            return await self.app(scope, receive, send)
        sent, answer = bytearray(), bytearray()
        status: Optional[int] = None

        async def copying_receive():
            message = await receive()
            if message["type"] == "http.request":
                sent.extend(message.get("body", b"")[: _MAX_BYTES - len(sent)])
            return message

        async def copying_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            elif message["type"] == "http.response.body" and (status or 0) >= 400:
                answer.extend(message.get("body", b"")[: _MAX_BYTES - len(answer)])
            await send(message)

        started = time.perf_counter()
        # The guard marks the holder once it records the call (`telemetry.mark_tool_call`).
        holder, marker = telemetry.begin_tool_call()
        try:
            await self.app(scope, copying_receive, copying_send)
        except Exception:
            status = status or 500
            raise
        finally:
            telemetry.end_tool_call(marker)
            if status is not None and status >= 400 and not holder["tracked"]:
                try:
                    await anyio.to_thread.run_sync(
                        _record, token, scope, status, bytes(sent), bytes(answer),
                        int((time.perf_counter() - started) * 1000),
                    )
                except Exception:  # noqa: BLE001 — a log may never fail a request
                    logger.warning("public API refusal log failed", exc_info=True)
