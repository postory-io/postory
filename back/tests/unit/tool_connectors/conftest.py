"""A fake world for tool connectors: public DNS by default, a fake server behind
the one transport seam (``outbound._transport_for``).

The fake transport does what the pinned one does before it connects — asks the
request's ``DnsPin`` for the validated address (``address_for``), which refuses a
private host — and then answers from ``routes`` instead of a socket. Every request
that reached it is in ``server.seen`` (method, url, authorization, body), so a test
proves what was and was NOT sent.
"""

from __future__ import annotations

from typing import Callable

import httpx
import pytest

from app.services.tool_connectors import outbound
from app.utils import url_safety

PUBLIC_IP = "93.184.216.34"


class FakeServer:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Callable[[httpx.Request], httpx.Response]] = {}
        self.seen: list[dict] = []
        self.private: dict[str, str] = {}

    def on(self, method: str, url: str, handler) -> None:
        self.routes[(method, url)] = handler if callable(handler) else (lambda _r, h=handler: h)

    def resolve(self, host: str) -> list[str]:
        import ipaddress

        try:
            return [str(ipaddress.ip_address(host.strip("[]")))]  # a literal resolves to itself
        except ValueError:
            return [self.private.get(host, PUBLIC_IP)]


class FakeTransport(httpx.AsyncBaseTransport):
    def __init__(self, pin: url_safety.DnsPin, server: FakeServer) -> None:
        self.pin = pin
        self.server = server

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.pin.address_for(request.url.host)  # the pinned backend's connect-time check
        body = await request.aread()
        self.server.seen.append({
            "method": request.method, "url": str(request.url),
            "authorization": request.headers.get("authorization"), "body": body,
        })
        handler = self.server.routes.get((request.method, str(request.url)))
        if handler is None:
            return httpx.Response(404, request=request)
        response = handler(request)
        response.request = request
        return response


@pytest.fixture()
def server(monkeypatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(url_safety, "_resolve", fake.resolve)
    monkeypatch.setattr(outbound, "_transport_for", lambda pin: FakeTransport(pin, fake))
    return fake


def jsonrpc_server(fake: FakeServer, url: str, tools: list[dict], *, bearer: str | None = None,
                   sse_list: bool = False, challenge: str | None = None) -> None:
    """A minimal MCP server at ``url`` (initialize, notifications, tools/list, tools/call)."""
    import json

    def handle(request: httpx.Request) -> httpx.Response:
        if bearer is not None and request.headers.get("authorization") != f"Bearer {bearer}":
            headers = {"WWW-Authenticate": challenge} if challenge else {}
            return httpx.Response(401, headers=headers)
        msg = json.loads(request.content or b"{}")
        if "id" not in msg:
            return httpx.Response(202)
        method = msg["method"]
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake"}}
        elif method == "tools/list":
            result = {"tools": tools}
        elif method == "tools/call":
            result = {"content": [{"type": "text", "text": "ok"}]}
        else:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601}})
        answer = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
        if sse_list and method == "tools/list":
            return httpx.Response(200, content=f"event: message\ndata: {json.dumps(answer)}\n\n".encode(),
                                  headers={"Content-Type": "text/event-stream"})
        return httpx.Response(200, json=answer, headers={"Mcp-Session-Id": "s-1"})

    fake.on("POST", url, handle)
    fake.on("DELETE", url, httpx.Response(200))
