"""Instagram publishing: each post type on both hosts, the
container memory that keeps a retry from posting twice, comments as parts,
PNG to JPEG at delivery, the feed-photo shape refused, and delete per way in.

Boundary: the real provider, connector and DB. Graph is a stateful fake on
respx (containers move IN_PROGRESS → FINISHED → PUBLISHED), R2 is patched,
Redis is fakeredis, sleeps are instant.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi import HTTPException

from app.services.connectors import instagram_publish
from app.services.networks import deletion
from app.services.networks.instagram import PROVIDER as INSTAGRAM
from app.services.publish.delivery import publish_part
from tests.factories import make_connection, make_post, make_post_media, make_user
from tests.factories.scheduling import make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401

IG_ID = "17841400000000001"
FB_SCOPES = "instagram_basic instagram_content_publish instagram_manage_comments instagram_manage_contents"
IG_SCOPES = "instagram_business_basic instagram_business_content_publish instagram_business_manage_comments"


class FakeGraph:
    """Instagram's Graph on one host: containers, media_publish, media, comments, delete."""

    def __init__(self, router, host: str):
        self.host = host
        self.containers: dict[str, dict] = {}
        self.media: list[dict] = []
        self.calls: list[tuple[str, str, dict]] = []
        self.processing_reads = 0  # status reads a new container answers IN_PROGRESS
        self.publish_then_timeout = False
        self.container_error: str | None = None
        self.create_error: dict | None = None
        self.comments: dict[str, list[dict]] = {}  # target id -> its comments
        self.comment_then_timeout = False  # the comment is made, its answer lost
        self.comment_read_status = 200
        self.media_read_status = 200
        self._n = 0
        router.route(host=host).mock(side_effect=self.handle)

    def _id(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}{self._n}"

    def creates(self) -> list[dict]:
        return [body for method, path, body in self.calls if method == "POST" and path.endswith(f"/{IG_ID}/media")]

    def publishes(self) -> int:
        return sum(1 for method, path, _ in self.calls if method == "POST" and path.endswith("/media_publish"))

    def comment_posts(self) -> int:
        return sum(1 for method, path, _ in self.calls if method == "POST" and path.endswith(("/comments", "/replies")))

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = {k: v[0] for k, v in parse_qs(request.content.decode()).items()} if request.content else {}
        self.calls.append((request.method, path, body))
        tail = path.split("/")[-1]
        if request.method == "POST" and tail == "media":
            if self.create_error:
                return httpx.Response(400, json={"error": self.create_error})
            cid = self._id("c")
            self.containers[cid] = {"fields": body, "status": "IN_PROGRESS", "reads": self.processing_reads}
            return httpx.Response(200, json={"id": cid})
        if request.method == "POST" and tail == "media_publish":
            box = self.containers[body["creation_id"]]
            if box["status"] != "FINISHED":
                return httpx.Response(400, json={"error": {"code": 9007, "error_subcode": 2207027}})
            mid = self._id("m")
            box["status"] = "PUBLISHED"
            self.media.insert(0, _media(mid, box["fields"]))
            if self.publish_then_timeout:
                self.publish_then_timeout = False
                raise httpx.ReadTimeout("lost answer", request=request)
            return httpx.Response(200, json={"id": mid})
        if request.method == "POST" and tail in ("comments", "replies"):
            cid = self._id("cm")
            self.comments.setdefault(path.split("/")[-2], []).insert(0, {
                "id": cid, "text": body.get("message"), "timestamp": _stamp(), "username": "janet",
                "from": {"id": IG_ID, "username": "janet"},
            })
            if self.comment_then_timeout:
                self.comment_then_timeout = False
                raise httpx.ReadTimeout("lost answer", request=request)
            return httpx.Response(200, json={"id": cid})
        if request.method == "GET" and tail in ("comments", "replies"):
            if self.comment_read_status != 200:
                return httpx.Response(self.comment_read_status, json={"error": {"code": 2}})
            rows = self.comments.get(path.split("/")[-2], [])  # newest first, cursor paged
            size, start = int(request.url.params.get("limit", 25)), int(request.url.params.get("after", 0))
            page = {"data": rows[start:start + size]}
            if start + size < len(rows):
                page["paging"] = {"next": str(request.url.copy_merge_params({"after": str(start + size)}))}
            return httpx.Response(200, json=page)
        if request.method == "GET" and tail in ("media", "stories"):
            rows = [m for m in self.media if m["story"] == (tail == "stories")]
            if self.media_read_status != 200:
                return httpx.Response(self.media_read_status, json={"error": {"code": 2}})
            fields = request.url.params.get("fields", "").split(",")  # newest first, cursor paged
            size, start = int(request.url.params.get("limit", 25)), int(request.url.params.get("after", 0))
            page = {"data": [
                {k: v for k, v in m.items() if k in fields and not (k == "caption" and m["story"])}
                for m in rows[start:start + size]
            ]}
            if start + size < len(rows):
                page["paging"] = {"next": str(request.url.copy_merge_params({"after": str(start + size)}))}
            return httpx.Response(200, json=page)
        if request.method == "GET" and tail in self.containers:
            box = self.containers[tail]
            if box["status"] == "IN_PROGRESS":
                if box["reads"] > 0:
                    box["reads"] -= 1
                else:
                    box["status"] = "ERROR" if self.container_error else "FINISHED"
            return httpx.Response(200, json={"status_code": box["status"], "status": self.container_error or box["status"]})
        if request.method == "GET":
            return httpx.Response(200, json={"permalink": f"https://www.instagram.com/p/{tail}/"})
        if request.method == "DELETE":
            return httpx.Response(200, json={"success": True, "deleted_id": tail})
        return httpx.Response(404, json={"error": {"code": 100}})


def _stamp(ago: float = 0) -> str:
    return datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() - ago, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S+0000")


def _media(mid: str, fields: dict, *, caption=None, ago: float = 0) -> dict:
    """One listed media, as the edge reads it, from its container's fields."""
    kind = fields.get("media_type")
    video = "video_url" in fields
    return {
        "id": mid, "timestamp": _stamp(ago), "caption": fields.get("caption", caption),
        "story": kind == "STORIES",
        "media_type": "CAROUSEL_ALBUM" if kind == "CAROUSEL" else "VIDEO" if video else "IMAGE",
        "media_product_type": {"STORIES": "STORY", "REELS": "REELS"}.get(kind, "FEED"),
    }


def _png(size=(1080, 1080)) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGBA", size, (10, 20, 30, 128)).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_redis):  # noqa: F811
    async def _fresh(connection, db, **kwargs):
        return True

    async def _no_sleep(*a, **k):
        pass

    store: dict[str, bytes] = {"png": _png()}

    def _delete(keys):
        for key in keys:
            store.pop(key, None)
        return []

    monkeypatch.setattr("app.services.token_refresh_instagram.ensure_instagram_token_fresh", _fresh)
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: f"https://signed.example/{key}")
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, fileobj: fileobj.write(store["png"]))
    monkeypatch.setattr("app.services.r2_storage.upload_bytes", lambda key, data, ct: store.__setitem__(key, data))
    monkeypatch.setattr("app.services.r2_storage.delete_objects", _delete)
    monkeypatch.setattr("app.services.media_image_size.stored_image_size", lambda key, size: None)
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    return store


def _ig(db, user, variant="facebook_login", scopes=None, pid=IG_ID):
    meta = {"auth_variant": variant}
    if variant == "facebook_login":
        meta["page_id"] = "page-1"
    return make_connection(
        db, user, platform="instagram", platform_user_id=pid, platform_username="janet",
        platform_auth_meta=json.dumps(meta), auth_version="oauth2",
        granted_scopes=scopes if scopes is not None else (FB_SCOPES if variant == "facebook_login" else IG_SCOPES),
        token_expires_at=None,
    )


@pytest.fixture()
def owner(db):
    return make_user(db, plan="pro", is_admin=True)


def _settings(conn, **values):
    return {str(conn.id): values}


async def _send(db, user, conn, post, media, *, text="Caption #one", is_first=True, reply_to=None):
    return await publish_part(
        db, platform="instagram", user_id=user.id, connection_id=conn.id, text=text,
        post_id=post.id, media_ids=[m.id for m in media] if media is not None else None,
        reply_to=reply_to, is_first=is_first,
    )


# ─── each post type, both hosts ──────────────────────────────────────────────


@pytest.mark.parametrize("variant,host", [("facebook_login", "graph.facebook.com"),
                                          ("instagram_login", "graph.instagram.com")])
async def test_photo_post_on_each_host(db, owner, mock_http, variant, host):
    graph = FakeGraph(mock_http, host)
    conn = _ig(db, owner, variant)
    post = make_post(db, owner, per_connection_settings=_settings(conn, collaborators=["friend.one"]))
    img = make_post_media(db, post, r2_key="u/p/a.jpg", mime_type="image/jpeg", alt_text="A cat")

    out = await _send(db, owner, conn, post, [img])

    (create,) = graph.creates()
    assert create["image_url"] == "https://signed.example/u/p/a.jpg"
    assert create["caption"] == "Caption #one" and create["alt_text"] == "A cat"
    assert json.loads(create["collaborators"]) == ["friend.one"]
    assert graph.publishes() == 1
    assert out == {"post_id": "m2", "permalink": "https://www.instagram.com/p/m2/"}


async def test_carousel_children_then_parent(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="carousel", collaborators=["a.b"]))
    items = [make_post_media(db, post, r2_key=f"u/p/{i}.jpg", position=i) for i in range(2)]
    items.append(make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4", position=2))

    await _send(db, owner, conn, post, items)

    *children, parent = graph.creates()
    assert [c["is_carousel_item"] for c in children] == ["true"] * 3
    assert children[2]["media_type"] == "VIDEO" and "collaborators" not in children[0]
    assert parent["media_type"] == "CAROUSEL" and parent["children"] == "c1,c2,c3"
    assert parent["caption"] == "Caption #one" and json.loads(parent["collaborators"]) == ["a.b"]
    assert graph.publishes() == 1


async def test_an_unchosen_post_type_follows_its_media(db, owner, mock_http):
    """No post type set (an AI app's or API client's draft): 2+ items go out as
    a carousel, one as a photo post — stored or frozen alike."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner, per_connection_settings=_settings(conn, collaborators=["a.b"]))
    items = [make_post_media(db, post, r2_key=f"u/p/{i}.jpg", position=i) for i in range(2)]
    await _send(db, owner, conn, post, items)
    *children, parent = graph.creates()
    assert [c["is_carousel_item"] for c in children] == ["true", "true"]
    assert parent["media_type"] == "CAROUSEL" and parent["children"] == "c1,c2"

    # Frozen settings name no post type (an approved delivery's ``{}``): the same.
    frozen = make_post(db, owner)
    two = [make_post_media(db, frozen, r2_key=f"u/f/{i}.jpg", position=i) for i in range(2)]
    await publish_part(
        db, platform="instagram", user_id=owner.id, connection_id=conn.id, text="Caption",
        post_id=frozen.id, media_ids=[m.id for m in two], reply_to=None, is_first=True, network_settings={},
    )
    assert graph.creates()[-1]["media_type"] == "CAROUSEL"

    single = make_post(db, owner)
    img = make_post_media(db, single, r2_key="u/p/one.jpg")
    await _send(db, owner, conn, single, [img])
    last = graph.creates()[-1]
    assert last["image_url"] == "https://signed.example/u/p/one.jpg" and "media_type" not in last


@pytest.mark.parametrize("chosen", ["post", "story"])
async def test_an_explicit_single_type_refuses_two_items(db, owner, mock_http, chosen):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type=chosen))
    items = [make_post_media(db, post, r2_key=f"u/p/{i}.jpg", position=i) for i in range(2)]
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, items)
    assert exc.value.status_code == 400 and graph.creates() == []

    # Frozen at approval (``post_plan.network_settings_for`` keeps an explicit
    # default): the send still refuses, never a carousel.
    frozen = make_post(db, owner)
    two = [make_post_media(db, frozen, r2_key=f"u/f/{i}.jpg", position=i) for i in range(2)]
    with pytest.raises(HTTPException):
        await publish_part(
            db, platform="instagram", user_id=owner.id, connection_id=conn.id, text="Caption",
            post_id=frozen.id, media_ids=[m.id for m in two], reply_to=None, is_first=True,
            network_settings={"post_type": chosen},
        )
    assert graph.creates() == []


async def test_reel_and_a_feed_video(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.instagram.com")
    conn = _ig(db, owner, "instagram_login")
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="reel", share_to_feed=False))
    video = make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4")
    await _send(db, owner, conn, post, [video])
    plain = make_post(db, owner)
    video2 = make_post_media(db, plain, media_type="video", r2_key="u/p/w.mp4")
    await _send(db, owner, conn, plain, [video2])

    reel, feed_video = graph.creates()
    assert (reel["media_type"], reel["share_to_feed"], reel["video_url"]) == ("REELS", "false", "https://signed.example/u/p/v.mp4")
    assert (feed_video["media_type"], feed_video["share_to_feed"]) == ("REELS", "true")
    assert "trial_params" not in reel and "trial_params" not in feed_video


@pytest.mark.parametrize("trial,strategy", [("auto", "SS_PERFORMANCE"), ("manual", "MANUAL")])
async def test_a_trial_reel_names_how_it_reaches_followers(db, owner, mock_http, trial, strategy):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="reel", trial_reel=trial))
    video = make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4")
    await _send(db, owner, conn, post, [video])
    # A scheduled delivery sends what was frozen at approval (``network_settings_for``).
    from app.services.post_plan import network_settings_for

    await publish_part(
        db, platform="instagram", user_id=owner.id, connection_id=conn.id, text="Frozen", post_id=post.id,
        media_ids=[video.id], reply_to=None, is_first=True, network_settings=network_settings_for(post, conn),
    )
    assert [json.loads(c["trial_params"]) for c in graph.creates()] == [{"graduation_strategy": strategy}] * 2


def _library_image(db, user, *, mime="image/jpeg", key="lib/cover.jpg"):
    from app.models.media_asset import MediaAsset

    asset = MediaAsset(user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="image",
                       mime_type=mime, file_size=1000, file_name="cover", status="uploaded")
    db.add(asset)
    db.commit()
    return asset


async def test_a_reels_cover_is_its_picture_else_its_frame(db, owner, mock_http, _env):
    """The library picture goes as ``cover_url`` (a PNG as a JPEG copy, deleted after), the
    frame as ``thumb_offset``; the picture wins; a story or a photo never carries either."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    jpeg, png = _library_image(db, owner), _library_image(db, owner, mime="image/png", key="lib/cover.png")

    def reel(**settings):
        post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="reel", **settings))
        return post, [make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4")]

    for settings in ({"thumbnail_media_id": str(jpeg.id), "video_cover_timestamp_ms": 4200},
                     {"thumbnail_media_id": str(png.id)}, {"video_cover_timestamp_ms": 4200}, {}):
        await _send(db, owner, conn, *reel(**settings))
    story = make_post(db, owner, per_connection_settings=_settings(
        conn, post_type="story", thumbnail_media_id=str(jpeg.id), video_cover_timestamp_ms=4200))
    await _send(db, owner, conn, story, [make_post_media(db, story, media_type="video", r2_key="u/p/s.mp4")])

    picture, converted, frame, plain, story_create = graph.creates()
    assert (picture["cover_url"], "thumb_offset" in picture) == ("https://signed.example/lib/cover.jpg", False)
    assert converted["cover_url"].startswith(f"https://signed.example/chat-incoming/{owner.id}/instagram-")
    assert converted["cover_url"].removeprefix("https://signed.example/") not in _env, "the JPEG copy is deleted"
    assert (frame["thumb_offset"], "cover_url" in frame) == ("4200", False)
    for create in (plain, story_create):
        assert "cover_url" not in create and "thumb_offset" not in create


async def test_a_reel_whose_cover_left_the_library_is_refused_before_any_call(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    gone = _library_image(db, owner)
    gone.deleted_at = datetime.now(timezone.utc)
    db.commit()
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="reel", thumbnail_media_id=str(gone.id)))
    with pytest.raises(HTTPException) as refused:
        await _send(db, owner, conn, post, [make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4")])
    assert "no longer in your media library" in refused.value.detail and graph.creates() == []


def test_the_preflight_checks_a_reels_cover_and_nothing_else(db, owner):
    from app.services.networks.cover_file import COVER_FIELD, video_cover_issues

    conn = _ig(db, owner)
    webp = _library_image(db, owner, mime="image/webp", key="lib/c.webp")
    gif = _library_image(db, owner, mime="image/gif", key="lib/c.gif")
    post = make_post(db, owner)
    video = make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4")

    def issues(**settings):
        post.per_connection_settings = _settings(conn, **settings)
        return [(i.field, i.code) for i in video_cover_issues(INSTAGRAM, post, conn, [[video]])]

    assert issues(post_type="reel", thumbnail_media_id=str(webp.id)) == []
    assert issues(post_type="reel", thumbnail_media_id=str(gif.id)) == [(COVER_FIELD, "cover_unsupported_type")]
    assert issues(post_type="story", thumbnail_media_id=str(gif.id)) == []


async def test_story_has_no_caption_or_collaborators(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="story", collaborators=["x.y"]))
    img = make_post_media(db, post, r2_key="u/p/s.jpg", alt_text="ignored")

    out = await _send(db, owner, conn, post, [img])

    (create,) = graph.creates()
    assert create == {"media_type": "STORIES", "image_url": "https://signed.example/u/p/s.jpg", "access_token": "tok"}
    assert out["post_id"] == "m2"


async def test_a_later_part_is_a_comment_under_the_post(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)

    out = await _send(db, owner, conn, post, [], text="First comment", is_first=False, reply_to="m9")

    assert graph.calls[-1][1].endswith("/m9/comments") and graph.calls[-1][2]["message"] == "First comment"
    assert out == {"post_id": "cm1", "permalink": None}
    assert graph.creates() == []


def _comment_row(db, owner, conn, root="m9", count=1):
    """A delivery in flight whose part 1 (``root``) is out: its next part is a comment."""
    return make_scheduled_post(db, owner, make_post(db, owner), conn, status="publishing",
                               platform_post_id=root, platform_post_ids=[root], published_part_count=count)


async def test_a_comment_whose_answer_was_lost_is_found_not_sent_again(db, owner, mock_http):
    """A lost answer and the publisher's retry never post the comment twice."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    _comment_row(db, owner, conn)
    graph.comment_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")

    out = await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")

    assert out == {"post_id": "cm1", "permalink": None} and graph.comment_posts() == 1


async def test_a_comment_retry_after_the_answer_reuses_it(db, owner, mock_http):
    """The worker dies after Instagram answered, before the checkpoint: nothing is called."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    row = _comment_row(db, owner, conn)
    first = await _send(db, owner, conn, row.post, [], text="Same", is_first=False, reply_to="m9")
    calls = len(graph.calls)
    again = await _send(db, owner, conn, row.post, [], text="Same", is_first=False, reply_to="m9")
    assert again == first and len(graph.calls) == calls

    row.published_part_count = 2  # part 2 recorded: part 3 with the same text is its own comment
    db.flush()
    third = await _send(db, owner, conn, row.post, [], text="Same", is_first=False, reply_to="m9")
    assert third["post_id"] != first["post_id"] and graph.comment_posts() == 2


async def test_a_comment_lookup_that_fails_is_retried_never_sent_again(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    _comment_row(db, owner, conn)
    graph.comment_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")
    graph.comment_read_status = 500

    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")

    assert exc.value.status_code == 502 and graph.comment_posts() == 1


async def test_a_lost_comment_that_never_landed_is_sent(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    _comment_row(db, owner, conn)
    graph.comment_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")
    graph.comments.clear()  # it never landed

    out = await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")

    assert out["post_id"] == "cm2" and graph.comment_posts() == 2


def _comment(cid: str, text: str, *, by=IG_ID, ago: float = 0) -> dict:
    name = "janet" if by == IG_ID else "someone"
    return {"id": cid, "text": text, "timestamp": _stamp(ago), "username": name, "from": {"id": by, "username": name}}


async def test_a_lost_comment_never_takes_an_earlier_part_with_the_same_text(db, owner, mock_http):
    """R2-001: part 2 went out with the same text; part 3's lost send never
    landed, so its retry sends it — part 2's comment is never taken for it."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    make_scheduled_post(db, owner, make_post(db, owner), conn, status="publishing", platform_post_id="m9",
                        platform_post_ids=["m9", "cm-two"], published_part_count=2)
    graph.comments["m9"] = [_comment("cm-two", "Same")]
    graph.comment_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, make_post(db, owner), [], text="Same", is_first=False, reply_to="m9")
    graph.comments["m9"] = [_comment("cm-two", "Same")]  # part 3 never landed

    out = await _send(db, owner, conn, make_post(db, owner), [], text="Same", is_first=False, reply_to="m9")

    assert out["post_id"] != "cm-two" and graph.comment_posts() == 2


async def test_two_unrecorded_matches_are_retried_never_guessed(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    _comment_row(db, owner, conn)
    graph.comment_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")
    graph.comments["m9"].insert(0, _comment("cm-dup", "Part two"))

    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")

    assert exc.value.status_code == 502 and graph.comment_posts() == 1


async def test_a_lost_comment_is_found_past_the_first_page(db, owner, mock_http, monkeypatch):
    """R2-002: 60 newer comments push ours off the first page of 50: the lookup
    follows the pages back to the send and stops there; pages that never reach
    it are a retryable 502, never a resend."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    _comment_row(db, owner, conn)
    graph.comment_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")
    ours = graph.comments["m9"]
    graph.comments["m9"] = ([_comment(f"x{i}", "Nice!", by="999") for i in range(60)] + ours
                            + [_comment(f"old{i}", "Earlier", by="999", ago=3600) for i in range(100)])

    monkeypatch.setattr(instagram_publish, "LOOKUP_PAGES", 1, raising=False)
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")
    assert exc.value.status_code == 502 and graph.comment_posts() == 1
    monkeypatch.setattr(instagram_publish, "LOOKUP_PAGES", 10)

    reads = sum(1 for method, path, _ in graph.calls if method == "GET" and path.endswith("/comments"))
    out = await _send(db, owner, conn, make_post(db, owner), [], text="Part two", is_first=False, reply_to="m9")

    assert out == {"post_id": ours[0]["id"], "permalink": None} and graph.comment_posts() == 1
    pages = sum(1 for method, path, _ in graph.calls if method == "GET" and path.endswith("/comments")) - reads
    assert pages == 2  # page 2 reaches back past the send: the older pages are not read


async def test_an_answer_to_a_received_comment_is_kept_for_its_delivery(db, owner, mock_http):
    """An answer (``/replies``, part 1 of its delivery) journals by its post's row."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    _publishing_row(db, owner, conn, post)
    graph.comment_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, post, [], text="Thanks!", is_first=True, reply_to="c77")

    out = await _send(db, owner, conn, post, [], text="Thanks!", is_first=True, reply_to="c77")

    assert graph.calls[0][1].endswith("/c77/replies")
    assert out["post_id"] == "cm1" and graph.comment_posts() == 1


async def test_no_media_is_refused_before_any_call(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [])
    assert exc.value.status_code == 400 and graph.calls == []


# ─── no duplicate on retry ───────────────────────────────────────────────────


def _publishing_row(db, owner, conn, post):
    return make_scheduled_post(db, owner, post, conn, status="publishing")


async def test_worker_killed_between_container_and_publish_publishes_that_container(db, owner, mock_http, monkeypatch):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    _publishing_row(db, owner, conn, post)
    real_publish = instagram_publish._Send.publish

    async def _killed(self, creation_id):
        raise SystemExit("worker killed")

    monkeypatch.setattr(instagram_publish._Send, "publish", _killed)
    with pytest.raises(SystemExit):
        await _send(db, owner, conn, post, [img])
    assert len(graph.creates()) == 1 and graph.publishes() == 0

    monkeypatch.setattr(instagram_publish._Send, "publish", real_publish)  # the worker restarts
    out = await _send(db, owner, conn, post, [img])

    assert len(graph.creates()) == 1, "the retry reused the remembered container"
    assert graph.publishes() == 1 and out["post_id"] == "m2"


async def test_lost_publish_answer_finds_the_live_post_instead_of_posting_again(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    _publishing_row(db, owner, conn, post)
    graph.publish_then_timeout = True

    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, post, [img])
    out = await _send(db, owner, conn, post, [img])

    assert len(graph.creates()) == 1 and graph.publishes() == 1
    assert out["post_id"] == "m2"


async def test_a_lost_publish_answer_finds_our_post_not_a_newer_one(db, owner, mock_http, fake_redis):  # noqa: F811
    """The post is the one with our caption, never another delivery's
    newer post; not listed yet, a retryable 502 — never the container's id."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    _publishing_row(db, owner, conn, post)
    graph.publish_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, post, [img])
    ours = graph.media.pop(0)  # not listed yet; another delivery's post is newer
    graph.media.insert(0, _media("m-other", {"caption": "Another post"}))

    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [img])
    assert exc.value.status_code == 502
    (key,) = fake_redis.keys(f"{instagram_publish.MEMORY_PREFIX}*")
    assert "media" not in json.loads(fake_redis.get(key))  # the memory is kept, no id stored

    graph.media.insert(0, ours)  # listed now
    out = await _send(db, owner, conn, post, [img])
    assert out["post_id"] == ours["id"] and graph.publishes() == 1 and len(graph.creates()) == 1


async def test_a_lost_publish_answer_never_takes_a_post_from_before_it(db, owner, mock_http, fake_redis):  # noqa: F811
    """R2-003: a captionless photo. The account's captionless post made just
    before ours is in the baseline taken before ``media_publish``; a newer reel
    is not our kind — neither is taken for ours."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    _publishing_row(db, owner, conn, post)
    graph.media.insert(0, _media("m-before", {}, ago=5))
    graph.publish_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, post, [img], text="")
    (key,) = fake_redis.keys(f"{instagram_publish.MEMORY_PREFIX}*")
    ours = graph.media.pop(0)  # not listed yet
    graph.media.insert(0, _media("m-reel", {"media_type": "REELS", "video_url": "v"}))

    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [img], text="")
    assert exc.value.status_code == 502 and "media" not in json.loads(fake_redis.get(key))

    graph.media.insert(1, ours)  # listed now
    out = await _send(db, owner, conn, post, [img], text="")
    assert out["post_id"] == ours["id"] and graph.publishes() == 1 and len(graph.creates()) == 1
    assert json.loads(fake_redis.get(key))["baseline"]["ids"] == ["m-before"]  # taken before media_publish


async def test_two_new_stories_after_a_lost_answer_fail_rather_than_guess(db, owner, mock_http, fake_redis):  # noqa: F811
    """R2-003: a batch of stories — another delivery's story lands after ours
    and both are new: a definite failure naming why, never the other's id."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="story"))
    img = make_post_media(db, post, r2_key="u/p/s.jpg")
    _publishing_row(db, owner, conn, post)
    graph.publish_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, post, [img])
    graph.media.insert(0, _media("m-other", {"media_type": "STORIES", "image_url": "u"}))

    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [img])

    assert exc.value.status_code == 409 and "cannot tell" in exc.value.detail
    (key,) = fake_redis.keys(f"{instagram_publish.MEMORY_PREFIX}*")
    assert "media" not in json.loads(fake_redis.get(key)) and graph.publishes() == 1


async def test_a_lost_publish_answer_reads_past_the_first_page(db, owner, mock_http, fake_redis, monkeypatch):  # noqa: F811
    """30 new posts of other deliveries push ours off the first page of
    25: recovery follows the pages back to the baseline and finds it; a second
    post like ours on page 2 is a 409, never page 1's guess; pages that never
    reach the floor, or a failed page, are a retryable 502 with nothing sent."""
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    _publishing_row(db, owner, conn, post)
    graph.media.insert(0, _media("m-before", {}, ago=3600))
    graph.publish_then_timeout = True
    with pytest.raises(httpx.ReadTimeout):
        await _send(db, owner, conn, post, [img])
    (key,) = fake_redis.keys(f"{instagram_publish.MEMORY_PREFIX}*")
    ours = graph.media[0]
    graph.media[0:0] = [_media(f"x{i}", {"caption": f"Other {i}"}) for i in range(30)]
    graph.media.extend(_media(f"old{i}", {"caption": "Caption #one"}, ago=7200 + i) for i in range(60))

    monkeypatch.setattr(instagram_publish, "LOOKUP_PAGES", 1)
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [img])
    assert exc.value.status_code == 502 and "media" not in json.loads(fake_redis.get(key))
    monkeypatch.setattr(instagram_publish, "LOOKUP_PAGES", 10)

    graph.media_read_status = 500
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [img])
    assert exc.value.status_code == 502
    graph.media_read_status = 200

    graph.media.insert(28, _media("m-twin", {"caption": "Caption #one"}))
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [img])
    assert exc.value.status_code == 409
    graph.media = [m for m in graph.media if m["id"] != "m-twin"]

    reads = sum(1 for method, path, _ in graph.calls if method == "GET" and path.endswith(f"/{IG_ID}/media"))
    out = await _send(db, owner, conn, post, [img])
    pages = sum(1 for method, path, _ in graph.calls if method == "GET" and path.endswith(f"/{IG_ID}/media")) - reads
    assert out["post_id"] == ours["id"] and graph.publishes() == 1 and len(graph.creates()) == 1
    assert pages == 2  # page 2 reaches back past the baseline: the older pages are not read


async def test_published_media_remembered_sends_nothing(db, owner, mock_http, fake_redis):  # noqa: F811
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    _publishing_row(db, owner, conn, post)
    await _send(db, owner, conn, post, [img])
    again = await _send(db, owner, conn, post, [img])  # crashed after the answer, before the row was written
    assert again["post_id"] == "m2" and graph.publishes() == 1 and len(graph.creates()) == 1


async def test_processing_past_the_wait_resumes_the_same_container(db, owner, mock_http, monkeypatch):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    graph.processing_reads = 3
    conn = _ig(db, owner)
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="reel"))
    video = make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4")
    _publishing_row(db, owner, conn, post)
    monkeypatch.setattr(instagram_publish, "WAIT_SECONDS", 0)

    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [video])
    assert exc.value.status_code == 503  # retryable
    monkeypatch.setattr(instagram_publish, "WAIT_SECONDS", 75)
    await _send(db, owner, conn, post, [video])
    assert len(graph.creates()) == 1 and graph.publishes() == 1


async def test_a_new_delivery_of_the_same_post_publishes_again(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    first = _publishing_row(db, owner, conn, post)
    await _send(db, owner, conn, post, [img])
    first.status = "published"
    db.flush()
    _publishing_row(db, owner, conn, post)
    await _send(db, owner, conn, post, [img])
    assert graph.publishes() == 2


async def test_container_error_names_the_reason(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    graph.container_error = "Error: Media upload has failed with error code 2207026"
    conn = _ig(db, owner)
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="reel"))
    video = make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4")
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [video])
    assert exc.value.status_code == 422 and "MP4 or MOV" in exc.value.detail
    assert graph.publishes() == 0


async def test_dead_token_marks_the_row_and_answers_auth(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    graph.create_error = {"code": 190, "message": "expired"}
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [img])
    assert exc.value.status_code == 401 and exc.value.failure_code == "auth"
    db.refresh(conn)
    assert conn.token_status == "revoked"


async def test_daily_limit_is_rate_limited(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    graph.create_error = {"code": 9, "error_subcode": 2207042}
    conn = _ig(db, owner)
    post = make_post(db, owner)
    img = make_post_media(db, post, r2_key="u/p/a.jpg")
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [img])
    assert exc.value.status_code == 429 and exc.value.failure_code == "rate_limited"


async def test_a_trial_reel_on_a_small_account_says_followers_not_reconnect(db, owner, mock_http):
    """Instagram's real answer: code 10, its missing-permission code, so only the
    subcode says the account has too few followers for a trial reel."""
    from app.services import publish_failure_codes as codes
    from app.services.publish.error_summary import public_delivery_error

    graph = FakeGraph(mock_http, "graph.instagram.com")
    graph.create_error = {
        "message": "Application does not have permission for this action", "type": "OAuthException",
        "code": 10, "error_subcode": 2207081, "is_transient": False,
    }
    conn = _ig(db, owner, "instagram_login")
    post = make_post(db, owner, per_connection_settings=_settings(conn, post_type="reel", trial_reel="auto"))
    video = make_post_media(db, post, media_type="video", r2_key="u/p/v.mp4")
    with pytest.raises(HTTPException) as refused:
        await _send(db, owner, conn, post, [video])
    assert refused.value.status_code == 422
    assert codes.carried_code(refused.value) is None  # the publisher's client_error, never auth
    reason = codes.carried_media_reason(refused.value)
    assert reason == codes.INSTAGRAM_TRIAL_FOLLOWERS
    assert public_delivery_error(codes.CLIENT_ERROR, "x", "failed", reason) == refused.value.detail
    db.refresh(conn)
    assert conn.token_status == "valid"


# ─── media at delivery ───────────────────────────────────────────────────────


async def test_png_is_sent_as_a_jpeg_then_the_copy_is_deleted(db, owner, mock_http, monkeypatch, _env):
    from PIL import Image

    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    png = make_post_media(db, post, r2_key="u/p/a.png", mime_type="image/png")
    uploaded: dict[str, bytes] = {}

    def _upload(key, data, content_type):
        assert content_type == "image/jpeg"
        uploaded[key] = data
        _env[key] = data

    monkeypatch.setattr("app.services.r2_storage.upload_bytes", _upload)
    await _send(db, owner, conn, post, [png])

    (create,) = graph.creates()
    (key,) = uploaded
    assert key.startswith(f"chat-incoming/{owner.id}/instagram-") and key.endswith(".jpg")
    assert create["image_url"] == f"https://signed.example/{key}"
    with Image.open(io.BytesIO(uploaded[key])) as img:
        assert img.format == "JPEG" and img.mode == "RGB"
    assert key not in _env, "the derived JPEG is deleted once Meta has it"


async def test_a_feed_photo_outside_4_5_to_1_91_is_refused(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    post = make_post(db, owner)
    tall = make_post_media(db, post, r2_key="u/p/tall.jpg", width=1080, height=1920)
    with pytest.raises(HTTPException) as exc:
        await _send(db, owner, conn, post, [tall])
    assert exc.value.status_code == 422 and "4:5" in exc.value.detail
    assert graph.creates() == []
    # The same photo as a story is fine (9:16 is a story's shape).
    story = make_post(db, owner, per_connection_settings=_settings(conn, post_type="story"))
    tall2 = make_post_media(db, story, r2_key="u/p/tall2.jpg", width=1080, height=1920)
    await _send(db, owner, conn, story, [tall2])
    assert len(graph.creates()) == 1


# ─── delete and capabilities per way in ──────────────────────────────────────


async def test_delete_media_through_facebook_login(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.facebook.com")
    conn = _ig(db, owner)
    assert INSTAGRAM.capability_state(conn, "delete") == "available"
    assert await INSTAGRAM.delete_post(db, conn, "17900000000000001", is_first=True) == deletion.DELETED
    assert graph.calls[-1][0] == "DELETE" and re.search(r"/17900000000000001$", graph.calls[-1][1])


async def test_delete_a_comment_on_instagram_login_host_but_never_its_media(db, owner, mock_http):
    graph = FakeGraph(mock_http, "graph.instagram.com")
    conn = _ig(db, owner, "instagram_login")
    assert INSTAGRAM.capability_state(conn, "delete") == "unsupported"
    with pytest.raises(deletion.DeleteFailed) as exc:
        await INSTAGRAM.delete_post(db, conn, "17900000000000001", is_first=True)
    assert exc.value.code == deletion.FORBIDDEN and graph.calls == []
    assert await INSTAGRAM.delete_post(db, conn, "17800000000000002", is_first=False) == deletion.DELETED


def test_capabilities_follow_the_granted_scopes(db, owner):
    no_contents = _ig(db, owner, scopes="instagram_basic instagram_content_publish instagram_manage_comments")
    assert INSTAGRAM.capability_state(no_contents, "delete") == "needs_reconnect"
    no_comments = _ig(db, owner, "instagram_login", scopes="instagram_business_basic", pid="17841400000000002")
    assert INSTAGRAM.capability_state(no_comments, "first_comment") == "needs_reconnect"
    assert INSTAGRAM.capability_state(no_comments, "thread") == "needs_reconnect"
    assert INSTAGRAM.capability_state(None, "first_comment") == "available"


@pytest.mark.parametrize("same_source", [False, True], ids=["two-renditions", "same-rendition"])
async def test_overlapping_instagram_conversions_have_independent_lifetimes(owner, monkeypatch, _env, same_source):
    from uuid import uuid4
    from PIL import Image
    from app.services.connectors.instagram_media import prepare_media, drop_derived
    from app.services.publish.media_selection import PublishMedia

    original = f"{owner.id}/library/original.png.chat-safe-"
    sources = [original + "a" * 64, original + ("a" if same_source else "b") * 64]
    for key, color in zip(sources, ["red", "blue"]):
        png = io.BytesIO()
        Image.new("RGB", (32, 32), color).save(png, format="PNG")
        _env[key] = png.getvalue()
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, fileobj: fileobj.write(_env[key]))
    media = [PublishMedia(uuid4(), key, "image", "image/png", len(_env[key])) for key in sources]
    (first,), (second,) = await asyncio.gather(*(
        prepare_media([item], {}, feed=True, owner_id=owner.id) for item in media
    ))
    assert first.derived_key != second.derived_key
    assert (_env[first.derived_key] == _env[second.derived_key]) == same_source
    await drop_derived([first])
    assert first.derived_key not in _env and second.derived_key in _env
    await drop_derived([second])
    assert second.derived_key not in _env and all(key in _env for key in sources)
