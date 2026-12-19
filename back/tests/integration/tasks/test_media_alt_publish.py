"""An attachment's alt text reaches each network.

The real ``delivery.publish_part`` → provider → connector path on a real DB;
only the networks' HTTP (respx, the PDS transport), token freshness, the R2
presign and sleeps are faked. Each test reads what crossed the wire.
"""

from __future__ import annotations

import asyncio
import io
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.services.publish.delivery import publish_part
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_post_media,
    make_threads_connection,
    make_x_connection,
)

pytestmark = pytest.mark.integration

DL_PREFIX = "https://r2.test/dl/"
X_UPLOAD = "https://api.x.com/2/media/upload"
THREADS = "https://graph.threads.net/v1.0"


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (4, 3), "red").save(out, format="PNG")
    return out.getvalue()


@pytest.fixture()
def presigned(mock_http, monkeypatch):
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key, *a, **k: f"{DL_PREFIX}{key}",
    )
    mock_http.get(url__startswith=DL_PREFIX).mock(return_value=httpx.Response(200, content=_png()))


async def _send(db, conn, post, media_ids):
    return await publish_part(
        db, platform=conn.platform, user_id=conn.user_id, connection_id=conn.id,
        text="with a picture", post_id=post.id, media_ids=media_ids, reply_to=None, is_first=True,
        finish_prepare=db.commit,
    )


async def test_x_sets_alt_on_each_image_before_the_tweet(db, user, mock_http, presigned):
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id)
    described = make_post_media(db, post, position=0, alt_text="A red square", mime_type="image/png")
    bare = make_post_media(db, post, position=1, mime_type="image/png")
    db.commit()
    ids = iter(["M1", "M2"])
    mock_http.post(f"{X_UPLOAD}/initialize").mock(
        side_effect=lambda r: httpx.Response(200, json={"data": {"id": next(ids)}}),
    )
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/append").mock(return_value=httpx.Response(200))
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/finalize").mock(return_value=httpx.Response(200, json={"data": {}}))
    metadata = mock_http.post("https://api.x.com/2/media/metadata").mock(return_value=httpx.Response(200, json={}))
    tweets = mock_http.post("https://api.x.com/2/tweets").mock(
        return_value=httpx.Response(201, json={"data": {"id": "tw1"}}),
    )

    await _send(db, conn, post, [described.id, bare.id])

    assert [json.loads(c.request.content) for c in metadata.calls] == [
        {"id": "M1", "metadata": {"alt_text": {"text": "A red square"}}},
    ]
    assert json.loads(tweets.calls[0].request.content)["media"] == {"media_ids": ["M1", "M2"]}


async def test_x_alt_refusal_still_posts(db, user, mock_http, presigned):
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id)
    media = make_post_media(db, post, alt_text="Described", mime_type="image/png")
    db.commit()
    mock_http.post(f"{X_UPLOAD}/initialize").mock(return_value=httpx.Response(200, json={"data": {"id": "M1"}}))
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/append").mock(return_value=httpx.Response(200))
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/finalize").mock(return_value=httpx.Response(200, json={"data": {}}))
    mock_http.post("https://api.x.com/2/media/metadata").mock(return_value=httpx.Response(400, json={}))
    tweets = mock_http.post("https://api.x.com/2/tweets").mock(
        return_value=httpx.Response(201, json={"data": {"id": "tw1"}}),
    )

    await _send(db, conn, post, [media.id])

    assert tweets.call_count == 1


async def test_threads_sends_alt_text_on_single_and_carousel_items(db, user, mock_http, presigned, monkeypatch):
    async def _fresh(connection, db, **kwargs):
        return True

    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _fresh)
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    conn = make_threads_connection(db, user, platform_user_id="777")
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id)
    single = make_post_media(db, post, alt_text="Only image", mime_type="image/png")
    db.commit()
    created = mock_http.post(f"{THREADS}/777/threads").mock(return_value=httpx.Response(200, json={"id": "c1"}))
    mock_http.get(url__startswith=f"{THREADS}/c1").mock(return_value=httpx.Response(200, json={"status": "FINISHED"}))
    mock_http.post(f"{THREADS}/777/threads_publish").mock(return_value=httpx.Response(200, json={"id": "t1"}))
    mock_http.get(url__startswith=f"{THREADS}/t1").mock(return_value=httpx.Response(200, json={"permalink": "p"}))

    await _send(db, conn, post, [single.id])
    form = {k: v[0] for k, v in parse_qs(created.calls[0].request.content.decode()).items()}
    assert form["media_type"] == "IMAGE" and form["alt_text"] == "Only image"

    second = make_post_media(db, post, position=1, mime_type="image/png")
    db.commit()
    created.calls.reset()
    await _send(db, conn, post, [single.id, second.id])
    forms = [{k: v[0] for k, v in parse_qs(c.request.content.decode()).items()} for c in created.calls]
    items = [f for f in forms if f.get("is_carousel_item") == "true"]
    assert [f.get("alt_text") for f in items] == ["Only image", None]


async def test_bluesky_puts_alt_on_each_image(db, user, presigned, monkeypatch):
    from app.services.bluesky import publish_auth

    records: list[dict] = []

    async def _fresh(connection, db, **kwargs):
        return True

    async def _no_facets(text):
        return []

    async def _blob(connection, session, data, mime, **kwargs):
        return {"$type": "blob", "ref": {"$link": "b"}, "mimeType": mime, "size": len(data)}

    def pds(method, url, session_user, *, body=None, params=None):
        records.append(body)
        return httpx.Response(200, json={"uri": "at://did:plc:a/app.bsky.feed.post/1", "cid": "c"}), "n"

    monkeypatch.setattr("app.services.token_refresh.ensure_bluesky_token_fresh", _fresh)
    monkeypatch.setattr("app.services.bluesky.facets.build_facets", _no_facets)
    monkeypatch.setattr("app.services.bluesky.oauth.pds_authed_req", pds)
    monkeypatch.setattr(publish_auth, "upload_blob", _blob)
    conn = make_bluesky_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id)
    described = make_post_media(db, post, position=0, alt_text="A tiny red square", mime_type="image/png")
    bare = make_post_media(db, post, position=1, mime_type="image/png")
    db.commit()

    await _send(db, conn, post, [described.id, bare.id])

    images = records[-1]["record"]["embed"]["images"]
    assert [i["alt"] for i in images] == ["A tiny red square", ""]


# --------------------------------------------------------------------------- #
# A confirmed delivery sends the alt text the user approved
# --------------------------------------------------------------------------- #
async def test_x_sends_the_frozen_alt_text_not_the_live_one(db, user, mock_http, presigned):
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id)
    edited = make_post_media(db, post, position=0, alt_text="edited after the approval", mime_type="image/png")
    added = make_post_media(db, post, position=1, alt_text="added after the approval", mime_type="image/png")
    db.commit()
    ids = iter(["M1", "M2"])
    mock_http.post(f"{X_UPLOAD}/initialize").mock(
        side_effect=lambda r: httpx.Response(200, json={"data": {"id": next(ids)}}),
    )
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/append").mock(return_value=httpx.Response(200))
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/finalize").mock(return_value=httpx.Response(200, json={"data": {}}))
    metadata = mock_http.post("https://api.x.com/2/media/metadata").mock(return_value=httpx.Response(200, json={}))
    mock_http.post("https://api.x.com/2/tweets").mock(return_value=httpx.Response(201, json={"data": {"id": "tw1"}}))

    await publish_part(
        db, platform="x", user_id=conn.user_id, connection_id=conn.id, text="with a picture",
        post_id=post.id, media_ids=[edited.id, added.id], reply_to=None, is_first=True,
        finish_prepare=db.commit, alt_texts={str(edited.id): "the approved alt", str(added.id): None},
    )

    assert [json.loads(c.request.content) for c in metadata.calls] == [
        {"id": "M1", "metadata": {"alt_text": {"text": "the approved alt"}}},
    ]


async def test_bluesky_sends_the_frozen_alt_text_not_the_live_one(db, user, presigned, monkeypatch):
    from app.services.bluesky import publish_auth

    records: list[dict] = []

    async def _fresh(connection, db, **kwargs):
        return True

    async def _no_facets(text):
        return []

    async def _blob(connection, session, data, mime, **kwargs):
        return {"$type": "blob", "ref": {"$link": "b"}, "mimeType": mime, "size": len(data)}

    def pds(method, url, session_user, *, body=None, params=None):
        records.append(body)
        return httpx.Response(200, json={"uri": "at://did:plc:a/app.bsky.feed.post/1", "cid": "c"}), "n"

    monkeypatch.setattr("app.services.token_refresh.ensure_bluesky_token_fresh", _fresh)
    monkeypatch.setattr("app.services.bluesky.facets.build_facets", _no_facets)
    monkeypatch.setattr("app.services.bluesky.oauth.pds_authed_req", pds)
    monkeypatch.setattr(publish_auth, "upload_blob", _blob)
    conn = make_bluesky_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id)
    media = make_post_media(db, post, alt_text="edited after the approval", mime_type="image/png")
    db.commit()

    await publish_part(
        db, platform="bluesky", user_id=conn.user_id, connection_id=conn.id, text="with a picture",
        post_id=post.id, media_ids=[media.id], reply_to=None, is_first=True,
        finish_prepare=db.commit, alt_texts={str(media.id): "the approved alt"},
    )

    assert [i["alt"] for i in records[-1]["record"]["embed"]["images"]] == ["the approved alt"]
