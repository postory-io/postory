"""A draft whose account was disconnected never goes to another one.

The Disconnect cleared ``posts.social_connection_id``, so the draft read as one that never
had an account and a publish or schedule with no ``connection_id`` took the default or the
sole other account, over MCP and API v1."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import BackgroundTasks
from fastmcp.exceptions import ToolError
from sqlalchemy import text

from app.mcp.scopes import SCOPE_PUBLISH
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from app.services.connectors import disconnect_connection
from tests.factories import make_credit_purchase, make_threads_connection, make_user, make_x_connection
from tests.factories.credits import grant_channels
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def _outside(db, monkeypatch):
    """The ADK ``sessions`` table a Disconnect cleans, and no provider revoke."""
    db.execute(text(
        "CREATE TABLE IF NOT EXISTS sessions (app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
        "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, create_time TIMESTAMP NOT NULL, "
        "update_time TIMESTAMP NOT NULL, PRIMARY KEY (app_name, user_id, id))"
    ))
    db.flush()
    monkeypatch.setattr("app.services.connector_revoke.revoke_connection", lambda *a, **kw: None)


def _soon() -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=60)).isoformat()


@pytest.fixture()
def owner(db):
    """X (connected first) and Threads."""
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


async def _draft(*connections) -> str:
    from app.mcp.tools_drafts import create_draft

    created = await create_draft(parts=[{"text": "hello"}], connection_ids=[str(c.id) for c in connections])
    return created["draft"]["id"]


async def _disconnect(db, user, connection) -> None:
    await disconnect_connection(db, user.id, connection.id, BackgroundTasks())
    db.expire_all()


def _deliveries(db, post_id: str) -> list:
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.post_id == uuid.UUID(post_id)).all()


async def test_mcp_refuses_a_disconnected_accounts_draft_and_takes_a_named_one(db, fake_redis, owner, monkeypatch):
    from app.mcp.tools_publish import preflight_publish, schedule_draft

    user, x, threads = owner
    as_caller(monkeypatch, db, user)
    post_id = await _draft(threads)
    await _disconnect(db, user, threads)

    for call in (lambda: preflight_publish(post_id=post_id),
                 lambda: schedule_draft(post_id=post_id, scheduled_at=_soon())):
        with pytest.raises(ToolError) as raised:
            await call()
        body = error(raised)
        assert body["code"] == "account_gone"
        assert [a["connection_id"] for a in body["accounts"]] == [str(x.id)]
    assert _deliveries(db, post_id) == []

    await schedule_draft(post_id=post_id, scheduled_at=_soon(), connection_id=str(x.id))
    assert [d.social_connection_id for d in _deliveries(db, post_id)] == [x.id]


async def test_api_v1_refuses_it_too(db, fastapi_app, fake_redis, owner, monkeypatch):
    user, _x, threads = owner
    as_caller(monkeypatch, db, user)
    post_id = await _draft(threads)
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    db.commit()
    await _disconnect(db, user, threads)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as http:
        answer = await http.post(f"/api/v1/drafts/{post_id}/schedule", headers={"Authorization": f"Bearer {key}"},
                                 json={"scheduled_at": _soon()})

    assert (answer.status_code, answer.json()["code"]) == (404, "account_gone")
    assert _deliveries(db, post_id) == []


async def test_its_duplicate_is_refused_too(db, fake_redis, owner, monkeypatch):
    from app.mcp.tools_restore import duplicate_draft
    from app.mcp.tools_publish import schedule_draft

    user, _x, threads = owner
    as_caller(monkeypatch, db, user)
    post_id = await _draft(threads)
    await _disconnect(db, user, threads)
    copy_id = (await duplicate_draft(post_id=post_id))["draft"]["id"]

    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=copy_id, scheduled_at=_soon())

    assert error(raised)["code"] == "account_gone"
    assert _deliveries(db, copy_id) == []


async def test_a_draft_saved_from_its_chat_card_is_refused_too(db, fake_redis, owner, monkeypatch):
    """qa: "Customize with AI" on the lost draft, then "Open in editor" saved a copy with no mark."""
    from app.mcp.tools_publish import schedule_draft
    from app.services.studio_drafts import save_session_post
    from app.services.studio_post_ops import board_accounts

    user, _x, threads = owner
    as_caller(monkeypatch, db, user)
    post_id = await _draft(threads)
    await _disconnect(db, user, threads)
    card = {"post": "hello", **board_accounts(db.get(Post, uuid.UUID(post_id)))}
    copy_id = str(save_session_post(db, user, {}, card).post.id)

    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=copy_id, scheduled_at=_soon())

    assert error(raised)["code"] == "account_gone"
    assert _deliveries(db, copy_id) == []


async def test_a_chat_card_cleared_by_the_disconnect_saves_with_the_mark(db, owner):
    from app.services.sessions.account_set import off_gone_main
    from app.services.studio_drafts import save_session_post

    user, x, threads = owner
    card = {"post": "hello", "social_connection_id": str(threads.id)}
    await _disconnect(db, user, threads)

    for turned in (off_gone_main(card, [str(x.id)]), card):  # cleared, and one a turn wrote back as it was
        saved = save_session_post(db, user, {}, turned).post
        assert (saved.social_connection_id, saved.main_account_gone) == (None, True)


async def test_a_draft_that_keeps_another_account_goes_there(db, fake_redis, owner, monkeypatch):
    from app.mcp.tools_publish import schedule_draft

    user, x, threads = owner
    as_caller(monkeypatch, db, user)
    post_id = await _draft(threads, x)
    await _disconnect(db, user, threads)

    await schedule_draft(post_id=post_id, scheduled_at=_soon())

    assert [d.social_connection_id for d in _deliveries(db, post_id)] == [x.id]


async def test_an_extra_accounts_draft_refuses_once_every_account_is_gone(db, fake_redis, owner, monkeypatch):
    from app.mcp.tools_publish import schedule_draft

    user, x, threads = owner
    make_x_connection(db, user, platform_user_id=f"x2-{user.id}", platform_username="other")  # one stays
    db.commit()
    as_caller(monkeypatch, db, user)
    post_id = await _draft(threads, x)
    await _disconnect(db, user, threads)
    await _disconnect(db, user, x)

    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=post_id, scheduled_at=_soon())

    assert error(raised)["code"] == "account_gone"
    assert db.get(Post, uuid.UUID(post_id)).social_connection_id is None
    assert _deliveries(db, post_id) == []
