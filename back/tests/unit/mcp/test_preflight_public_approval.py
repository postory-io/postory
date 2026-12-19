"""A quote is not the human's approval, even when its token is chat-trusted.

The import cases left with the import product: a refresh has
no quote token (``test_mcp_refresh_tools``)."""

import json

import pytest
from fastmcp import Client, FastMCP

from app.mcp import confirm_store
from app.mcp.server import register_tools
from app.models.publish_task import PublishTask
from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


@pytest.fixture()
def owner(db, monkeypatch):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    return user, connection


async def test_wire_quote_reports_human_state_without_sending(db, fake_redis, owner):
    user, connection = owner
    post = make_post(db, user, content="Preview only", social_connection_id=connection.id)
    publishes = db.query(PublishTask).count()
    server = FastMCP("public preview contract")
    register_tools(server)
    async with Client(server) as client:
        result = await client.call_tool("preflight_publish", {"post_id": str(post.id)})
    body = json.loads(result.content[0].text)
    assert body["approval_status"] == "needs_chat_yes"
    assert "approved_via" not in body
    assert "approval_url" not in body
    assert body["confirmation_token"]
    assert db.query(PublishTask).count() == publishes
    # The internal capability still works exactly as before. The public state
    # describes whether a human decision is needed, not the storage state.
    record = confirm_store.consume(body["confirmation_token"])
    assert record["approved_via"] == "chat"
    assert confirm_store.consume(body["confirmation_token"]) is None
