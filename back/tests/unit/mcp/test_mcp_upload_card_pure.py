"""The parts with no database: chat-file parsing, the result shape,
the upload token's one home, the upload route's pre-body refusals and CORS.

The draft side (real rows, the grant re-checks, R2 as a dict) is
``test_mcp_media_chat.py`` / ``test_mcp_upload_card.py``; everything here runs
on ``fake_redis`` and hand-built servers, never the app lifespan.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastmcp import Client, FastMCP

from app.mcp import media_chat_ops, upload_tokens
from app.mcp.auth import McpCaller
from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.widgets import PAYLOAD_KEY
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

POST_ID = "00000106-0000-4000-8000-000000000106"
SIGNED = "https://files.oaiusercontent.com/file-abc?sig=SECRET"


# --------------------------------------------------------------------------- #
# What `files` may arrive as
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, []),
        ("", []),
        ([], []),
        ({"download_url": SIGNED, "file_id": "f"}, [{"download_url": SIGNED, "file_id": "f"}]),
        (json.dumps([{"download_url": SIGNED, "file_id": "f"}]), [{"download_url": SIGNED, "file_id": "f"}]),
        ("file-abc", ["file-abc"]),  # ChatGPT mobile: a reference, not a file
        ("[not json", ["[not json"]),
    ],
)
def test_files_are_normalized_without_raising(raw, expected):
    assert media_chat_ops.normalize_files(raw) == expected


def _body(**kw):
    defaults = dict(post_id=POST_ID, part=1, platform="x", attached=[], failed=[],
                    draft=None, shas=[], asked=True)
    return media_chat_ops.result_body(**{**defaults, **kw})


def test_the_status_says_what_landed_and_when_the_card_is_needed():
    media = {"id": "m1", "type": "image"}
    not_received = {"index": 0, "code": "file_not_received", "message": "x"}
    other = {"index": 1, "code": "too_large", "message": "y"}
    assert _body(asked=False)["status"] == "awaiting_upload"
    assert _body(asked=False)["upload_card"] is True
    assert _body(failed=[not_received])["status"] == "awaiting_upload"
    assert _body(attached=[media])["status"] == "attached"
    assert "upload_card" not in _body(attached=[media])
    assert _body(attached=[media], failed=[other])["status"] == "partial"
    assert _body(failed=[other])["status"] == "failed"
    # The card's rules ride every awaiting body; the hashes are for the audit.
    assert "X:" in _body(asked=False)["rules"]
    assert _body(shas=["abc"])["content_shas"] == ["abc"]


def test_a_failure_in_chat_words():
    from app.mcp.errors import McpFailure

    gone = media_chat_ops._failed(0, McpFailure("no", code="unreachable_url"))
    assert gone["code"] == "download_failed" and "attach_media_from_chat" in gone["hint"]
    heic = media_chat_ops._failed(1, McpFailure("no", code="not_an_image"))
    assert media_chat_ops.CONVERT_HINT in heic["message"] and "hint" not in heic


# --------------------------------------------------------------------------- #
# The token lives in the result _meta only
# --------------------------------------------------------------------------- #
def _caller() -> McpCaller:
    return McpCaller(user_id=uuid.uuid4(), is_admin=False, grant_id=uuid.uuid4(),
                     client_id="client-probe")


def _card_server(body: dict) -> FastMCP:
    server = FastMCP(name="upload-card-test", middleware=[StructuredContentStrip()])

    async def attach_media_from_chat(post_id: str) -> dict:
        return dict(body)

    server.tool(attach_media_from_chat, output_schema=None)
    return server


async def test_the_upload_token_rides_meta_only_and_maps_to_one_part(fake_redis, monkeypatch):
    caller = _caller()
    monkeypatch.setattr("app.mcp.auth.resolve_caller", lambda: caller)
    body = _body(asked=False, part=2)
    body.pop("content_shas")
    async with Client(_card_server(body)) as client:
        result = await client.call_tool("attach_media_from_chat", {"post_id": POST_ID})

    payload = result.meta[PAYLOAD_KEY]
    assert payload["widget"] == "media_upload" and payload["state"] == "waiting"
    token = payload["upload"]["token"]
    assert payload["upload"]["url"].endswith("/api/mcp/uploads")
    assert payload["upload"]["expires_in"] == upload_tokens.TOKEN_TTL_SECONDS
    # Never in what the model reads.
    assert token not in result.content[0].text and "upload" not in json.loads(result.content[0].text)
    assert result.structured_content is None
    # Stored hashed, bound to the caller and the part, with a TTL.
    keys = fake_redis.keys("mcp:upload:*")
    assert len(keys) == 1 and token not in keys[0]
    assert 0 < fake_redis.ttl(keys[0]) <= upload_tokens.TOKEN_TTL_SECONDS
    record = upload_tokens.load(token)
    assert record == {"user_id": str(caller.user_id), "grant_id": str(caller.grant_id),
                      "client_id": "client-probe", "post_id": POST_ID, "part": 2}
    assert upload_tokens.load(token + "x") is None and upload_tokens.load("") is None


async def test_no_token_when_nothing_is_left_to_upload(fake_redis, monkeypatch):
    monkeypatch.setattr("app.mcp.auth.resolve_caller", _caller)
    body = _body(attached=[{"id": str(uuid.uuid4()), "type": "image", "file_name": "a.png"}])
    body.pop("content_shas")
    async with Client(_card_server(body)) as client:
        result = await client.call_tool("attach_media_from_chat", {"post_id": POST_ID})
    payload = result.meta[PAYLOAD_KEY]
    assert payload["state"] == "done" and "upload" not in payload
    assert fake_redis.keys("mcp:upload:*") == []


async def test_a_token_that_cannot_be_minted_draws_unavailable(fake_redis, monkeypatch):
    def broken():
        raise RuntimeError("redis down")

    monkeypatch.setattr("app.mcp.auth.resolve_caller", _caller)
    monkeypatch.setattr(upload_tokens, "_redis", broken)
    body = _body(asked=False)
    body.pop("content_shas")
    async with Client(_card_server(body)) as client:
        result = await client.call_tool("attach_media_from_chat", {"post_id": POST_ID})
    payload = result.meta[PAYLOAD_KEY]
    assert payload["state"] == "unavailable" and "upload" not in payload


def test_a_download_url_never_reaches_the_trail():
    from app.mcp import call_log
    from app.mcp.tools_media_chat import _chat_args_summary

    files = [{"download_url": SIGNED, "file_id": "f", "file_name": "a.png"}]
    summary = _chat_args_summary({"post_id": POST_ID, "part": 1, "files": files})
    assert summary["files_count"] == 1 and "SECRET" not in json.dumps(summary)
    for sent in (files, json.dumps(files)):
        stored, _cut = call_log.args_payload({"post_id": POST_ID, "files": sent})
        text = json.dumps(stored)
        assert "SECRET" not in text and "files.oaiusercontent.com" in text


def test_the_tool_advertises_chatgpt_file_params():
    from app.mcp.registry import TOOL_MANIFEST

    spec = TOOL_MANIFEST["attach_media_from_chat"]
    assert spec.meta == {"openai/fileParams": ["files"]}
    assert spec.scope == "postory:drafts" and spec.read_only is False


# --------------------------------------------------------------------------- #
# The route: refusals before the body, and CORS for a sandboxed iframe
# --------------------------------------------------------------------------- #
@pytest.fixture()
def api(fake_redis):
    """The upload router alone behind the MCP CORS layer — no lifespan, no DB."""
    from app.api.routes.mcp_uploads import router
    from app.middleware.mcp_cors import McpWildcardCORSMiddleware

    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.add_middleware(McpWildcardCORSMiddleware, allowlisted_origins=["http://localhost:5550"])
    return TestClient(app)


def test_an_oversized_upload_is_refused_before_its_body(api, monkeypatch):
    from app.api.routes import mcp_uploads

    def never(*_a, **_k):
        raise AssertionError("authorize ran for an oversized body")

    monkeypatch.setattr(mcp_uploads.ops, "authorize", never)
    huge = str(mcp_uploads.MAX_REQUEST_BYTES + 1)
    response = api.post("/api/mcp/uploads", content=b"x",
                        headers={"Content-Length": huge, "Authorization": "Bearer t"})
    assert response.status_code == 413 and response.json()["code"] == "too_large"
    assert response.headers["cache-control"] == "no-store"


def test_an_unknown_token_is_a_401_link_expired(api):
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic x"}):
        response = api.get("/api/mcp/uploads", headers=headers)
        assert response.status_code == 401, headers
        assert response.json() == {"code": "upload_link_expired",
                                   "message": "This upload link expired. Ask the assistant "
                                              "to open the upload card again."}
    # The token before the id: no bearer learns nothing from a bad id.
    assert api.delete("/api/mcp/uploads/not-a-uuid").status_code == 401


def test_a_sandboxed_iframe_passes_preflight_without_credentials(api):
    response = api.options("/api/mcp/uploads", headers={
        "Origin": "null",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in response.headers
    assert "POST" in response.headers["access-control-allow-methods"]
