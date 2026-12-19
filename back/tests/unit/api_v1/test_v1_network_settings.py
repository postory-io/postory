"""``network_settings`` on ``POST``/``PATCH /api/v1/drafts`` —
the ``create_draft``/``update_draft`` operation (``tests/unit/mcp/test_mcp_network_settings.py``
holds the rules): set, partial edit, clear, read back, and the coded 422s; the
same audit row as any draft write (transport ``rest``)."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.mcp.scopes import SCOPE_PUBLISH
from app.models.mcp_oauth import McpAuditEvent
from app.models.post import Post
from app.services import api_keys
from tests.factories import make_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import make_asset

pytestmark = pytest.mark.db

YOUTUBE = {
    "title": "Launch day", "privacy_status": "unlisted", "made_for_kids": False,
    "tags": ["launch"], "category_id": "28", "notify_subscribers": False, "has_paid_product_placement": True,
}


@pytest.fixture()
def accounts(db):
    user = make_user(db)
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt")
    x = make_x_connection(db, user, platform_username="me_x")
    return user, yt, x


def _entry(db, post_id, conn) -> dict:
    db.expire_all()
    post = db.get(Post, uuid.UUID(post_id))
    return (post.per_connection_settings or {}).get(str(conn.id)) or {}


async def _call(app, method, path, key, json=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


async def test_rest_sets_clears_and_refuses(fastapi_app, db, fake_redis, accounts):
    user, yt, x = accounts
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    cover = make_asset(db, user, name="cover.png")

    made = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {
        "parts": [{"text": "hi"}], "connection_ids": [str(yt.id)],
        "network_settings": {str(yt.id): {**YOUTUBE, "thumbnail_media_id": str(cover.id)}}})
    assert made.status_code == 201, made.text
    post_id = made.json()["post_id"]
    assert made.json()["draft"]["network_settings"]["thumbnail_media_id"] == str(cover.id)

    patched = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{post_id}", key, {
        "network_settings": {str(yt.id): {"thumbnail_media_id": None, "made_for_kids": True}}})
    assert patched.status_code == 200, patched.text
    entry = _entry(db, post_id, yt)
    assert entry.get("thumbnail_media_id") is None and entry["made_for_kids"] is True
    assert entry["title"] == "Launch day"

    read = await _call(fastapi_app, "GET", f"/api/v1/drafts/{post_id}", key)
    assert read.json()["draft"]["network_settings"]["made_for_kids"] is True

    bad = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{post_id}", key, {
        "network_settings": {str(yt.id): {"privacy_status": "friends"}}})
    assert bad.status_code == 422 and bad.json()["code"] == "network_settings_invalid"
    assert bad.json()["errors"] == [{"field": "privacy_status", "code": "literal_error"}]

    wrong = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{post_id}", key, {
        "network_settings": {str(x.id): {"reply_settings": "following"}}})
    assert wrong.status_code == 422 and wrong.json()["code"] == "invalid_argument"

    other = make_asset(db, make_user(db), name="theirs.png")
    cover_refused = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{post_id}", key, {
        "network_settings": {str(yt.id): {"thumbnail_media_id": str(other.id)}}})
    assert cover_refused.status_code == 422 and cover_refused.json()["code"] == "cover_unavailable"
    assert "GET /api/v1/media-library" in cover_refused.json()["hint"]
    tools = {row.tool for row in db.query(McpAuditEvent).filter(
        McpAuditEvent.user_id == user.id, McpAuditEvent.transport == "rest")}
    assert {"create_draft", "update_draft"} <= tools
