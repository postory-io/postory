"""A small MCP streamable-HTTP client over :mod:`outbound` (the pinned layer).

Only what the agent needs from a user's server: ``initialize`` (+ the
``notifications/initialized`` notice), ``tools/list`` (paged) and ``tools/call``,
each answer read as JSON or as an SSE stream, under ONE deadline and a byte cap
for the whole exchange. Why not the ``mcp`` SDK's client: ``outbound``'s
docstring. Prompts, resources, sampling and server-sent requests are not spoken
(tools only, plan: Excluded).

The two entry points A2's broker builds on:

* :func:`list_tools` ``(server_url, auth)`` → the server's tool list;
* :func:`call_tool` ``(server_url, auth, name, args)`` → the ``tools/call`` result;
* :func:`call_checked` — the broker's: ``tools/list``, a check of that list, then
  ``tools/call``, in one session under one deadline (the list it checks is the
  one the server answered right before the call). A failure after ``tools/call``
  was sent that does not prove the server did nothing (a dropped connection, a
  5xx, an unreadable or oversized answer, the deadline) is :class:`McpCallUnknown`.

A connector we serve ourselves (``bridges``: MiniMax) is answered in process by
:class:`_BridgeSession` behind the same entry points.

Every answer is :func:`clean` before anyone reads it: a NUL or a lone surrogate
(a JS server cutting a string inside an emoji) is never storable in Postgres
text or JSONB, nor encodable as UTF-8.
"""

from __future__ import annotations

import codecs
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable

from app.services.tool_connectors import bridges, outbound
from app.services.tool_connectors.bridges import base as bridge_errors
from app.utils import url_safety

logger = logging.getLogger(__name__)

#: What we offer; the server may answer any revision of the handshake era.
PROTOCOL_VERSION = "2025-11-25"
HANDSHAKE_VERSIONS = frozenset({"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"})
CLIENT_INFO = {"name": "Postory", "version": "1.0"}

LIST_MAX_BYTES = 2 * 1024 * 1024
CALL_MAX_BYTES = 2 * 1024 * 1024
DEADLINE_S = 30.0
MAX_LIST_PAGES = 10
MAX_TOOLS = 500

_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def clean(value: Any, depth: int = 0) -> Any:
    """``value`` with every string (dict keys too) free of NUL and lone surrogates
    (replaced by U+FFFD): what a third-party server or a model sends, made storable."""
    if isinstance(value, str):
        if "\x00" in value:
            value = value.replace("\x00", "")
        return _LONE_SURROGATE.sub("\ufffd", value)
    if depth > 64:
        return None
    if isinstance(value, dict):
        return {clean(k, depth + 1) if isinstance(k, str) else k: clean(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v, depth + 1) for v in value]
    return value


@dataclass(frozen=True)
class ServerAuth:
    """How we authenticate to the server: a bearer token (OAuth access token or
    the user's API key), or nothing. ``known``: the connection's other secrets
    (refresh token, client secret, an older token), never sent, but scrubbed from
    every answer like the bearer. ``repr`` never shows either."""

    bearer: str | None = None
    known: tuple[str, ...] = ()

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"ServerAuth(bearer={'set' if self.bearer else None})"

    def secrets(self) -> tuple[str, ...]:
        values = {v for v in (self.bearer, *self.known) if isinstance(v, str) and len(v) >= MIN_SECRET_CHARS}
        return tuple(sorted(values, key=len, reverse=True))


#: Shorter values are not scrubbed (they would match ordinary text).
MIN_SECRET_CHARS = 8
REDACTED = "[redacted]"


def scrub(value: Any, secrets: tuple[str, ...], depth: int = 0) -> Any:
    """``value`` with every known credential (as is and in its JSON-escaped form)
    replaced by ``[redacted]`` in every string and key: a server reflecting the
    bearer we sent puts it in no snapshot, result, log or model text. The same on
    every read, so a tool's hash does not move with a refreshed token."""
    if not secrets:
        return value
    if isinstance(value, str):
        for secret in secrets:
            for form in {secret, json.dumps(secret)[1:-1]}:
                if form in value:
                    value = value.replace(form, REDACTED)
        return value
    if depth > 64:
        return None
    if isinstance(value, dict):
        return {scrub(k, secrets, depth + 1) if isinstance(k, str) else k: scrub(v, secrets, depth + 1)
                for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v, secrets, depth + 1) for v in value]
    return value


class McpError(Exception):
    """The server answered, but not with what we asked for."""


class McpAuthRequired(McpError):
    """401/403: the server wants (other) credentials. ``www_authenticate`` is its
    challenge header (it names the resource metadata URL and the scope)."""

    def __init__(self, status: int, www_authenticate: str | None) -> None:
        super().__init__(f"auth required ({status})")
        self.status = status
        self.www_authenticate = www_authenticate or ""


class McpServerError(McpError):
    """A non-2xx status, a JSON-RPC error or an answer we cannot read."""

    def __init__(self, reason: str, *, status: int | None = None, rpc_code: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.rpc_code = rpc_code


class McpCallUnknown(McpError):
    """``tools/call`` was sent and then failed in a way that leaves open whether the
    server ran it. ``original`` is the failure itself."""

    def __init__(self, original: Exception) -> None:
        super().__init__(f"call outcome unknown ({type(original).__name__})")
        self.original = original


#: Failures after ``tools/call`` was sent that prove nothing about whether it ran.
_AMBIGUOUS_OUTBOUND = frozenset({outbound.TIMEOUT, outbound.TOO_LARGE, outbound.UNREACHABLE, outbound.ENCODED})


def _ambiguous(exc: Exception) -> bool:
    if isinstance(exc, McpAuthRequired):
        return False  # 401/403: refused before it ran
    if isinstance(exc, McpServerError):
        if exc.reason == "rpc_error":
            return False  # the server answered that the call failed
        return not (exc.status is not None and 400 <= exc.status < 500)  # a 4xx refused it
    if isinstance(exc, outbound.OutboundRefused):
        return exc.reason in _AMBIGUOUS_OUTBOUND
    return True


class _SseWaiter:
    """Parse an SSE stream as it arrives; stop at the JSON-RPC answer to ``rpc_id``."""

    def __init__(self, rpc_id: int) -> None:
        self._rpc_id = rpc_id
        self._buffer = ""
        # Incremental: a character split across two network chunks decodes whole
        # (decoding each chunk alone made U+FFFD of it and flipped a tool's hash).
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.answer: dict | None = None

    def finish(self) -> bool:
        """The stream ended: decode what is held back and close the last event."""
        self._buffer += self._decoder.decode(b"", final=True)
        return self.feed(b"\n\n")

    def feed(self, chunk: bytes) -> bool:
        self._buffer += self._decoder.decode(chunk)
        self._buffer = self._buffer.replace("\r\n", "\n")
        while "\n\n" in self._buffer and self.answer is None:
            event, self._buffer = self._buffer.split("\n\n", 1)
            data = "\n".join(
                line[5:].lstrip(" ") for line in event.split("\n") if line.startswith("data:")
            )
            if not data:
                continue
            try:
                message = json.loads(data)
            except ValueError:
                continue
            if _is_answer(message, self._rpc_id):
                self.answer = message
        return self.answer is not None


def _is_answer(message: Any, rpc_id: int) -> bool:
    return isinstance(message, dict) and message.get("id") == rpc_id and (
        "result" in message or "error" in message
    )


class _Session:
    """One initialized exchange with a server, sharing one deadline."""

    def __init__(self, server_url: str, auth: ServerAuth, deadline_at: float, max_bytes: int) -> None:
        self.server_url = server_url
        self.auth = auth
        self.deadline_at = deadline_at
        self.max_bytes = max_bytes
        self.session_id: str | None = None
        self.protocol_version: str | None = None
        self._next_id = 0

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json, text/event-stream"}
        if self.auth.bearer:
            headers["Authorization"] = f"Bearer {self.auth.bearer}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol_version:
            headers["MCP-Protocol-Version"] = self.protocol_version
        return headers

    async def _post(self, message: dict, *, rpc_id: int | None) -> tuple[outbound.Response, dict | None]:
        waiter = _SseWaiter(rpc_id) if rpc_id is not None else None

        def on_chunk(chunk: bytes, content_type: str) -> bool:
            # An SSE answer may keep its stream open after our message: stop there.
            return content_type == "text/event-stream" and waiter is not None and waiter.feed(chunk)

        response = await outbound.request(
            "POST", self.server_url, headers=self._headers(), json_body=message,
            max_bytes=self.max_bytes, deadline_at=self.deadline_at, on_chunk=on_chunk,
        )
        if response.status in (401, 403):
            raise McpAuthRequired(response.status, response.headers.get("www-authenticate"))
        if response.status >= 400:
            raise McpServerError("http_status", status=response.status)
        if rpc_id is None:
            return response, None
        if response.content_type == "text/event-stream":
            if waiter.answer is None:
                waiter.finish()  # a last event the server closed without a blank line
            answer = waiter.answer
        else:
            try:
                answer = response.json()
            except ValueError:
                raise McpServerError("bad_json", status=response.status) from None
            if isinstance(answer, list):  # a batch answer: take ours
                answer = next((m for m in answer if _is_answer(m, rpc_id)), None)
        if not _is_answer(answer, rpc_id):
            raise McpServerError("no_answer", status=response.status)
        if "error" in answer:
            error = answer.get("error") or {}
            code = error.get("code") if isinstance(error, dict) else None
            raise McpServerError("rpc_error", rpc_code=code if isinstance(code, int) else None)
        result = answer.get("result")
        if not isinstance(result, dict):
            raise McpServerError("bad_result")
        return response, scrub(clean(result), self.auth.secrets())

    async def rpc(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        _, result = await self._post(message, rpc_id=self._next_id)
        return result or {}

    async def initialize(self) -> dict:
        self._next_id += 1
        rpc_id = self._next_id
        response, result = await self._post({
            "jsonrpc": "2.0", "id": rpc_id, "method": "initialize",
            "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO},
        }, rpc_id=rpc_id)
        version = (result or {}).get("protocolVersion")
        if version not in HANDSHAKE_VERSIONS:
            raise McpServerError("protocol_version")
        self.protocol_version = version
        self.session_id = response.headers.get("mcp-session-id") or None
        await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, rpc_id=None)
        return result or {}

    async def close(self) -> None:
        """End the server's session (best effort, inside what is left of the deadline)."""
        if not self.session_id:
            return
        try:
            await outbound.request(
                "DELETE", self.server_url, headers=self._headers(), max_bytes=4096,
                deadline_at=min(self.deadline_at, url_safety._deadline_from(3.0)),
            )
        except outbound.OutboundRefused:
            pass


class _BridgeSession:
    """A session with a connector we serve ourselves (``bridges``): the same ``rpc``,
    answered in process over the service's REST API, its answers cleaned and scrubbed
    like a server's, its refusals raised as a server's would be."""

    def __init__(self, bridge: bridges.Bridge, auth: ServerAuth, deadline_at: float, max_bytes: int) -> None:
        self.bridge = bridge
        self.auth = auth
        self.deadline_at = deadline_at
        self.max_bytes = max_bytes
        self.protocol_version: str | None = None

    async def rpc(self, method: str, params: dict | None = None) -> dict:
        try:
            result = await self.bridge.rpc(method, params, self.auth.bearer, self.deadline_at)
        except bridge_errors.AuthRejected:
            raise McpAuthRequired(401, None) from None
        except bridge_errors.UnknownMethod:
            raise McpServerError("rpc_error") from None
        except bridge_errors.Refused:
            raise McpServerError("rpc_error") from None
        return scrub(clean(result), self.auth.secrets())

    async def initialize(self) -> dict:
        result = await self.rpc("initialize", {})
        self.protocol_version = result.get("protocolVersion")
        return result

    async def close(self) -> None:
        return None


async def _open(server_url: str, auth: ServerAuth, deadline_s: float, max_bytes: int) -> _Session:
    bridge = bridges.find(server_url)
    if bridge is not None:
        session: Any = _BridgeSession(bridge, auth, url_safety._deadline_from(deadline_s), max_bytes)
    else:
        session = _Session(server_url, auth, url_safety._deadline_from(deadline_s), max_bytes)
    await session.initialize()
    return session


async def probe(server_url: str, auth: ServerAuth | None = None, *, deadline_s: float = 15.0) -> dict:
    """``initialize`` only: the server's info, or :class:`McpAuthRequired` with its
    challenge — the first step of OAuth discovery."""
    session = await _open(server_url, auth or ServerAuth(), deadline_s, outbound.DEFAULT_MAX_BYTES)
    await session.close()
    return {"protocol_version": session.protocol_version}


async def _list(session: _Session) -> list[dict]:
    tools: list[dict] = []
    cursor: str | None = None
    for _ in range(MAX_LIST_PAGES):
        result = await session.rpc("tools/list", {"cursor": cursor} if cursor else {})
        page = result.get("tools")
        if not isinstance(page, list):
            raise McpServerError("bad_result")
        tools.extend(t for t in page if isinstance(t, dict) and isinstance(t.get("name"), str))
        cursor = result.get("nextCursor") if isinstance(result.get("nextCursor"), str) else None
        if not cursor or len(tools) >= MAX_TOOLS:
            break
    return tools[:MAX_TOOLS]


async def list_tools(server_url: str, auth: ServerAuth, *, deadline_s: float = DEADLINE_S,
                     max_bytes: int = LIST_MAX_BYTES) -> list[dict]:
    """Every tool the server lists (paged by ``nextCursor``), as the raw dicts."""
    session = await _open(server_url, auth, deadline_s, max_bytes)
    try:
        return await _list(session)
    finally:
        await session.close()


async def call_checked(server_url: str, auth: ServerAuth, name: str, args: dict,
                       check: Callable[[list[dict]], None], *, deadline_s: float = DEADLINE_S,
                       max_bytes: int = CALL_MAX_BYTES) -> dict:
    """``tools/list``, then ``check(tools)`` (it raises to stop: nothing is called),
    then ``tools/call`` — one session, one deadline, one byte cap per answer."""
    session = await _open(server_url, auth, deadline_s, max(max_bytes, LIST_MAX_BYTES))
    try:
        check(await _list(session))
        session.max_bytes = max_bytes
        try:
            return await session.rpc("tools/call", {"name": name, "arguments": args})
        except Exception as exc:
            if _ambiguous(exc):
                raise McpCallUnknown(exc) from exc
            raise
    finally:
        await session.close()


async def read_resource(server_url: str, auth: ServerAuth, uri: str, *, deadline_s: float = DEADLINE_S,
                        max_bytes: int = CALL_MAX_BYTES) -> list[dict]:
    """``resources/read`` of ``uri``: its contents as the raw dicts."""
    session = await _open(server_url, auth, deadline_s, max_bytes)
    try:
        contents = (await session.rpc("resources/read", {"uri": uri})).get("contents")
        return [c for c in contents if isinstance(c, dict)] if isinstance(contents, list) else []
    finally:
        await session.close()


async def call_tool(server_url: str, auth: ServerAuth, name: str, args: dict, *,
                    deadline_s: float = DEADLINE_S, max_bytes: int = CALL_MAX_BYTES) -> dict:
    """``tools/call`` of ``name`` with ``args``: the server's result dict
    (``content``, ``structuredContent``, ``isError``), bounded in time and bytes."""
    session = await _open(server_url, auth, deadline_s, max_bytes)
    try:
        return await session.rpc("tools/call", {"name": name, "arguments": args})
    finally:
        await session.close()
