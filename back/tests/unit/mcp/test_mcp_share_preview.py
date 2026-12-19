"""``share_preview`` on MCP's ``create_draft`` and ``schedule_draft``:
it makes the post's public read-only link, and the answer carries
``preview_url`` whenever the post has one — absent otherwise."""

from __future__ import annotations

import pytest

from app.models.post_share_link import PostShareLink
from app.services import post_share_links as service
from tests.factories import make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _soon,
    solo,
)

pytestmark = pytest.mark.db


@pytest.fixture()
def one(db, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me_x")
    as_caller(monkeypatch, db, user)
    return user


async def test_create_draft_share_preview_returns_preview_url(db, fake_redis, one):
    from app.mcp.tools_drafts import create_draft

    body = await create_draft(parts=[{"text": "Hello"}], share_preview=True)

    url = body["draft"]["preview_url"]
    db.expire_all()
    link = db.query(PostShareLink).one()
    assert str(link.post_id) == body["draft"]["id"]
    assert url == service.share_url(link.token)


async def test_create_draft_without_share_preview_has_no_preview_url(db, fake_redis, one):
    from app.mcp.tools_drafts import create_draft

    body = await create_draft(parts=[{"text": "Hello"}])

    assert "preview_url" not in body["draft"]
    db.expire_all()
    assert db.query(PostShareLink).count() == 0


async def test_schedule_draft_share_preview_returns_preview_url(db, fake_redis, solo):
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)

    body = await schedule_draft(post_id=str(post.id), scheduled_at=_soon(45), share_preview=True)

    assert body["already_scheduled"] is False
    assert body["preview_url"] == service.preview_url_for(post, db=db)


async def test_schedule_draft_names_an_existing_link_unasked(db, fake_redis, solo):
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    url = service.preview_url_for(post, db=db, create=True)

    body = await schedule_draft(post_id=str(post.id), scheduled_at=_soon(45))

    assert body["preview_url"] == url
