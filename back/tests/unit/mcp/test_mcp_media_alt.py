"""Alt text and the media library through MCP and /api/v1.

``attach_media_from_url`` and the API's presign take ``alt_text``; the new
``update_media_alt`` tool (and ``PATCH /api/v1/drafts/{id}/media/{id}``) sets
or clears it; every finished attach puts a copy in the user's library. R2 is
the ``store`` dict, the download is faked.
"""

from __future__ import annotations

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services import api_keys
from tests.factories import make_post, make_post_media, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import (  # noqa: F401  (fixture imports)
    IMAGE_URL,
    encoded,
    error,
    rows,
    solo,
    store,
)

pytestmark = pytest.mark.db


@pytest.fixture()
def fetched(monkeypatch):
    from app.mcp.media_bodies import Fetched

    result = Fetched(data=encoded("PNG"), mime="image/png", ext="png", width=8, height=8)
    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", lambda url, **kw: result)
    return result


async def test_attach_with_alt_stores_it_and_files_a_library_copy(db, fake_redis, solo, store, fetched):
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)

    body = await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL, alt_text=" A cat on a mat ")

    assert body["media"]["alt_text"] == "A cat on a mat"
    db.expire_all()
    (row,) = rows(db, post)
    assert row.alt_text == "A cat on a mat"
    asset = db.get(MediaAsset, row.asset_id)
    assert asset.alt_text == "A cat on a mat" and asset.user_id == user.id
    assert list(store["library"]) == [asset.r2_key]
    assert list(store["objects"]) == [row.r2_key]


async def test_update_media_alt_sets_and_clears(db, fake_redis, solo, store):
    from app.mcp.tools_media import update_media_alt

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    media = make_post_media(db, post)

    body = await update_media_alt(post_id=str(post.id), media_id=str(media.id), alt_text="Sunset over hills")
    assert body["media"] == {"id": str(media.id), "alt_text": "Sunset over hills"}
    db.expire_all()
    assert db.get(PostMedia, media.id).alt_text == "Sunset over hills"

    cleared = await update_media_alt(post_id=str(post.id), media_id=str(media.id), alt_text="")
    assert cleared["media"]["alt_text"] is None


async def test_update_media_alt_refuses_another_post_and_a_scheduled_one(db, fake_redis, solo, store):
    from app.mcp.tools_media import update_media_alt

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    other = make_post(db, user, social_connection_id=connection.id)
    media = make_post_media(db, post)
    with pytest.raises(ToolError) as mismatched:
        await update_media_alt(post_id=str(other.id), media_id=str(media.id), alt_text="x")
    assert error(mismatched)["code"] == "not_found"

    scheduled = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    queued = make_post_media(db, scheduled)
    with pytest.raises(ToolError):
        await update_media_alt(post_id=str(scheduled.id), media_id=str(queued.id), alt_text="x")
    db.expire_all()
    assert db.get(PostMedia, queued.id).alt_text is None


async def test_update_media_alt_never_reaches_another_users_media(db, fake_redis, solo, store):
    from app.mcp.tools_media import update_media_alt

    stranger = make_user(db)
    theirs = make_post(db, stranger)
    media = make_post_media(db, theirs)
    with pytest.raises(ToolError) as refused:
        await update_media_alt(post_id=str(theirs.id), media_id=str(media.id), alt_text="x")
    assert error(refused)["code"] == "not_found"


async def _call(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


async def test_v1_presign_with_alt_then_attach_and_patch(fastapi_app, db, fake_redis, store, monkeypatch):
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_upload_url",
        lambda key, content_type, expires_in=3600: f"https://r2.invalid/{key}",
    )
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="uploader", scopes=[])
    post = make_post(db, user, content="with a picture")

    started = await _call(fastapi_app, "POST", "/api/v1/media", key, {
        "post_id": str(post.id), "file_name": "cat.png", "mime_type": "image/png", "file_size": 2048,
        "alt_text": "A grey cat",
    })
    assert started.status_code == 201, started.text
    media_id = started.json()["media_id"]
    store["objects"][db.get(PostMedia, media_id).r2_key] = 1500
    attached = await _call(fastapi_app, "POST", f"/api/v1/media/{media_id}/attach", key)
    assert attached.status_code == 200, attached.text
    assert attached.json()["media"]["alt_text"] == "A grey cat"
    db.expire_all()
    row = db.get(PostMedia, media_id)
    assert db.get(MediaAsset, row.asset_id).alt_text == "A grey cat"

    patched = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{post.id}/media/{media_id}", key,
                          {"alt_text": "A grey cat asleep"})
    assert patched.status_code == 200, patched.text
    db.expire_all()
    assert db.get(PostMedia, media_id).alt_text == "A grey cat asleep"

    too_long = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{post.id}/media/{media_id}", key,
                           {"alt_text": "a" * 1001})
    assert too_long.status_code == 422
