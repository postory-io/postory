"""The MCP boundary records SDK 400s without changing either ASGI stream."""

from __future__ import annotations

import json
import logging

import httpx
import pytest
from fastmcp import FastMCP
from starlette.routing import Route

from app.mcp import observe_transport
from app.mcp.server import build_mcp_http_app


async def _drive(app, chunks: list[bytes], *, headers=()):
    incoming = [
        {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1}
        for i, chunk in enumerate(chunks)
    ]
    outgoing = []

    async def receive():
        return incoming.pop(0) if incoming else {"type": "http.disconnect"}

    async def send(message):
        outgoing.append(message)

    scope = {"type": "http", "method": "POST", "path": "/mcp/", "headers": list(headers)}
    await app(scope, receive, send)
    return outgoing


async def test_malformed_json_400_keeps_chunked_stream_and_logs_only_fixed_error(caplog):
    seen = []

    async def rejecting_app(scope, receive, send):
        seen.extend([await receive(), await receive()])
        await send({"type": "http.response.start", "status": 400, "headers": []})
        await send({"type": "http.response.body", "body": b'{"error":{"code":-32700,', "more_body": True})
        await send({"type": "http.response.body", "body": b'"message":"Parse error"}}', "more_body": False})

    with caplog.at_level(logging.WARNING, logger="app.mcp.observe_transport"):
        outgoing = await _drive(observe_transport.MCPTransport400Observer(rejecting_app),
                                [b'{"method":"tools/', b'call","params":{"secret":"PRIVATE"}oops'])
    assert [m["body"] for m in seen] == [
        b'{"method":"tools/', b'call","params":{"secret":"PRIVATE"}oops',
    ]
    assert [m["more_body"] for m in seen] == [True, False]
    assert [m["body"] for m in outgoing[1:]] == [
        b'{"error":{"code":-32700,', b'"message":"Parse error"}}',
    ]
    (record,) = caplog.records
    assert record.jsonrpc_method == "unparsed_or_unknown"
    assert record.jsonrpc_error_code == -32700
    assert record.error_class == "parse_error"
    assert record.error_message == "Parse error"
    assert "PRIVATE" not in json.dumps(record.__dict__, default=str)


async def test_early_header_rejection_without_body_read_still_identifies_method(caplog):
    async def rejecting_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 400, "headers": []})
        await send({"type": "http.response.body", "body": b'{"error":{"code":-32001,'
                    b'"message":"account private data"}}', "more_body": False})

    with caplog.at_level(logging.WARNING, logger="app.mcp.observe_transport"):
        await _drive(observe_transport.MCPTransport400Observer(rejecting_app),
                     [b'{"method":"tools/call","params":{"arguments":{"text":"PRIVATE"}}}'],
                     headers=[(b"mcp-method", b"tools/call"), (b"authorization", b"Bearer SECRET")])
    (record,) = caplog.records
    assert record.jsonrpc_method == "tools/call"
    assert record.mcp_header_method == "tools/call"
    assert record.mcp_tool == "unknown_or_unparsed"
    assert record.jsonrpc_error_code == -32001
    assert record.error_class == "other_jsonrpc_error"
    assert record.error_message is None
    assert "PRIVATE" not in json.dumps(record.__dict__, default=str)
    assert "SECRET" not in json.dumps(record.__dict__, default=str)


async def test_known_tool_and_mismatched_method_are_content_free(monkeypatch, caplog):
    monkeypatch.setitem(observe_transport.TOOL_MANIFEST, "get_calendar", object())

    async def rejecting_app(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": 400, "headers": []})
        await send({"type": "http.response.body", "body": b'bad request', "more_body": False})

    body = b'{"method":"tools/call","params":{"name":"get_calendar","arguments":{"query":"PRIVATE"}}}'
    with caplog.at_level(logging.WARNING, logger="app.mcp.observe_transport"):
        await _drive(observe_transport.MCPTransport400Observer(rejecting_app), [body],
                     headers=[(b"mcp-method", b"tools/list")])
    (record,) = caplog.records
    assert record.jsonrpc_method == "tools/call"
    assert record.mcp_method_mismatch is True
    assert record.mcp_tool == "get_calendar"
    assert record.error_class == "http_400"
    assert "PRIVATE" not in json.dumps(record.__dict__, default=str)


async def test_success_does_not_log_or_change_stream(caplog):
    seen = []

    async def good_app(scope, receive, send):
        seen.append(await receive())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok", "more_body": False})

    with caplog.at_level(logging.WARNING, logger="app.mcp.observe_transport"):
        outgoing = await _drive(observe_transport.MCPTransport400Observer(good_app), [b"payload"])
    assert seen[0]["body"] == b"payload"
    assert outgoing[-1]["body"] == b"ok"
    assert caplog.records == []


@pytest.mark.parametrize("content_type,body,expected_class", [
    (None, b'{oops', "invalid_content_type"),
    ("application/json", b'{oops', "parse_error"),
])
async def test_real_fastmcp_pre_dispatch_400_is_observed(content_type, body, expected_class, caplog):
    server = FastMCP("transport-probe")
    mcp_app = server.http_app(path="/", json_response=True, stateless_http=True)
    headers = {
        "accept": "application/json", "mcp-protocol-version": "2026-07-28",
        "mcp-method": "tools/list",
    }
    if content_type:
        headers["content-type"] = content_type
    async with mcp_app.lifespan(mcp_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(observe_transport.MCPTransport400Observer(mcp_app)),
            base_url="http://test",
        ) as client:
            with caplog.at_level(logging.WARNING, logger="app.mcp.observe_transport"):
                response = await client.post("/", content=body, headers=headers)
    assert response.status_code == 400
    (record,) = caplog.records
    assert record.mcp_header_method == "tools/list"
    assert record.error_class == expected_class


async def test_installed_root_observer_sees_real_fastmcp_pre_dispatch_400(caplog):
    mcp_app = build_mcp_http_app()  # installs follow_request_spelling on the SDK root route
    root = next(route for route in mcp_app.routes if isinstance(route, Route) and route.path == "/")
    assert isinstance(root.app, observe_transport.MCPTransport400Observer)
    # Isolate the HTTP transport from OAuth: the same root ASGI app is kept,
    # while the auth middleware's inner SDK app is used as the challenge target.
    spelling = root.app.app
    spelling.slash = spelling.slash.app
    spelling.bare = spelling.bare.app

    async with mcp_app.lifespan(mcp_app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(mcp_app), base_url="http://test") as client:
            with caplog.at_level(logging.WARNING, logger="app.mcp.observe_transport"):
                response = await client.post("/", content=b"{oops", headers={
                    "accept": "application/json",
                    "content-type": "application/json",
                    "mcp-protocol-version": "2026-07-28",
                    "mcp-method": "tools/list",
                })
    assert response.status_code == 400
    (record,) = caplog.records
    assert record.jsonrpc_method == "tools/list"
    assert record.error_class == "parse_error"
    assert '"jsonrpc_method":"tools/list"' in record.getMessage()
    assert '"error_class":"parse_error"' in record.getMessage()
