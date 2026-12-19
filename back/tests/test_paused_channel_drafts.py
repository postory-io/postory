"""A draft saved for a channel that is paused until paid for never goes to another
network. Paused channels left ``owned_connections``,
so the draft's own account was not found and the sole other one
was picked: a Threads draft was scheduled on X, over MCP and API v1."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp.scopes import SCOPE_PUBLISH
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from tests.factories import make_credit_purchase, make_threads_connection, make_user, make_x_connection
from tests.factories.credits import grant_channels
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error

pytestmark = pytest.mark.db


def _soon() -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=60)).isoformat()


async def _v1(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
        return await http.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


@pytest.fixture()
def owner(db):
    """X (the free channel, connected first) and a paid Threads one."""
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    grant_channels(db, user)
    now = datetime.now(timezone.utc)
    x = make_x_connection(db, user, platform_user_id=f"x-{user.id}", platform_username="me",
                          created_at=now - timedelta(days=2))
    threads = make_threads_connection(db, user, platform_user_id=f"th-{user.id}", platform_username="me.th",
                                      created_at=now - timedelta(days=1))
    db.commit()
    return user, x, threads


def _pause(db, connection) -> None:
    connection.paused_at = datetime.now(timezone.utc)
    db.commit()


def _deliveries(db, post_id: str) -> list:
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.post_id == uuid.UUID(post_id)).all()


async def test_editing_a_version_never_drops_the_paused_channel_from_the_draft(db, fake_redis, owner, monkeypatch):
    from app.mcp.tools_drafts import create_draft, update_draft
    from app.services.post_variants import draft_target_ids

    user, x, threads = owner
    as_caller(monkeypatch, db, user)
    post_id = (await create_draft(parts=[{"text": "both"}],
                                  connection_ids=[str(x.id), str(threads.id)]))["draft"]["id"]
    _pause(db, threads)

    await update_draft(post_id=post_id, versions=[{"connection_id": str(x.id), "parts": [{"text": "for X"}]}])

    db.expire_all()
    assert draft_target_ids(db.get(Post, uuid.UUID(post_id))) == [str(x.id), str(threads.id)]
