"""Text Postgres cannot store, and pydantic refusals inside an operation, answer
a clean refusal naming the field.

* the guard's door: a NUL anywhere in an operation's arguments is
  ``validation_failed`` / ``unstorable_text`` before the body, audited, on both
  transports — never the driver's sentence or a 500 later;
* ``error_body``: a pydantic ``ValidationError`` raised inside an operation
  never sends ``str(exc)`` (it quotes the input);
* the settings routes' request models and OAuth registration refuse it too.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastmcp.exceptions import ToolError
from mcp.server.auth.provider import RegistrationError
from pydantic import BaseModel, ValidationError

from app.api.routes.api_keys import CreateApiKeyRequest
from app.api.routes.feeds import CreateFeedRequest, PreviewFeedRequest, UpdateFeedRequest
from app.api.routes.webhooks import CreateWebhookRequest, UpdateWebhookRequest
from app.mcp import errors, oauth_store, tools_drafts, tools_media  # noqa: F401  (registers the tools)
from app.mcp.errors import McpFailure
from app.mcp.guard import invoke
from app.mcp.input_validation import unstorable_failure
from app.mcp.oauth_provider import PostoryOAuthProvider
from app.mcp.registry import SCOPE_DRAFTS, TOOL_MANIFEST, ToolClass, mcp_tool
from app.models.mcp_oauth import McpAuditEvent, McpCallLog
from app.schemas.post import CreatePostRequest
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._oauth_support import _client_info
from tests.unit.mcp.test_guard_invoke import _principal

TOOL_NAME = "unstorable_door_probe_tool"
SECRET = "private a\x00b words"


class _Part(BaseModel):
    text: str


@pytest.fixture()
def probe():
    ran: list = []

    @mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, name=TOOL_NAME)
    async def _probe(parts: list[_Part] | None = None, labels: list[str] | None = None,
                     extra: dict | None = None) -> dict:
        ran.append(True)
        return {"ok": True}

    try:
        yield _probe, ran
    finally:
        TOOL_MANIFEST.pop(TOOL_NAME, None)


@pytest.mark.db
async def test_the_door_refuses_a_nul_on_both_transports_audited(db, fake_redis, monkeypatch, probe):
    tool, ran = probe
    user = make_user(db)

    as_caller(monkeypatch, db, user, scopes=[SCOPE_DRAFTS])
    with pytest.raises(ToolError) as over_mcp:
        await tool(parts=[{"text": "ok"}, {"text": SECRET}])
    body = json.loads(str(over_mcp.value))
    assert body["code"] == "validation_failed"
    assert body["issues"] == [{"field": "parts.1.text", "code": "unstorable_text"}]
    assert "parts.1.text" in body["message"] and "private" not in body["message"]

    caller = _principal(db, user, scopes=[SCOPE_DRAFTS])
    with pytest.raises(McpFailure) as over_rest:
        await invoke(TOOL_NAME, caller, labels=["fine", SECRET])
    assert errors.error_body(over_rest.value)["issues"] == [{"field": "labels.1", "code": "unstorable_text"}]

    assert ran == []  # refused before the body
    rows = db.query(McpAuditEvent).filter(McpAuditEvent.tool == TOOL_NAME).all()
    assert sorted((r.transport, r.error_code) for r in rows) == [
        ("mcp", "validation_failed"), ("rest", "validation_failed"),
    ]
    assert db.query(McpCallLog).filter(McpCallLog.tool == TOOL_NAME).count() == 2  # both transports, text scrubbed


@pytest.mark.db
async def test_a_refusal_whose_summary_holds_the_unstorable_text_is_still_audited(db, fake_redis, monkeypatch):
    """The media summary keeps a URL's host: a NUL there once lost the row."""
    user = make_user(db)
    url = "https://exa\x00mple.com/a.png"

    as_caller(monkeypatch, db, user, scopes=[SCOPE_DRAFTS])
    with pytest.raises(ToolError):
        await tools_media.attach_media_from_url(post_id=str(uuid.uuid4()), url=url)
    with pytest.raises(McpFailure):
        await invoke("attach_media_from_url", _principal(db, user, scopes=[SCOPE_DRAFTS]),
                     post_id=str(uuid.uuid4()), url=url)

    rows = db.query(McpAuditEvent).filter(McpAuditEvent.tool == "attach_media_from_url").all()
    assert sorted((r.transport, r.error_code, r.args_summary["url_host"]) for r in rows) == [
        ("mcp", "validation_failed", "exa\ufffdmple.com"), ("rest", "validation_failed", "exa\ufffdmple.com"),
    ]


def test_a_user_dict_key_never_names_the_field():
    failure = unstorable_failure(TOOL_MANIFEST["create_draft"].fn, {"labels": ["x"], "connection_ids": None,
                                                                   "parts": [{"text": "ok", "my secret\x00": 1}]})
    assert failure.to_dict()["issues"] == [{"field": "parts.0.unknown_field", "code": "unstorable_text"}]
    assert "secret" not in failure.message


def test_an_emoji_passes_the_door():
    assert unstorable_failure(TOOL_MANIFEST["create_draft"].fn, {"parts": [{"text": "hi \U0001F600"}]}) is None


def test_a_validation_error_inside_an_operation_never_echoes_the_input():
    with pytest.raises(ValidationError) as caught:
        CreatePostRequest(content="secret words", social_connection_id=uuid.uuid4(), topic_tag="a.b")
    body = errors.error_body(caught.value)
    assert body == {
        "code": "invalid_argument",
        "message": "Topic tag cannot contain '.' or '&'.",
        "issues": [{"field": "topic_tag", "code": "value_error"}],
    }

    with pytest.raises(ValidationError) as caught:
        CreatePostRequest(content="x", social_connection_id=uuid.uuid4(),
                          connection_parts_overrides={str(uuid.uuid4()): [{"content": SECRET}]})
    body = errors.error_body(caught.value)
    assert body["issues"] == [{"field": "connection_parts_overrides.unknown_field.0.content",
                               "code": "unstorable_text"}]
    assert "private" not in json.dumps(body) and "CreatePostRequest" not in body["message"]


@pytest.mark.parametrize("model, body", [
    (CreateApiKeyRequest, {"name": SECRET}),
    (CreateWebhookRequest, {"url": "https://example.com/h", "events": ["post.published"], "name": SECRET}),
    (UpdateWebhookRequest, {"url": "https://example.com/" + SECRET}),
    (PreviewFeedRequest, {"url": "https://example.com/" + SECRET}),
    (CreateFeedRequest, {"url": "https://example.com/" + SECRET, "connection_ids": ["x"]}),
    (UpdateFeedRequest, {"title": SECRET}),
])
def test_settings_request_models_refuse_unstorable_text(model, body):
    with pytest.raises(ValidationError) as caught:
        model(**body)
    assert caught.value.errors()[0]["type"] == "unstorable_text"


@pytest.mark.db
@pytest.mark.parametrize("name", ["a\x00b", "a\ud800b"])
async def test_registration_refuses_unstorable_client_metadata(db, fake_redis, name):
    client = _client_info(client_name=name)
    with pytest.raises(RegistrationError) as caught:
        await PostoryOAuthProvider().register_client(client)
    assert caught.value.error == "invalid_client_metadata"
    assert "client_name" in caught.value.error_description
    assert oauth_store.get_client_data(client.client_id) is None
