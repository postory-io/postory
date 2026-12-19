"""Observers on the two surfaces our own code does not see end to end.

1. ``McpTelemetryMiddleware`` — a fastmcp middleware on the server. It emits the
   connect (``$mcp_initialize``, once a day per connection and client), and
   prompt renders (``$mcp_prompt_get``, name only), in-chat card fetches
   (``$mcp_widget_read``, our own card URIs only), and
   catches the tool-call failures that never reach ``@mcp_tool``: fastmcp
   validates arguments BEFORE it calls the wrapper (verified against fastmcp
   3.4.7 — a wrong type, a missing or an unexpected argument raises
   ``fastmcp.exceptions.ValidationError`` with the wrapper never entered), and an
   unknown tool raises ``NotFoundError``. The wrapper marks a call it recorded
   (``telemetry.mark_tool_call``), so each call is counted exactly once.

   Protocol 2026-07-28 (fastmcp 4 / mcp 2) has no ``initialize`` and no session,
   so ``on_initialize`` never fires: ``_note_modern_client`` below takes the same
   facts from its requests. A ``tools/list`` is not counted at all: clients poll
   it (31,000 events a month from 39 people, 2026-12), and no one read it.
2. ``OAuthEndpointObserver`` — an ASGI wrapper on the SDK's ``/register``,
   ``/authorize``, ``/token`` and ``/revoke`` routes. The SDK answers most OAuth
   errors itself (invalid_client, PKCE and redirect_uri mismatches, unsupported
   grant types, malformed registrations), before any provider hook runs, so the
   response is the only place they are visible. It reads the status and the
   OAuth ``error`` CODE only — never a description, never a URL.

Never a value in telemetry or logs: schema validation exposes only declared
field paths and error codes. MCP call prevalidation deliberately refuses
malformed inputs before the SDK can log them; the telemetry and OAuth
observations remain best effort. (A refused call's arguments and answer go to
the 30-day content log, ``mcp/call_log.py``, never to Analytics.)
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from json import JSONDecodeError
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

import anyio.to_thread
from fastmcp.exceptions import NotFoundError, ValidationError
from fastmcp.server.middleware import Middleware

from app.mcp import call_log, form_args, telemetry
from app.mcp.input_validation import validate_tool_arguments
from app.mcp.moved_tools import ERROR_TYPE as MOVED_ERROR_TYPE
from app.mcp.moved_tools import moved_tool_error
from app.mcp.telemetry import safe_code, safe_id

logger = logging.getLogger(__name__)

OBSERVED_OAUTH_PATHS = frozenset({"/register", "/authorize", "/token", "/revoke"})
#: One log line per (tool, failure) per process in this window — the event and
#: the call log record every refused call.
REJECTED_CALL_LOG_INTERVAL_S = 300.0
#: ``$mcp_initialize`` is one event per (UTC day, connection, declared client name):
#: clients repeat the handshake on every reconnect, some hundreds of times a day. A
#: day, not once for ever: the usage audit reads the clients and people of a day.
#: Redis holds the day (a uvicorn worker is recycled every 500 requests); the
#: in-process window only saves asking it on every modern request.
CONNECTION_SEEN_TTL_S = 25 * 3600
CONNECTION_LOCAL_WINDOW_S = 3600.0
_CONNECTION_KEY = "mcp:initialize:{}:{}:{}"
_MAX_FIELDS = 20
_MAX_ERROR_BODY = 8192
_GRANT_TYPES = frozenset({"authorization_code", "refresh_token"})

_rejected_logs = telemetry.Throttle(max_entries=1024)
_connections = telemetry.Throttle(max_entries=1024)


def _caller_ids() -> tuple[Optional[str], Optional[str], Optional[str]]:
    """(user_id, client_id, grant_id) of the verified bearer token, if any."""
    try:
        from fastmcp.server.dependencies import get_access_token

        access = get_access_token()
    except Exception:  # noqa: BLE001 — no request context is not an error here
        access = None
    if access is None:
        return None, None, None
    claims = access.claims or {}
    return claims.get("user_id"), claims.get("client_id") or access.client_id, claims.get("grant_id")


def _first_today(day: str, connection: str, name: str) -> bool:
    """Whether no worker has told this connection's ``day`` yet. Worker thread. Redis
    unreachable: the event is sent, a repeat costs less than a gap."""
    from app.services.task_redis import get_redis

    try:
        return bool(get_redis().set(
            _CONNECTION_KEY.format(day, connection, name), "1", nx=True, ex=CONNECTION_SEEN_TTL_S,
        ))
    except Exception:  # noqa: BLE001 — observability must never break a call
        logger.debug("MCP connection window unread", exc_info=True)
        return True


async def _note_connection(*, name: Any, version: Any, protocol_version: Any) -> None:
    """``$mcp_initialize``, once a day per connection and client. Never raises."""
    if not telemetry.enabled():
        return
    try:
        user_id, client_id, grant_id = _caller_ids()
        key = (
            datetime.now(timezone.utc).date().isoformat(),
            str(grant_id or client_id or user_id or telemetry.ANONYMOUS_ID),
            telemetry.clean_client_name(name) or "?",
        )
        if _connections.admit(key, CONNECTION_LOCAL_WINDOW_S) is None:
            return
        if await anyio.to_thread.run_sync(_first_today, *key):
            telemetry.initialize(
                user_id=user_id, client_id=client_id, grant_id=grant_id,
                client_name_declared=name, client_version=version,
                protocol_version=protocol_version,
            )
    except Exception:  # noqa: BLE001 — observability must never break a call
        logger.debug("MCP connection telemetry failed", exc_info=True)


def _should_log(tool: str, kind: str) -> bool:
    # An unknown tool's name is whatever the client sent, so it never keys the
    # window: one line for all of them. invalid_arguments only happens for a
    # registered tool, so that key space is bounded by the manifest.
    key = ("*", kind) if kind == "unknown_tool" else (tool, kind)
    return _rejected_logs.admit(key, REJECTED_CALL_LOG_INTERVAL_S) is not None


def _names(values) -> list[str]:
    out = sorted({name for name in (safe_id(v) for v in values) if name})
    return out[:_MAX_FIELDS]


def rejected_call_facts(exc: BaseException, arguments: Any) -> dict:
    """Content-free facts about a call fastmcp refused: which argument names were
    sent, which ones failed, and pydantic's error KINDS. Never an input value."""
    facts: dict[str, Any] = {
        "argument_names": _names(arguments.keys()) if isinstance(arguments, dict) else [],
    }
    if hasattr(exc, "safe_issues"):
        facts["argument_names"] = exc.safe_argument_names
        facts["invalid_fields"] = _names(issue["field"].split(".")[0] for issue in exc.safe_issues)
        facts["validation_kinds"] = _names(issue["code"] for issue in exc.safe_issues)
        return facts
    cause = exc.__cause__
    errors = getattr(cause, "errors", None)
    if callable(errors):
        try:
            items = errors(include_url=False)
        except Exception:  # noqa: BLE001
            items = []
        facts["invalid_fields"] = _names(
            item["loc"][0] for item in items if item.get("loc") and isinstance(item["loc"][0], str)
        )
        facts["validation_kinds"] = _names(item.get("type") for item in items)
    return facts


class McpTelemetryMiddleware(Middleware):
    async def on_initialize(self, context, call_next):
        result = await call_next(context)
        params = getattr(context.message, "params", None)
        # MCP SDK v2 (mcp 2.x, via fastmcp 4) renamed the wire fields to
        # snake_case and does NOT bridge InitializeRequestParams, so a
        # camelCase-only read silently yields None and the event loses the
        # client name/version it exists for. Snake first, camel as the fallback
        # for mcp 1.x — correct under both SDKs.
        info = getattr(params, "client_info", None) or getattr(params, "clientInfo", None)
        await _note_connection(
            name=getattr(info, "name", None), version=getattr(info, "version", None),
            protocol_version=(
                getattr(params, "protocol_version", None)
                or getattr(params, "protocolVersion", None)
            ),
        )
        return result

    @staticmethod
    async def _note_modern_client(context) -> None:
        """``$mcp_initialize`` for a client that never sends ``initialize``.

        2026-07-28 replaced the handshake with a self-contained POST: the facts
        ``on_initialize`` exists to record travel in ``params._meta`` on EVERY
        request instead (``io.modelcontextprotocol/protocolVersion`` and the
        SHOULD-send ``.../clientInfo``), and the SDK synthesizes them into the
        same ``InitializeRequestParams`` the handshake produced
        (``mcp/server/connection.py``: ``Connection.from_envelope``). Reading
        them there rather than from the raw ``_meta`` keeps this at one source
        for both wires and one shape for the event.

        Our server is stateless, so nothing is ever synthesized on the handshake
        wire — ``client_params`` is None for every legacy request, including the
        ones after ``initialize``. That is what makes this safe to call from the
        per-request hooks: a legacy client is counted by ``on_initialize`` and
        only there. One event a day, not one per request: ``_note_connection``.
        """
        try:
            session = getattr(getattr(context, "fastmcp_context", None), "session", None)
            params = getattr(session, "client_params", None)
            if params is None:
                return
            info = getattr(params, "client_info", None)
        except Exception:  # noqa: BLE001 — observability must never break a call
            logger.debug("MCP modern-client telemetry failed", exc_info=True)
            return
        await _note_connection(
            name=getattr(info, "name", None), version=getattr(info, "version", None),
            protocol_version=getattr(params, "protocol_version", None),
        )

    async def on_discover(self, context, call_next):
        """``server/discover`` — a modern client's first call, where one exists."""
        result = await call_next(context)
        await self._note_modern_client(context)
        return result

    async def on_list_tools(self, context, call_next):
        """Not counted itself; a modern client may list before anything else."""
        tools = await call_next(context)
        await self._note_modern_client(context)
        return tools

    async def on_get_prompt(self, context, call_next):
        """``$mcp_prompt_get`` — adoption of the server prompts (``mcp/prompts.py``).

        The name only; ``context.message.arguments`` is never read here.
        """
        await self._note_modern_client(context)
        failed = True
        try:
            result = await call_next(context)
            failed = False
            return result
        finally:
            try:
                user_id, client_id, _ = _caller_ids()
                telemetry.prompt_get(
                    user_id=user_id, client_id=client_id,
                    prompt=getattr(context.message, "name", None), is_error=failed,
                )
            except Exception:  # noqa: BLE001 — observability must never break a call
                logger.debug("MCP prompt telemetry failed", exc_info=True)

    async def on_read_resource(self, context, call_next):
        """``$mcp_widget_read`` — a host fetched an in-chat card (``mcp/widgets``).

        Mirrors ``on_get_prompt``: the URI only, checked against our own card
        URIs by the emitter.
        """
        await self._note_modern_client(context)
        failed = True
        try:
            result = await call_next(context)
            failed = False
            return result
        finally:
            try:
                user_id, client_id, _ = _caller_ids()
                telemetry.widget_read(
                    user_id=user_id, client_id=client_id,
                    uri=getattr(context.message, "uri", None), is_error=failed,
                )
            except Exception:  # noqa: BLE001 — observability must never break a call
                logger.debug("MCP widget telemetry failed", exc_info=True)

    async def on_call_tool(self, context, call_next):
        # A modern client can reach a given worker with a tool call and nothing
        # else (no handshake, no session, 4 workers behind the load balancer),
        # so the note is taken here too. It is one dict lookup when the window
        # is open.
        await self._note_modern_client(context)
        holder, token = telemetry.begin_tool_call()
        ignored_token = None
        started = time.perf_counter()
        try:
            # What a form client (Make, Zapier) sends, made into what the tool
            # takes — before both validators: ours, and fastmcp's on the copy.
            arguments, ignored = form_args.normalize(context.message.name, context.message.arguments)
            validate_tool_arguments(context.message.name, arguments)
            ignored_token = form_args.begin(ignored)
            message = context.message.model_copy(update={"arguments": arguments})
            return await call_next(context.copy(message=message))
        except Exception as exc:
            # A tool that moved away answers where it went (``moved_tools``).
            moved = moved_tool_error(context.message.name) if isinstance(exc, NotFoundError) else None
            if not holder["tracked"]:
                await self._untracked_failure(context, exc, started, logged=holder["logged"],
                                              moved=moved is not None)
            if moved is not None:
                raise moved from exc
            raise
        finally:
            if ignored_token is not None:
                form_args.end(ignored_token)
            telemetry.end_tool_call(token)

    @staticmethod
    async def _untracked_failure(context, exc: BaseException, started: float, *, logged: bool,
                                 moved: bool = False) -> None:
        try:
            message = context.message
            tool = safe_id(getattr(message, "name", None)) or "invalid_tool_name"
            arguments = getattr(message, "arguments", None)
            if moved:
                error_type = MOVED_ERROR_TYPE
            elif isinstance(exc, NotFoundError):
                error_type = "unknown_tool"
            elif isinstance(exc, ValidationError):
                error_type = "invalid_arguments"
            else:
                error_type = "internal_error"
            facts = rejected_call_facts(exc, arguments)
            user_id, client_id, grant_id = _caller_ids()
            if error_type != "internal_error":
                # The caller's mistake, answered as such: never Error Tracking.
                if _should_log(tool, error_type):
                    logger.info(
                        "MCP tool call refused before the tool ran (%s, %s)", tool, error_type,
                        extra={"failure_kind": f"mcp_tool_{error_type}", "mcp_tool": tool,
                               "mcp_client_id": client_id, "user_id": user_id, "grant_id": grant_id},
                    )
            elif not logged:
                logger.error(
                    "MCP tool call failed outside the tool wrapper (%s)", tool,
                    exc_info=exc,
                    extra={"failure_kind": "mcp_tool_unwrapped_error", "mcp_tool": tool,
                           "mcp_client_id": client_id, "user_id": user_id, "grant_id": grant_id},
                )
            duration_ms = int((time.perf_counter() - started) * 1000)

            # Our failure is `error`; a call FastMCP refused before the tool
            # ran (unknown tool, invalid arguments, a tool that moved) is the
            # caller's: `refused` in the event, `rejected` in the call log —
            # that row's own word for "never reached the tool" (`McpCallLog`).
            ours = error_type == "internal_error"

            def _write() -> None:
                telemetry.tool_call(
                    user_id=user_id, tool=tool, status="error" if ours else "refused", error_code=error_type,
                    duration_ms=duration_ms,
                    args_summary=facts, client_id=client_id, grant_id=grant_id,
                )
                # The call log stores the content the event above never does
                # (`mcp/call_log.py`) — only for a resolved caller.
                if user_id:
                    raw_name = getattr(message, "name", None)
                    call_log.record(
                        user_id=user_id, grant_id=grant_id, client_id=client_id,
                        tool=raw_name if isinstance(raw_name, str) and raw_name else tool,
                        status="error" if ours else "rejected",
                        error_code=error_type, args=arguments, response=exc,
                        latency_ms=duration_ms,
                    )

            await anyio.to_thread.run_sync(_write)
        except Exception:  # noqa: BLE001 — observability must never break the call
            logger.debug("MCP untracked-failure telemetry failed", exc_info=True)


# --------------------------------------------------------------------------- #
# OAuth routes
# --------------------------------------------------------------------------- #
def _form(scope, body: bytes) -> dict[str, list[str]]:
    """Query string plus a form body — only to read ``grant_type`` and
    ``client_id``. JSON bodies (``/register``) are never parsed."""
    fields = parse_qs(scope.get("query_string", b"").decode("latin-1"))
    headers = dict(scope.get("headers") or [])
    if b"application/x-www-form-urlencoded" in headers.get(b"content-type", b""):
        for key, values in parse_qs(body.decode("latin-1")).items():
            fields.setdefault(key, []).extend(values)
    return fields


def oauth_error_code(status: Optional[int], location: Optional[str], body: bytes) -> Optional[str]:
    """The OAuth ``error`` code of a response, or None for a success. A redirect
    carries it in its query (RFC 6749 §4.1.2.1); an error response in its JSON."""
    if status is None:
        return None
    if status in (301, 302, 303, 307, 308):
        if not location:
            return None
        try:
            values = parse_qs(urlsplit(location).query).get("error") or []
        except ValueError:
            return "unparseable_redirect"
        return (safe_code(values[0]) or "unrecognized_error") if values else None
    if status < 400:
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
        code = payload.get("error") if isinstance(payload, dict) else None
    except (ValueError, UnicodeDecodeError):
        code = None
    return safe_code(code) or f"http_{status}"


class OAuthEndpointObserver:
    """Reports every failed response of one SDK OAuth endpoint."""

    def __init__(self, app, endpoint: str):
        self.app = app
        self.endpoint = endpoint

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") in ("OPTIONS", "HEAD"):
            return await self.app(scope, receive, send)

        body = b""
        inner_receive = receive
        if scope.get("method") == "POST" and self.endpoint != "register":
            chunks = []
            while True:
                message = await receive()
                chunks.append(message.get("body", b""))
                if message["type"] != "http.request" or not message.get("more_body"):
                    break
            body = b"".join(chunks)
            delivered = False

            async def inner_receive():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

        state: dict[str, Any] = {"status": None, "location": None, "error_body": bytearray()}

        async def watching_send(message):
            if message["type"] == "http.response.start":
                state["status"] = int(message["status"])
                for key, value in message.get("headers") or []:
                    if key.lower() == b"location":
                        state["location"] = value.decode("latin-1")
            elif message["type"] == "http.response.body" and (state["status"] or 0) >= 400:
                room = _MAX_ERROR_BODY - len(state["error_body"])
                if room > 0:
                    state["error_body"].extend(message.get("body", b"")[:room])
            await send(message)

        try:
            await self.app(scope, inner_receive, watching_send)
        except JSONDecodeError:
            # Answered 400 by server.py's `_malformed_body` handler, outside this route.
            self._report(scope, body, 400, "invalid_request", raised=True)
            raise
        except Exception:
            # The host's global handler logs the exception to product analytics; this only
            # records that the endpoint failed, so no second error report.
            self._report(scope, body, state["status"] or 500, "unhandled_exception", raised=True)
            raise
        code = oauth_error_code(state["status"], state["location"], bytes(state["error_body"]))
        if code is not None:
            self._report(scope, body, state["status"], code, raised=False)

    def _report(self, scope, body: bytes, status: Optional[int], code: str, *, raised: bool) -> None:
        try:
            fields = _form(scope, body)
            grant_type = (fields.get("grant_type") or [None])[0]
            client_id = safe_id((fields.get("client_id") or [None])[0])
            # No parameter and no body: a crawler walking the URL, not a client connecting
            # (10-08..10-10: three bare GET /mcp/authorize from one scraper read as lost connects).
            probe = {"probe": True} if not fields and not body else {}
            telemetry.oauth_error(
                endpoint=self.endpoint, http_status=status, oauth_error_code=code,
                grant_type=(grant_type if grant_type in _GRANT_TYPES else ("other" if grant_type else None)),
                client_id=client_id, **probe,
            )
            if not raised and status is not None and status >= 500:
                logger.error(
                    "MCP OAuth endpoint /%s answered HTTP %s (%s)", self.endpoint, status, code,
                    extra={"failure_kind": "mcp_oauth_5xx", "endpoint": f"/mcp/{self.endpoint}",
                           "mcp_client_id": client_id},
                )
        except Exception:  # noqa: BLE001
            logger.debug("MCP OAuth observer failed", exc_info=True)
