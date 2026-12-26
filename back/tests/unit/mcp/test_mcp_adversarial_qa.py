"""Disposable, wire-level adversarial QA; no external delivery or network."""
from datetime import datetime, timezone
import functools
import json
import uuid

import pytest
from fastmcp import Client, FastMCP

from app.mcp.observe import McpTelemetryMiddleware
from app.mcp.server import TOOL_MANIFEST
from app.models.post import Post
from app.models.x_import import XImportedReply
from tests.factories import make_post, make_threads_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db
SECRET = "PRIVATE_QA_SENTINEL_9c280f"


@functools.cache
def _every_tool_server():
    """Every tool on one server. Building 123 schemas is the cost; the server holds no user."""
    server = FastMCP("adversarial-qa", middleware=[McpTelemetryMiddleware()])
    for spec in TOOL_MANIFEST.values():
        server.tool(spec.fn)
    return server


@pytest.fixture()
def wire(db, monkeypatch, fake_redis):
    user = make_user(db)
    connection = make_x_connection(db, user)
    as_caller(monkeypatch, db, user)
    return _every_tool_server(), user, connection


async def call(wire, name, arguments):
    async with Client(wire[0]) as client:
        result = await client.call_tool(name, arguments, raise_on_error=False)
    text = "\n".join(getattr(item, "text", "") for item in result.content)
    return result.is_error, text


@pytest.mark.parametrize("part", [
    {"text": "safe draft", "media_ids": [str(uuid.UUID(int=1))]},
    {"content": "intended text"},
    {"text": "safe draft", "scheduled_at": "2030-01-01T12:00:00Z"},
])
async def test_wire_rejects_unsupported_nested_create_fields(db, wire, part):
    before = db.query(Post).filter(Post.user_id == wire[1].id).count()
    error, response = await call(wire, "create_draft", {"parts": [part]})
    db.expire_all()
    after = db.query(Post).filter(Post.user_id == wire[1].id).count()
    assert error and after == before, (
        f"Unsupported fields must refuse without save; error={error}, "
        f"created={after-before}, response={response[:1200]}"
    )


@pytest.mark.parametrize("arguments", [
    {"days": 1_000_000_000},
    {"days": 10**40},
    {"since": "2026-09-02", "until": "2026-09-01"},
])
async def test_wire_invalid_period_is_actionable(wire, arguments):
    error, response = await call(wire, "list_posts", arguments)
    assert error and "invalid_argument" in response and "internal_error" not in response, response


async def test_wire_reversed_draft_dates_are_refused(wire):
    error, response = await call(wire, "list_drafts", {
        "date_from": "2026-09-02", "date_to": "2026-09-01",
    })
    assert error and "invalid_argument" in response, response


async def test_a_run_may_name_its_key_in_words(db, wire):
    """A Bot's daily run named its key after the story, 38 characters, and its first publish was refused at a UUID's
    36: any string is a key, and the same one again is a retry."""
    args = {"parts": [{"text": "news of the day"}], "idempotency_key": "daily-news-2026-12-24-firegoat-publish"}
    error, first = await call(wire, "create_draft", args)
    assert not error, first
    error, again = await call(wire, "create_draft", args)
    assert not error and "replayed" in again, again


async def test_wire_idempotency_replay_preserves_x_scope(db, wire):
    user = wire[1]
    other = make_threads_connection(db, user)
    key = uuid.uuid4()
    seeded = make_post(db, user, social_connection_id=other.id,
                       content=SECRET, idempotency_key=key)
    error, response = await call(wire, "create_draft", {
        "parts": [{"text": "new X draft"}], "idempotency_key": str(key),
    })
    assert error and SECRET not in response and str(seeded.id) not in response, response


@pytest.mark.parametrize("name,arguments", [
    ("list_posts", {"limit": SECRET}),
    ("create_draft", {"parts": [{"text": {"private": SECRET}}]}),
    ("create_draft", {"parts": [{"text": SECRET * 1200}]}),
    # Past max_length: any shorter string is a valid key (uuid5).
    ("create_draft", {"parts": [{"text": "safe"}], "idempotency_key": SECRET * 8}),
])
async def test_wire_validation_error_keeps_private_values_out(wire, name, arguments):
    error, response = await call(wire, name, arguments)
    assert error, response[:1000]
    assert SECRET not in response, response[:1200]
    assert len(response.encode()) < 4096, f"Validation error has {len(response.encode())} bytes"


async def test_wire_parent_search_has_bounded_reply_fanout(db, monkeypatch, wire):
    user, conn = wire[1:]
    now = datetime.now(timezone.utc)
    for index in range(125):
        db.add(XImportedReply(
            user_id=user.id, social_connection_id=conn.id,
            platform_post_id=f"qa-{index}", parent_post_id="qa-parent",
            parent_text="shared parent", text=f"reply {index}",
            posted_at=now,
        ))
    db.flush()
    error, response = await call(wire, "search_replies_by_parent", {
        "query": "shared parent", "limit": 1,
    })
    assert not error, response
    body = json.loads(response)
    replies = body["items"][0]["replies"]
    assert len(replies) <= 100, (
        f"One parent returned {len(replies)} replies / {len(response.encode())} bytes; "
        "parent limit does not bound nested response"
    )
