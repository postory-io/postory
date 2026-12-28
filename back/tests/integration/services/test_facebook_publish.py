"""Facebook Page publishing, delete and edit.

Real connector, provider and DB; fake Redis (the send journal); only Graph's
HTTP is stubbed (respx, every unrouted call fails the test). Each case pins
the request Facebook receives, and the retry cases pin that a send whose
answer was lost is looked up, never sent twice.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import HTTPException

from app.services.connectors.facebook_publish import JOURNAL_PREFIX, publish_to_facebook
from app.services.networks import deletion
from app.services.networks.base import PartRequest
from app.services.networks.registry import get_provider
from app.services.post_plan import REPLY_ROOT, effective_delivery_plan
from tests.factories import (
    auth_headers,
    make_connection,
    make_post,
    make_post_media,
    make_scheduled_post,
    make_thread_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.http import mock_http  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

HOST = "graph.facebook.com"
V = "/v25.0"
PAGE = "1000"
SCOPES = "pages_show_list pages_manage_posts pages_manage_engagement pages_read_engagement"
FACEBOOK = get_provider("facebook")


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_redis):  # noqa: F811
    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: f"https://signed.example/{key}")
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)


@pytest.fixture()
def owner(db):
    user = make_user(db, is_admin=True)
    conn = make_connection(
        db, user, platform="facebook", platform_user_id=PAGE, platform_username="Reverie Studio",
        access_token="page-tok", refresh_token="user-tok", granted_scopes=SCOPES,
    )
    db.commit()
    return user, conn


def _route(router, method: str, path: str, json_body=None, *, status: int = 200, side_effect=None, host=HOST):
    route = router.route(method=method, host=host, path=path)
    if side_effect is not None:
        return route.mock(side_effect=side_effect)
    return route.mock(return_value=httpx.Response(status, json=json_body if json_body is not None else {}))


def _body(route, index: int = -1) -> dict:
    return json.loads(route.calls[index].request.content)


def _permalink(router, object_id: str, url: str = "https://www.facebook.com/p/1"):
    return _route(router, "GET", f"{V}/{object_id}", {"permalink_url": url})


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")


def _journal_keys(redis) -> list[str]:
    return [k for k in redis.keys(f"{JOURNAL_PREFIX}*")]


# ─── what each kind of post sends ────────────────────────────────────────────


async def test_text_post_goes_to_the_page_feed(owner, db, mock_http, fake_redis):  # noqa: F811
    user, conn = owner
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", {"id": f"{PAGE}_1"})
    _permalink(mock_http, f"{PAGE}_1")

    result = await publish_to_facebook(db, user.id, "Hello Page", conn.id)

    assert result == {"post_id": f"{PAGE}_1", "permalink": "https://www.facebook.com/p/1"}
    assert _body(feed) == {"message": "Hello Page", "published": True}
    assert feed.calls.last.request.url.params["access_token"] == "page-tok"


async def test_a_link_rides_the_link_param(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", {"id": f"{PAGE}_2"})
    _permalink(mock_http, f"{PAGE}_2")

    await publish_to_facebook(db, user.id, "Read this: https://reverie.example/guide.", conn.id)

    assert _body(feed)["link"] == "https://reverie.example/guide"


async def test_three_photos_upload_unpublished_then_attach_in_order(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    media = [make_post_media(db, post, media_type="image", r2_key=f"k{i}", position=i) for i in range(3)]
    db.commit()
    ids = iter(["ph1", "ph2", "ph3"])
    photos = _route(mock_http, "POST", f"{V}/{PAGE}/photos",
                    side_effect=lambda request: httpx.Response(200, json={"id": next(ids)}))
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", {"id": f"{PAGE}_3"})
    _permalink(mock_http, f"{PAGE}_3")

    await publish_to_facebook(db, user.id, "Three https://x.example", conn.id, media_ids=[m.id for m in media])

    assert [_body(photos, i) for i in range(3)] == [
        {"url": f"https://signed.example/k{i}", "published": False} for i in range(3)
    ]
    body = _body(feed)
    assert body["attached_media"] == [{"media_fbid": "ph1"}, {"media_fbid": "ph2"}, {"media_fbid": "ph3"}]
    assert "link" not in body  # a photo post carries no link card


async def test_one_video_goes_to_page_videos(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    videos = _route(mock_http, "POST", f"{V}/{PAGE}/videos", {"id": "777"})
    _permalink(mock_http, "777", "/reveriestudio/videos/777/")

    result = await publish_to_facebook(db, user.id, "Watch", conn.id, media_ids=[video.id])

    assert _body(videos) == {"file_url": "https://signed.example/v1", "description": "Watch", "published": True}
    assert result == {"post_id": "777", "permalink": "https://www.facebook.com/reveriestudio/videos/777/"}


async def test_a_reel_starts_uploads_and_finishes(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="r1", mime_type="video/mp4")
    db.commit()
    reels = _route(mock_http, "POST", f"{V}/{PAGE}/video_reels",
                   side_effect=[httpx.Response(200, json={"video_id": "888"}), httpx.Response(200, json={"success": True})])
    mock_http.route(method="POST", host="rupload.facebook.com", path="/video-upload/v25.0/888").mock(
        return_value=httpx.Response(200, json={"success": True}))
    _route(mock_http, "GET", f"{V}/888", {"status": {"video_status": "ready", "publishing_phase": {"status": "complete"}}})

    result = await publish_to_facebook(db, user.id, "Reel!", conn.id, media_ids=[video.id], post_type="reel")

    assert result == {"post_id": "888", "permalink": "https://www.facebook.com/reel/888"}
    assert _body(reels, 0) == {"upload_phase": "start"}
    finish = reels.calls[1].request.url.params
    assert (finish["upload_phase"], finish["video_id"], finish["video_state"], finish["description"]) == (
        "finish", "888", "PUBLISHED", "Reel!")
    rupload = [c.request for c in mock_http.calls if c.request.url.host == "rupload.facebook.com"]
    assert rupload[0].headers["file_url"] == "https://signed.example/r1"


async def test_a_reel_not_yet_published_is_retried_never_sent_again(owner, db, mock_http, fake_redis, monkeypatch):  # noqa: F811
    """Success only on ``publishing_phase`` complete; until then a 502 keeps the video id."""
    import app.services.connectors.facebook_publish as fp

    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="r1", mime_type="video/mp4")
    db.commit()
    reels = _route(mock_http, "POST", f"{V}/{PAGE}/video_reels",
                   side_effect=[httpx.Response(200, json={"video_id": "888"}), httpx.Response(200, json={"success": True})])
    rupload = mock_http.route(method="POST", host="rupload.facebook.com", path="/video-upload/v25.0/888").mock(
        return_value=httpx.Response(200, json={"success": True}))
    processing = {"status": {"video_status": "processing", "uploading_phase": {"status": "complete"},
                             "publishing_phase": {"status": "not_started"}}}
    state = _route(mock_http, "GET", f"{V}/888", processing)
    monkeypatch.setattr(fp, "_REEL_POLL_SECONDS", 0)  # the watch ends before Facebook publishes it
    with pytest.raises(HTTPException) as deadline:
        await publish_to_facebook(db, user.id, "Reel!", conn.id, media_ids=[video.id], post_type="reel")
    assert deadline.value.status_code == 502 and len(_journal_keys(fake_redis)) == 1
    monkeypatch.setattr(fp, "_REEL_POLL_SECONDS", 60)

    # The retry: the status read fails — unknown, so still nothing is sent.
    state.side_effect = [httpx.Response(500, json={})]
    with pytest.raises(HTTPException) as unread:
        await publish_to_facebook(db, user.id, "Reel!", conn.id, media_ids=[video.id], post_type="reel")
    assert unread.value.status_code == 502

    # Published by now: returned, never finished twice.
    done = {"status": {"video_status": "ready", "publishing_phase": {"status": "complete"}}}
    state.side_effect = [httpx.Response(200, json=done)]
    result = await publish_to_facebook(db, user.id, "Reel!", conn.id, media_ids=[video.id], post_type="reel")

    assert result == {"post_id": "888", "permalink": "https://www.facebook.com/reel/888"}
    assert reels.call_count == 2 and rupload.call_count == 1  # one start, one finish, one upload


@pytest.mark.parametrize("retry_state,outcome", [
    ({"video_status": "processing", "uploading_phase": {"status": "complete"},
      "processing_phase": {"status": "in_progress"}, "publishing_phase": {"status": "not_started"}}, "published"),
    ({"video_status": "error", "processing_phase": {"status": "error"}}, 422),
])
async def test_a_finished_reel_still_processing_on_its_retry_is_published(
        owner, db, mock_http, fake_redis, monkeypatch, retry_state, outcome):  # noqa: F811
    """R2-004: processing can outlast every retry (two) while Facebook publishes
    the reel after: a retry of a finished reel returns it unless Facebook says error."""
    import app.services.connectors.facebook_publish as fp

    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="r1", mime_type="video/mp4")
    db.commit()
    reels = _route(mock_http, "POST", f"{V}/{PAGE}/video_reels",
                   side_effect=[httpx.Response(200, json={"video_id": "888"}), httpx.Response(200, json={"success": True})])
    mock_http.route(method="POST", host="rupload.facebook.com", path="/video-upload/v25.0/888").mock(
        return_value=httpx.Response(200, json={"success": True}))
    processing = {"video_status": "processing", "uploading_phase": {"status": "complete"},
                  "processing_phase": {"status": "in_progress"}, "publishing_phase": {"status": "not_started"}}
    state = _route(mock_http, "GET", f"{V}/888", {"status": processing})
    monkeypatch.setattr(fp, "_REEL_POLL_SECONDS", 0)
    with pytest.raises(HTTPException) as first:
        await publish_to_facebook(db, user.id, "Reel!", conn.id, media_ids=[video.id], post_type="reel")
    assert first.value.status_code == 502  # the first attempt still waits for complete
    monkeypatch.setattr(fp, "_REEL_POLL_SECONDS", 60)
    state.side_effect = None
    state.return_value = httpx.Response(200, json={"status": retry_state})

    if outcome == "published":
        result = await publish_to_facebook(db, user.id, "Reel!", conn.id, media_ids=[video.id], post_type="reel")
        assert result == {"post_id": "888", "permalink": "https://www.facebook.com/reel/888"}
    else:
        with pytest.raises(HTTPException) as exc:
            await publish_to_facebook(db, user.id, "Reel!", conn.id, media_ids=[video.id], post_type="reel")
        assert exc.value.status_code == outcome
    assert reels.call_count == 2  # one start, one finish: never sent again


async def test_a_later_part_is_a_comment_under_part_one(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    comments = _route(mock_http, "POST", f"{V}/{PAGE}_1/comments", {"id": f"{PAGE}_1_c9"})
    _permalink(mock_http, f"{PAGE}_1_c9")

    result = await FACEBOOK.publish_part(db, PartRequest(
        user_id=user.id, connection_id=conn.id, text="More below", post_id=None, media_ids=[],
        reply_to=f"{PAGE}_1", is_first=False,
    ))

    assert result["post_id"] == f"{PAGE}_1_c9"
    assert _body(comments) == {"message": "More below"}


def test_the_plan_sends_every_later_part_and_the_first_comment_under_part_one(owner, db):
    user, conn = owner
    post = make_thread_post(db, user, parts=["one", "two", "three"], social_connection_id=conn.id)
    post.first_comment = "Link in here"
    db.commit()

    parts = effective_delivery_plan(db, post, conn)

    assert [(p.text, p.kind, p.reply_to) for p in parts] == [
        ("one", "thread", "previous"),
        ("two", "thread", REPLY_ROOT),
        ("three", "thread", REPLY_ROOT),
        ("Link in here", "comment", REPLY_ROOT),
    ]


# ─── a video's cover ────────────────────────────────────────


@pytest.fixture()
def r2_files(monkeypatch):
    """The cover's bytes, read from "R2" by key."""
    files = {"lib/cover.jpg": b"JPEGBYTES", "lib/cover.png": b"PNGBYTES"}
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, fileobj: fileobj.write(files[key]))
    return files


def _library_image(db, user, *, mime="image/jpeg", key="lib/cover.jpg", deleted=False):
    from app.models.media_asset import MediaAsset

    asset = MediaAsset(user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="image",
                       mime_type=mime, file_size=1000, file_name="cover", status="uploaded",
                       deleted_at=datetime.now(timezone.utc) if deleted else None)
    db.add(asset)
    db.commit()
    return asset


def _cover_part(user, conn, post, media, **settings) -> PartRequest:
    return PartRequest(user_id=user.id, connection_id=conn.id, text="Watch", post_id=post.id,
                       media_ids=[m.id for m in media], reply_to=None, is_first=True,
                       settings={"network_settings": settings})


def _thumbnail(route, index: int = -1) -> tuple[str, str, bytes]:
    """``(is_preferred, source's content type, source's bytes)`` of a multipart thumbnail call."""
    request = route.calls[index].request
    content_type = request.headers["content-type"]
    boundary = content_type.split("boundary=")[1].encode()
    parts = {}
    for chunk in request.content.split(b"--" + boundary):
        if b"\r\n\r\n" not in chunk:
            continue
        head, body = chunk.split(b"\r\n\r\n", 1)
        name = head.split(b'name="')[1].split(b'"')[0].decode()
        kind = head.split(b"Content-Type: ")[1].split(b"\r\n")[0].decode() if b"Content-Type: " in head else ""
        parts[name] = (kind, body.rstrip(b"\r\n"))
    assert request.url.params["access_token"] == "page-tok"
    return parts["is_preferred"][1].decode(), parts["source"][0], parts["source"][1]


async def test_a_video_posts_cover_goes_to_its_thumbnails_once_it_is_up(owner, db, mock_http, r2_files):  # noqa: F811
    user, conn = owner
    cover = _library_image(db, user, mime="image/png", key="lib/cover.png")
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    videos = _route(mock_http, "POST", f"{V}/{PAGE}/videos", {"id": "777"})
    _permalink(mock_http, "777", "/reveriestudio/videos/777/")
    thumbs = _route(mock_http, "POST", f"{V}/777/thumbnails", {"success": True})

    result = await FACEBOOK.publish_part(db, _cover_part(user, conn, post, [video], thumbnail_media_id=str(cover.id)))

    assert result["post_id"] == "777"
    assert _body(videos) == {"file_url": "https://signed.example/v1", "description": "Watch", "published": True}
    assert _thumbnail(thumbs) == ("true", "image/png", b"PNGBYTES")
    order = [c.request.url.path for c in mock_http.calls if c.request.method == "POST"]
    assert order == [f"{V}/{PAGE}/videos", f"{V}/777/thumbnails"]


async def test_a_reels_cover_goes_up_between_its_upload_and_its_finish(owner, db, mock_http, r2_files):  # noqa: F811
    user, conn = owner
    cover = _library_image(db, user)
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="r1", mime_type="video/mp4")
    db.commit()
    reels = _route(mock_http, "POST", f"{V}/{PAGE}/video_reels",
                   side_effect=[httpx.Response(200, json={"video_id": "888"}), httpx.Response(200, json={"success": True})])
    mock_http.route(method="POST", host="rupload.facebook.com", path="/video-upload/v25.0/888").mock(
        return_value=httpx.Response(200, json={"success": True}))
    _route(mock_http, "GET", f"{V}/888", {"status": {"video_status": "ready", "publishing_phase": {"status": "complete"}}})
    thumbs = _route(mock_http, "POST", f"{V}/888/thumbnails", {"success": True})

    result = await FACEBOOK.publish_part(db, _cover_part(
        user, conn, post, [video], post_type="reel", thumbnail_media_id=str(cover.id)))

    assert result == {"post_id": "888", "permalink": "https://www.facebook.com/reel/888"}
    assert _thumbnail(thumbs) == ("true", "image/jpeg", b"JPEGBYTES")
    order = [(c.request.url.host, c.request.url.path) for c in mock_http.calls if c.request.method == "POST"]
    assert order == [(HOST, f"{V}/{PAGE}/video_reels"), ("rupload.facebook.com", "/video-upload/v25.0/888"),
                     (HOST, f"{V}/888/thumbnails"), (HOST, f"{V}/{PAGE}/video_reels")]
    assert reels.calls[1].request.url.params["upload_phase"] == "finish"


@pytest.mark.parametrize("refusal", [
    httpx.Response(400, json={"error": {"code": 100, "message": "Invalid parameter"}}),
    httpx.Response(500, json={}),
    httpx.ConnectError("boom"),
])
async def test_a_refused_cover_leaves_the_video_out_without_it(owner, db, mock_http, r2_files, refusal):  # noqa: F811
    user, conn = owner
    cover = _library_image(db, user)
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    videos = _route(mock_http, "POST", f"{V}/{PAGE}/videos", {"id": "777"})
    _permalink(mock_http, "777", "/reveriestudio/videos/777/")
    thumbs = _route(mock_http, "POST", f"{V}/777/thumbnails", side_effect=[refusal])

    result = await FACEBOOK.publish_part(db, _cover_part(user, conn, post, [video], thumbnail_media_id=str(cover.id)))

    assert result["post_id"] == "777" and videos.call_count == 1 and thumbs.call_count == 1


async def test_no_cover_set_sends_the_video_as_before(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    videos = _route(mock_http, "POST", f"{V}/{PAGE}/videos", {"id": "777"})
    _permalink(mock_http, "777")

    await FACEBOOK.publish_part(db, _cover_part(user, conn, post, [video]))

    assert _body(videos) == {"file_url": "https://signed.example/v1", "description": "Watch", "published": True}
    assert [c.request.url.path for c in mock_http.calls if c.request.method == "POST"] == [f"{V}/{PAGE}/videos"]


async def test_a_photo_post_never_sends_a_cover_even_a_deleted_one(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    gone = _library_image(db, user, deleted=True)
    post = make_post(db, user)
    photo = make_post_media(db, post, media_type="image", r2_key="p1")
    db.commit()
    _route(mock_http, "POST", f"{V}/{PAGE}/photos", {"id": "ph1"})
    _route(mock_http, "POST", f"{V}/{PAGE}/feed", {"id": f"{PAGE}_9"})
    _permalink(mock_http, f"{PAGE}_9")

    await FACEBOOK.publish_part(db, _cover_part(user, conn, post, [photo], thumbnail_media_id=str(gone.id)))

    assert not [c for c in mock_http.calls if c.request.url.path.endswith("/thumbnails")]


@pytest.mark.parametrize("post_type", ["post", "reel"])
async def test_a_cover_gone_from_the_library_refuses_before_any_call(owner, db, mock_http, post_type):  # noqa: F811
    from app.services import publish_failure_codes as failure_codes

    user, conn = owner
    gone = _library_image(db, user, deleted=True)
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()

    with pytest.raises(HTTPException) as refused:
        await FACEBOOK.publish_part(db, _cover_part(
            user, conn, post, [video], post_type=post_type, thumbnail_media_id=str(gone.id)))

    assert refused.value.status_code == 400 and "no longer in your media library" in refused.value.detail
    assert failure_codes.carried_code(refused.value) == failure_codes.MEDIA_UNAVAILABLE
    assert len(mock_http.calls) == 0


async def test_a_cover_deleted_after_the_reel_went_up_is_skipped_not_stuck(owner, db, mock_http, fake_redis, monkeypatch, r2_files):  # noqa: F811
    """Past the point of no return a cover that can no longer go never holds the delivery."""
    import app.services.connectors.facebook_publish as fp

    user, conn = owner
    cover = _library_image(db, user)
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="r1", mime_type="video/mp4")
    make_scheduled_post(db, user, post, conn, status="publishing")
    db.commit()
    reels = _route(mock_http, "POST", f"{V}/{PAGE}/video_reels",
                   side_effect=[httpx.Response(200, json={"video_id": "888"}), httpx.Response(500, json={}),
                                httpx.Response(200, json={"success": True})])
    rupload = mock_http.route(method="POST", host="rupload.facebook.com", path="/video-upload/v25.0/888").mock(
        return_value=httpx.Response(200, json={"success": True}))
    thumbs = _route(mock_http, "POST", f"{V}/888/thumbnails", {"success": True})
    part = _cover_part(user, conn, post, [video], post_type="reel", thumbnail_media_id=str(cover.id))
    with pytest.raises(HTTPException):  # the finish fails: the reel waits for its retry
        await FACEBOOK.publish_part(db, part)
    assert thumbs.call_count == 1

    cover.deleted_at = datetime.now(timezone.utc)
    db.commit()
    uploaded = {"video_status": "processing", "uploading_phase": {"status": "complete"},
                "publishing_phase": {"status": "not_started"}}
    done = {"video_status": "ready", "publishing_phase": {"status": "complete"}}
    _route(mock_http, "GET", f"{V}/888", side_effect=[httpx.Response(200, json={"status": uploaded}),
                                                      httpx.Response(200, json={"status": done})])
    monkeypatch.setattr(fp, "_REEL_POLL_SECONDS", 60)
    result = await FACEBOOK.publish_part(db, part)

    assert result == {"post_id": "888", "permalink": "https://www.facebook.com/reel/888"}
    assert reels.call_count == 3 and rupload.call_count == 1 and thumbs.call_count == 1  # one start, no re-upload


# ─── no duplicate on retry ───────────────────────────────────────────────────


def _in_flight(db, user, conn, post=None, **values):
    """The delivery row the publisher holds while it sends (``publishing``)."""
    row = make_scheduled_post(db, user, post or make_post(db, user), conn, status="publishing", **values)
    db.commit()
    return row


async def test_a_retry_after_the_answer_reuses_it_not_posting_again(owner, db, mock_http, fake_redis):  # noqa: F811
    """The worker dies after Facebook answered, before ``chain.record_part``."""
    user, conn = owner
    row = _in_flight(db, user, conn)
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", {"id": f"{PAGE}_1"})
    _permalink(mock_http, f"{PAGE}_1")
    first = await publish_to_facebook(db, user.id, "Hello Page", conn.id, post_id=row.post_id)
    calls = len(mock_http.calls)

    again = await publish_to_facebook(db, user.id, "Hello Page", conn.id, post_id=row.post_id)

    assert again == first == {"post_id": f"{PAGE}_1", "permalink": "https://www.facebook.com/p/1"}
    assert feed.call_count == 1 and len(mock_http.calls) == calls  # no call at all
    assert len(_journal_keys(fake_redis)) == 1

    # A deliberate second publish is a new delivery row: it posts.
    row.status = "published"
    _in_flight(db, user, conn, post=row.post)
    await publish_to_facebook(db, user.id, "Hello Page", conn.id, post_id=row.post_id)
    assert feed.call_count == 2


async def test_a_send_with_no_delivery_row_keeps_nothing(owner, db, mock_http, fake_redis):  # noqa: F811
    user, conn = owner
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", {"id": f"{PAGE}_1"})
    _permalink(mock_http, f"{PAGE}_1")

    await publish_to_facebook(db, user.id, "Hello Page", conn.id)
    assert _journal_keys(fake_redis) == []  # no retry to guard
    await publish_to_facebook(db, user.id, "Hello Page", conn.id)
    assert feed.call_count == 2  # the same text published again posts again


async def test_a_later_part_is_kept_per_part_not_per_text(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    row = _in_flight(db, user, conn, platform_post_id=f"{PAGE}_1", platform_post_ids=[f"{PAGE}_1"],
                     published_part_count=1)
    ids = iter(["c1", "c2"])
    comments = _route(mock_http, "POST", f"{V}/{PAGE}_1/comments",
                      side_effect=lambda request: httpx.Response(200, json={"id": next(ids)}))
    _permalink(mock_http, "c1")
    _permalink(mock_http, "c2")

    part2 = await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")
    again = await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")
    assert part2 == again and comments.call_count == 1  # the retry of part 2 sends nothing

    row.published_part_count = 2  # part 2 recorded: part 3 has the same text
    db.commit()
    part3 = await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")
    assert part3["post_id"] == "c2" and comments.call_count == 2


def _fb_comment(cid: str, text: str, *, by: str = PAGE, ago: float = 0) -> dict:
    at = datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() - ago, timezone.utc)
    return {"id": cid, "message": text, "from": {"id": by}, "created_time": at.strftime("%Y-%m-%dT%H:%M:%S+0000")}


def _comment_pages(rows: list[dict], size: int = 25):
    """``GET /{target}/comments`` over ``rows`` (newest first), cursor paged."""
    def answer(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params.get("after", 0))
        page = {"data": rows[start:start + size]}
        if start + size < len(rows):
            page["paging"] = {"next": str(request.url.copy_merge_params({"after": str(start + size)}))}
        return httpx.Response(200, json=page)
    return answer


def _part_three(db, user, conn):
    """A delivery whose part 2 (``c-two``, text 👇) is recorded; part 3 is next."""
    return _in_flight(db, user, conn, platform_post_id=f"{PAGE}_1", platform_post_ids=[f"{PAGE}_1", "c-two"],
                      published_part_count=2)


async def test_a_lost_comment_never_takes_an_earlier_part_with_the_same_text(owner, db, mock_http):  # noqa: F811
    """R2-001: part 3's send was lost and never landed; part 2's comment with the
    same text is not taken for it — part 3 is sent."""
    user, conn = owner
    _part_three(db, user, conn)
    comments = _route(mock_http, "POST", f"{V}/{PAGE}_1/comments",
                      side_effect=[httpx.ReadTimeout("lost"), httpx.Response(200, json={"id": "c3"})])
    _permalink(mock_http, "c3")
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")
    _route(mock_http, "GET", f"{V}/{PAGE}_1/comments", {"data": [_fb_comment("c-two", "👇")]})

    result = await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")

    assert result["post_id"] == "c3" and comments.call_count == 2


async def test_a_lost_comment_is_found_past_the_first_page_and_never_guessed(owner, db, mock_http):  # noqa: F811
    """R2-002: 30 newer comments push ours to page 2: found there, not resent."""
    user, conn = owner
    _part_three(db, user, conn)
    comments = _route(mock_http, "POST", f"{V}/{PAGE}_1/comments", side_effect=httpx.ReadTimeout("lost"))
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")
    rows = [_fb_comment(f"x{i}", "Nice", by="42") for i in range(30)] + [_fb_comment("c3", "👇")]
    lookup = _route(mock_http, "GET", f"{V}/{PAGE}_1/comments", side_effect=_comment_pages(rows))

    result = await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")
    assert result["post_id"] == "c3" and comments.call_count == 1 and lookup.call_count == 2



async def test_two_unrecorded_matching_comments_are_retried_never_guessed(owner, db, mock_http, fake_redis):  # noqa: F811
    user, conn = owner
    _part_three(db, user, conn)
    comments = _route(mock_http, "POST", f"{V}/{PAGE}_1/comments", side_effect=httpx.ReadTimeout("lost"))
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")
    _route(mock_http, "GET", f"{V}/{PAGE}_1/comments", {"data": [
        _fb_comment("c-dup", "👇"), _fb_comment("c3", "👇"), _fb_comment("c-two", "👇"),
    ]})

    with pytest.raises(HTTPException) as exc:
        await publish_to_facebook(db, user.id, "👇", conn.id, reply_to_id=f"{PAGE}_1")

    assert exc.value.status_code == 502 and comments.call_count == 1
    assert len(_journal_keys(fake_redis)) == 1  # sent_at kept


@pytest.mark.parametrize("failure", [httpx.Response(500, json={"error": {"code": 2}}), httpx.ConnectError("down")])
async def test_a_failed_lookup_is_retried_never_sent_again(owner, db, mock_http, fake_redis, failure):  # noqa: F811
    """A lookup that failed says nothing about the earlier send."""
    user, conn = owner
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", side_effect=httpx.ReadTimeout("lost"))
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "Only once", conn.id)
    lookup = _route(mock_http, "GET", f"{V}/{PAGE}/published_posts", side_effect=[failure])

    with pytest.raises(HTTPException) as exc:
        await publish_to_facebook(db, user.id, "Only once", conn.id)

    assert exc.value.status_code == 502 and lookup.called
    assert feed.call_count == 1 and len(_journal_keys(fake_redis)) == 1  # sent_at kept


async def test_a_lost_answer_is_looked_up_not_sent_again(owner, db, mock_http, fake_redis):  # noqa: F811
    user, conn = owner
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", side_effect=httpx.ReadTimeout("lost"))
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "Only once", conn.id)
    assert len(_journal_keys(fake_redis)) == 1  # the unknown outcome is kept

    lookup = _route(mock_http, "GET", f"{V}/{PAGE}/published_posts", {"data": [
        {"id": f"{PAGE}_other", "message": "Someone else's", "created_time": _now()},
        {"id": f"{PAGE}_5", "message": "Only once", "created_time": _now(), "permalink_url": "https://fb/p5"},
    ]})
    result = await publish_to_facebook(db, user.id, "Only once", conn.id)

    assert result == {"post_id": f"{PAGE}_5", "permalink": "https://fb/p5"}
    assert feed.call_count == 1 and lookup.called
    assert _journal_keys(fake_redis) == []


@pytest.mark.parametrize("ended, sends", [
    ({"status": "failed", "failure_code": "retries_exhausted"}, 1),  # may have gone out: looked up
    ({"status": "failed", "failure_code": "outcome_unconfirmed"}, 2),  # a person checked the account
    ({"status": "published"}, 2),  # a deliberate second post
])
async def test_a_new_delivery_after_a_failed_one_looks_its_send_up(owner, db, mock_http, ended, sends):
    """An agent publishes a failed post again: a NEW delivery row."""
    user, conn = owner
    first = _in_flight(db, user, conn)
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed",
                  side_effect=[httpx.ReadTimeout("lost"), httpx.Response(200, json={"id": f"{PAGE}_9"})])
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "Only once", conn.id, post_id=first.post_id)
    for name, value in ended.items():
        setattr(first, name, value)
    _in_flight(db, user, conn, post=first.post)
    _permalink(mock_http, f"{PAGE}_9")
    _route(mock_http, "GET", f"{V}/{PAGE}/published_posts", {"data": [
        {"id": f"{PAGE}_5", "message": "Only once", "created_time": _now(), "permalink_url": "https://fb/p5"}]})

    result = await publish_to_facebook(db, user.id, "Only once", conn.id, post_id=first.post_id)

    assert feed.call_count == sends and result["post_id"] == f"{PAGE}_{5 if sends == 1 else 9}"


async def test_a_lost_link_post_is_found_though_facebook_dropped_its_url(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    text = "See this https://postory.io"
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", side_effect=httpx.ReadTimeout("lost"))
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, text, conn.id)
    # As Facebook stored it (live 11-21): the trailing link became the card.
    _route(mock_http, "GET", f"{V}/{PAGE}/published_posts", {"data": [
        {"id": f"{PAGE}_8", "message": "See this ", "created_time": _now()},
    ]})

    result = await publish_to_facebook(db, user.id, text, conn.id)

    assert result["post_id"] == f"{PAGE}_8" and feed.call_count == 1


async def test_photos_are_not_uploaded_twice_and_the_post_is_found_by_them(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    media = [make_post_media(db, post, media_type="image", r2_key=f"k{i}", position=i) for i in range(3)]
    db.commit()
    ids = iter(["ph1", "ph2", "ph3"])
    photos = _route(mock_http, "POST", f"{V}/{PAGE}/photos",
                    side_effect=lambda request: httpx.Response(200, json={"id": next(ids)}))
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed", side_effect=httpx.ReadTimeout("lost"))
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "", conn.id, media_ids=[m.id for m in media])

    _route(mock_http, "GET", f"{V}/{PAGE}/published_posts", {"data": [{
        "id": f"{PAGE}_6", "created_time": _now(),
        "attachments": {"data": [{"subattachments": {"data": [{"target": {"id": "ph1"}}, {"target": {"id": "ph2"}}]}}]},
    }]})
    result = await publish_to_facebook(db, user.id, "", conn.id, media_ids=[m.id for m in media])

    assert result["post_id"] == f"{PAGE}_6"
    assert photos.call_count == 3 and feed.call_count == 1


async def test_a_lost_video_still_unlisted_waits_instead_of_posting_twice(owner, db, mock_http, fake_redis, monkeypatch):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    videos = _route(mock_http, "POST", f"{V}/{PAGE}/videos",
                    side_effect=[httpx.ReadTimeout("lost"), httpx.Response(200, json={"id": "778"})])
    _permalink(mock_http, "778", "/reveriestudio/videos/778/")
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "Watch", conn.id, media_ids=[video.id])
    # Facebook lists a Page video only once processed (live 11-21): not there yet.
    _route(mock_http, "GET", f"{V}/{PAGE}/videos", {"data": []})

    with pytest.raises(HTTPException) as early:
        await publish_to_facebook(db, user.id, "Watch", conn.id, media_ids=[video.id])
    assert early.value.status_code == 502  # the publisher retries it later
    assert videos.call_count == 1 and len(_journal_keys(fake_redis)) == 1

    import app.services.connectors.facebook_publish as fp
    sent = fp.time.time()
    monkeypatch.setattr(fp.time, "time", lambda: sent + fp._VIDEO_SETTLE_SECONDS + 1)
    result = await publish_to_facebook(db, user.id, "Watch", conn.id, media_ids=[video.id])

    assert result["post_id"] == "778" and videos.call_count == 2  # still unlisted after the wait: it never landed


async def test_a_lost_send_that_never_landed_is_sent_again(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    feed = _route(mock_http, "POST", f"{V}/{PAGE}/feed",
                  side_effect=[httpx.ReadTimeout("lost"), httpx.Response(200, json={"id": f"{PAGE}_7"})])
    _permalink(mock_http, f"{PAGE}_7")
    with pytest.raises(httpx.ReadTimeout):
        await publish_to_facebook(db, user.id, "Try again", conn.id)
    _route(mock_http, "GET", f"{V}/{PAGE}/published_posts", {"data": []})

    result = await publish_to_facebook(db, user.id, "Try again", conn.id)

    assert result["post_id"] == f"{PAGE}_7" and feed.call_count == 2


# ─── refusals ────────────────────────────────────────────────────────────────


async def test_a_dead_token_marks_the_page_and_asks_for_a_reconnect(owner, db, mock_http, fake_redis):  # noqa: F811
    user, conn = owner
    _route(mock_http, "POST", f"{V}/{PAGE}/feed", {"error": {"code": 190, "message": "expired"}}, status=400)

    with pytest.raises(HTTPException) as exc:
        await publish_to_facebook(db, user.id, "Hi", conn.id)

    assert exc.value.status_code == 401 and exc.value.failure_code == "auth"
    db.refresh(conn)
    assert conn.token_status == "revoked"
    assert _journal_keys(fake_redis) == []  # Facebook answered: nothing to look up
    assert FACEBOOK.capability_state(conn, "edit_published") == "needs_reconnect"


async def test_a_missing_permission_is_named(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    _route(mock_http, "POST", f"{V}/{PAGE}_1/comments", {"error": {"code": 200, "message": "(#200) no"}}, status=403)

    with pytest.raises(HTTPException) as exc:
        await publish_to_facebook(db, user.id, "c", conn.id, reply_to_id=f"{PAGE}_1")

    assert exc.value.status_code == 403 and "pages_manage_engagement" in exc.value.detail
    db.refresh(conn)
    assert conn.token_status == "valid"


async def test_a_temporary_block_is_rate_limited(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    _route(mock_http, "POST", f"{V}/{PAGE}/feed", {"error": {"code": 368, "error_subcode": 1390008}}, status=400)

    with pytest.raises(HTTPException) as exc:
        await publish_to_facebook(db, user.id, "Hi", conn.id)

    assert exc.value.status_code == 429 and exc.value.failure_code == "rate_limited"


def test_a_connection_without_the_scope_must_reconnect_for_comments(owner, db):
    _, conn = owner
    conn.granted_scopes = "pages_show_list pages_manage_posts"
    assert FACEBOOK.capability_state(conn, "first_comment") == "needs_reconnect"
    assert FACEBOOK.capability_state(conn, "delete") == "available"


# ─── delete and edit ─────────────────────────────────────────────────────────


async def test_delete_a_post_and_an_already_gone_one(owner, db, mock_http):  # noqa: F811
    _, conn = owner
    _route(mock_http, "DELETE", f"{V}/{PAGE}_1", {"success": True})
    _route(mock_http, "DELETE", f"{V}/{PAGE}_2", {"error": {"code": 100, "error_subcode": 33}}, status=400)
    _route(mock_http, "DELETE", f"{V}/{PAGE}_3", {"error": {"code": 190}}, status=400)

    assert await FACEBOOK.delete_post(db, conn, f"{PAGE}_1") == deletion.DELETED
    assert await FACEBOOK.delete_post(db, conn, f"{PAGE}_2") == deletion.ALREADY_GONE
    with pytest.raises(deletion.DeleteFailed) as exc:
        await FACEBOOK.delete_post(db, conn, f"{PAGE}_3")
    assert exc.value.code == deletion.AUTH


def _published(db, user, conn, post, pid=f"{PAGE}_1", text="Old text"):
    row = make_scheduled_post(
        db, user, post, conn, status="published", platform_post_ids=[pid], platform_post_id=pid,
        published_part_count=1, published_at=datetime.now(timezone.utc),
        resolved_parts=[{"text": text, "media_ids": []}],
    )
    db.commit()
    return row


def test_editing_a_published_post_updates_facebook_then_postory(owner, client, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user, content="Old text", status="archived", social_connection_id=conn.id)
    row = _published(db, user, conn, post)
    edit = _route(mock_http, "POST", f"{V}/{PAGE}_1", {"success": True})

    listed = client.get(f"/api/posts/{post.id}/platform-deletions", headers=auth_headers(user)).json()
    assert [(d["edit_capability"], d["text"]) for d in listed["deliveries"]] == [("available", "Old text")]

    resp = client.post(f"/api/posts/{post.id}/edit-on-platform",
                       json={"delivery_id": str(row.id), "text": "New text"}, headers=auth_headers(user))

    assert resp.status_code == 200, resp.text
    assert resp.json()["text"] == "New text"
    assert _body(edit) == {"message": "New text"}
    db.refresh(row)
    db.refresh(post)
    assert row.resolved_parts[0]["text"] == "New text"
    assert post.content == "New text"  # the post's only account: its own text follows


def test_an_edit_on_a_shared_post_changes_only_that_account_copy(owner, client, db, mock_http):  # noqa: F811
    user, conn = owner
    x = make_x_connection(db, user)
    post = make_post(db, user, content="Shared", status="archived", social_connection_id=x.id)
    make_scheduled_post(db, user, post, x, status="published", platform_post_ids=["55"], platform_post_id="55",
                        published_part_count=1, published_at=datetime.now(timezone.utc))
    row = _published(db, user, conn, post, text="Shared")
    _route(mock_http, "POST", f"{V}/{PAGE}_1", {"success": True})

    resp = client.post(f"/api/posts/{post.id}/edit-on-platform",
                       json={"delivery_id": str(row.id), "text": "Only on Facebook"}, headers=auth_headers(user))

    assert resp.status_code == 200, resp.text
    db.refresh(post)
    assert post.content == "Shared"
    assert post.per_connection_settings[str(conn.id)]["parts_override"] == ["Only on Facebook"]


def test_a_network_without_edit_is_refused_with_its_code(owner, client, db, mock_http):  # noqa: F811
    user, _ = owner
    x = make_x_connection(db, user)
    post = make_post(db, user, content="X post", status="archived", social_connection_id=x.id)
    row = make_scheduled_post(db, user, post, x, status="published", platform_post_ids=["55"], platform_post_id="55",
                              published_part_count=1, published_at=datetime.now(timezone.utc))
    db.commit()

    resp = client.post(f"/api/posts/{post.id}/edit-on-platform",
                       json={"delivery_id": str(row.id), "text": "New"}, headers=auth_headers(user))

    assert resp.status_code == 422
    assert resp.json()["code"] == "capability_unsupported"


def test_a_user_who_lost_preview_access_is_offered_no_edit_or_delete(owner, client, db, mock_http, meta_preview):  # noqa: F811
    """The GET said ``available`` to a demoted reviewer whose POST is refused 403 (Facebook put back in
    preview: public since 2026-12-11)."""
    user, conn = owner
    post = make_post(db, user, content="Old text", status="archived", social_connection_id=conn.id)
    _published(db, user, conn, post)
    user.is_admin = False
    user.is_app_reviewer = False
    db.commit()

    listed = client.get(f"/api/posts/{post.id}/platform-deletions", headers=auth_headers(user)).json()

    assert [(d["capability"], d["edit_capability"]) for d in listed["deliveries"]] == [
        ("not_available_yet", "not_available_yet"),
    ]
