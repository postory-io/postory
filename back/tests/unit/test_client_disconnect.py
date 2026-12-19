"""A client that hangs up mid-body is an INFO line, not an unhandled 500 (INFRA app-back-47f012fe)."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from app.middleware.client_disconnect import ClientDisconnectMiddleware


async def _read_body(request: Request) -> Response:
    await request.body()
    return Response("ok")


def _app(with_fix: bool) -> FastAPI:
    """Production's shape: a global Exception handler, a BaseHTTPMiddleware, and a mounted sub-app (fastmcp's) reading the body."""
    app = FastAPI()
    app.router.routes.append(Mount("/mcp", app=Starlette(routes=[Route("/", _read_body, methods=["POST"])])))

    @app.exception_handler(Exception)
    async def _global(request, exc):
        logging.getLogger("app.main").error("Unhandled exception: %s", type(exc).__name__)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    @app.middleware("http")
    async def _rid(request, call_next):
        return await call_next(request)

    if with_fix:
        app.add_middleware(ClientDisconnectMiddleware)
    return app


async def _hang_up(app) -> list[dict]:
    """POST /mcp/ whose client sends one chunk of body, then disconnects."""
    messages = iter([
        {"type": "http.request", "body": b'{"jsonrpc"', "more_body": True},
        {"type": "http.disconnect"},
    ])
    sent: list[dict] = []

    async def receive():
        return next(messages, {"type": "http.disconnect"})

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "https", "path": "/mcp/", "raw_path": b"/mcp/", "root_path": "", "query_string": b"",
        "headers": [(b"host", b"postory.io"), (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1), "server": ("postory.io", 443),
    }
    await app(scope, receive, send)
    return sent


@pytest.mark.asyncio
async def test_without_the_middleware_a_hang_up_is_an_unhandled_error(caplog):
    caplog.set_level(logging.INFO)
    with pytest.raises(ClientDisconnect):
        await _hang_up(_app(with_fix=False))
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


@pytest.mark.asyncio
async def test_a_hang_up_mid_body_logs_info_and_no_error(caplog):
    caplog.set_level(logging.INFO)
    await _hang_up(_app(with_fix=True))  # returns: nothing reaches uvicorn's "Exception in ASGI application"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert any(
        r.name == "app.middleware.client_disconnect" and r.levelno == logging.INFO and "POST /mcp/" in r.getMessage()
        for r in caplog.records
    )


@pytest.mark.asyncio
async def test_any_other_exception_still_reaches_the_global_handler(caplog):
    app = _app(with_fix=True)

    async def _boom(request):
        raise RuntimeError("real defect")

    app.router.routes.append(Route("/boom", _boom, methods=["GET"]))
    caplog.set_level(logging.INFO)
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "https",
        "path": "/boom", "raw_path": b"/boom", "root_path": "", "query_string": b"", "headers": [],
        "client": ("127.0.0.1", 1), "server": ("postory.io", 443),
    }
    with pytest.raises(RuntimeError):
        await app(scope, receive, send)
    assert sent[0]["status"] == 500
    assert any(r.name == "app.main" and r.levelno == logging.ERROR for r in caplog.records)


def test_the_mcp_sdks_own_hang_up_error_becomes_one_info_line(caplog):
    caplog.set_level(logging.INFO)
    log = logging.getLogger("mcp.server.streamable_http")
    try:
        raise ClientDisconnect()
    except ClientDisconnect:
        log.exception("Error handling POST request")
    try:
        raise ValueError("a real transport fault")
    except ValueError:
        log.exception("Error handling POST request")
    hang_up, real = [r for r in caplog.records if r.name == "mcp.server.streamable_http"]
    assert (hang_up.levelno, hang_up.exc_info) == (logging.INFO, None)
    assert "hung up" in hang_up.getMessage() and not hang_up.exc_text  # no traceback for prod-watch to read
    assert real.levelno == logging.ERROR and real.exc_info


def test_the_prod_app_has_it_outermost():
    from app.main import app

    assert app.user_middleware[0].cls is ClientDisconnectMiddleware
