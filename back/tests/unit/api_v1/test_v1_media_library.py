"""``/api/v1`` media library: ``GET /media-library``,
``POST /drafts/{post_id}/media/from-library`` and ``POST /media-library`` run
the MCP tools' operations; refusals are problem+json. R2 is a dict (``store``)."""

from __future__ import annotations

import httpx
import pytest

from app.models.mcp_oauth import McpAuditEvent, McpOAuthGrant
from app.models.post_media import PostMedia
from app.plans import get_plan
from app.services import api_keys
from tests.factories import make_post, make_post_media, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import make_asset, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


async def _call(app, method: str, path: str, key: str, json=None, params=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(
            method, path, headers={"Authorization": f"Bearer {key}"}, json=json, params=params,
        )


@pytest.fixture()
def keyed(db):
    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="library", scopes=[])
    return user, connection, key


async def test_list_attach_and_save_over_rest(fastapi_app, db, fake_redis, store, keyed):
    user, connection, key = keyed
    asset = make_asset(db, user, store, name="cat.png", alt="A cat")
    post = make_post(db, user, social_connection_id=connection.id)

    listed = await _call(fastapi_app, "GET", "/api/v1/media-library", key, params={"q": "cat", "limit": 5})
    assert listed.status_code == 200, listed.text
    page = listed.json()
    assert [i["id"] for i in page["items"]] == [str(asset.id)]
    assert page["total"] == 1 and page["usage"]["files"] == 1 and page["has_more"] is False

    attached = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post.id}/media/from-library", key,
                           {"asset_id": str(asset.id)})
    assert attached.status_code == 200, attached.text
    media = attached.json()["media"]
    assert media["alt_text"] == "A cat" and media["part"] == 1
    again = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post.id}/media/from-library", key,
                        {"asset_id": str(asset.id)})
    assert again.json()["media"]["duplicate"] is True

    video = make_post_media(db, post, media_type="video", file_size=3_000_000)
    store["objects"][video.r2_key] = video.file_size
    saved = await _call(fastapi_app, "POST", "/api/v1/media-library", key, {"media_id": str(video.id)})
    assert saved.status_code == 200, saved.text
    assert saved.json()["asset"]["type"] == "video" and saved.json()["duplicate"] is False
    assert saved.json()["usage"]["files"] == 2

    db.expire_all()
    tools = {e.tool for e in db.query(McpAuditEvent).filter(McpAuditEvent.user_id == user.id)}
    assert {"list_media_library", "attach_media_from_library", "save_media_to_library"} <= tools


async def test_rest_list_takes_the_filters_and_sort(fastapi_app, db, fake_redis, store, keyed):
    """The same filters and sorts as the MCP tool; list
    params repeat; another user's account is 404, a wrong value 422."""
    from tests.factories.connections import make_bluesky_connection

    user, connection, key = keyed
    bsky = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    unused = make_asset(db, user, store, name="b-unused.png", size=300, age_s=30, source="upload")
    ai = make_asset(db, user, store, name="c-ai.png", size=100, age_s=20, source="ai")
    clip = make_asset(db, user, store, name="a-clip.mp4", media_type="video", size=900, age_s=10, source="post")
    make_post_media(db, make_post(db, user, social_connection_id=connection.id), asset_id=ai.id)
    make_post_media(db, make_post(db, user, social_connection_id=bsky.id, status="archived"), asset_id=clip.id)

    async def listed(params):
        response = await _call(fastapi_app, "GET", "/api/v1/media-library", key, params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        return [i["file_name"] for i in page["items"]], page

    names, page = await listed({"used_in": "unused"})
    assert names == ["b-unused.png"] and page["total"] == 1 and page["items"][0]["source"] == "upload"
    assert (await listed({"source": "ai", "type": "image"}))[0] == ["c-ai.png"]
    assert (await listed([("used_in", "draft"), ("used_in", "published")]))[0] == ["a-clip.mp4", "c-ai.png"]
    assert (await listed({"connection_ids": str(bsky.id)}))[0] == ["a-clip.mp4"]
    assert (await listed({"sort": "largest"}))[0] == ["a-clip.mp4", "b-unused.png", "c-ai.png"]
    names, page = await listed([("connection_ids", str(connection.id)), ("connection_ids", str(bsky.id)),
                                ("sort", "name"), ("limit", "1")])
    assert names == ["a-clip.mp4"] and page["total"] == 2 and page["has_more"] is True
    following = await _call(fastapi_app, "GET", "/api/v1/media-library", key, params=[
        ("connection_ids", str(bsky.id)), ("connection_ids", str(connection.id)), ("sort", "name"),
        ("cursor", page["next_cursor"]),
    ])
    assert [i["file_name"] for i in following.json()["items"]] == ["c-ai.png"]
    moved = await _call(fastapi_app, "GET", "/api/v1/media-library", key,
                        params={"sort": "largest", "cursor": page["next_cursor"]})
    assert moved.status_code == 422 and moved.json()["code"] == "bad_cursor"

    theirs = make_x_connection(db, make_user(db), platform_user_id="2", platform_username="them")
    foreign = await _call(fastapi_app, "GET", "/api/v1/media-library", key, params={"connection_ids": str(theirs.id)})
    assert foreign.status_code == 404 and foreign.json()["code"] == "not_found"
    for wrong in ({"sort": "biggest"}, {"used_in": "nowhere"}, {"source": "camera"}, {"type": "gif"}):
        refused = await _call(fastapi_app, "GET", "/api/v1/media-library", key, params=wrong)
        assert refused.status_code == 422, (wrong, refused.text)
        assert refused.headers["content-type"].startswith("application/problem+json")
    assert unused.id


async def test_rest_from_library_takes_an_attachments_place(fastapi_app, db, fake_redis, store, keyed):
    """``replace_media_id``; a wrong one is ``404 media_not_found`` with the draft's route as its hint."""
    user, connection, key = keyed
    post = make_post(db, user, social_connection_id=connection.id)
    path = f"/api/v1/drafts/{post.id}/media/from-library"
    old, new = (make_asset(db, user, store, name=f"{n}.png") for n in ("a", "b"))
    first = (await _call(fastapi_app, "POST", path, key, {"asset_id": str(old.id)})).json()["media"]
    swapped = await _call(fastapi_app, "POST", path, key, {"asset_id": str(new.id), "replace_media_id": first["id"]})
    assert swapped.status_code == 200 and swapped.json()["media"]["replaced"] is True
    assert swapped.json()["draft"]["parts"][0]["media_ids"] == [swapped.json()["media"]["id"]]
    wrong = await _call(fastapi_app, "POST", path, key, {"asset_id": str(old.id), "replace_media_id": first["id"]})
    assert wrong.status_code == 404 and wrong.json()["code"] == "media_not_found"
    assert "GET /api/v1/drafts/{post_id}" in wrong.json()["hint"]


async def test_rest_refusals_are_problems(fastapi_app, db, fake_redis, store, keyed):
    user, connection, key = keyed
    post = make_post(db, user, social_connection_id=connection.id)
    theirs = make_asset(db, make_user(db), store)

    missing = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post.id}/media/from-library", key,
                          {"asset_id": str(theirs.id)})
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")
    body = missing.json()
    # The hint names the route, never the MCP tool.
    assert body["code"] == "media_not_found" and "GET /api/v1/media-library" in body["hint"]

    mine = make_asset(db, user, store)
    out_of_range = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post.id}/media/from-library", key,
                               {"asset_id": str(mine.id), "part": 4})
    assert out_of_range.status_code == 422 and out_of_range.json()["code"] == "part_out_of_range"

    bad = await _call(fastapi_app, "GET", "/api/v1/media-library", key, params={"cursor": "forged"})
    assert bad.status_code == 422 and bad.json()["code"] == "bad_cursor"

    unknown = await _call(fastapi_app, "POST", "/api/v1/media-library", key,
                          {"media_id": str(make_post_media(db, make_post(db, make_user(db))).id)})
    assert unknown.status_code == 404 and "GET /api/v1/drafts/" in unknown.json()["hint"]


async def test_a_read_only_key_lists_but_cannot_attach_or_save(fastapi_app, db, fake_redis, store, keyed):
    user, connection, key = keyed
    db.query(McpOAuthGrant).filter(McpOAuthGrant.user_id == user.id).update(
        {McpOAuthGrant.scopes: ["postory:read"]}, synchronize_session=False,
    )
    db.flush()
    asset = make_asset(db, user, store)
    post = make_post(db, user, social_connection_id=connection.id)
    media = make_post_media(db, post)

    assert (await _call(fastapi_app, "GET", "/api/v1/media-library", key)).status_code == 200
    refused = [
        await _call(fastapi_app, "POST", f"/api/v1/drafts/{post.id}/media/from-library", key,
                    {"asset_id": str(asset.id)}),
        await _call(fastapi_app, "POST", "/api/v1/media-library", key, {"media_id": str(media.id)}),
    ]
    assert [r.status_code for r in refused] == [403, 403]
    db.expire_all()
    assert db.query(PostMedia).filter(PostMedia.post_id == post.id).count() == 1
