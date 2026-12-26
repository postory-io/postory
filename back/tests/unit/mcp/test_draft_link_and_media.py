"""A pasted link to a draft over MCP and ``/api/v1``: ``get_draft`` by link, ``asset_id`` on its
media, the pictures of ``get_draft_media`` and ``GET /api/v1/drafts?link=``."""

from __future__ import annotations

import base64
import io
import uuid

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.config import settings
from app.mcp import draft_media_ops as ops
from app.mcp.scopes import SCOPE_PUBLISH
from app.services import post_share_links
from tests.factories import make_post, make_post_media, make_post_segment, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import encoded, error, make_asset

pytestmark = pytest.mark.db


@pytest.fixture()
def one(db, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me_x")
    as_caller(monkeypatch, db, user)
    return user


@pytest.fixture()
def files(monkeypatch):
    """Storage: every photo a real PNG but the ones named broken; every frame a real JPEG."""
    broken: set[str] = set()

    def read(key, start, length, bucket=None):
        if key in broken:
            raise OSError("storage")
        return encoded("PNG", (2000, 1000))

    monkeypatch.setattr("app.services.r2_storage.read_range", read)
    monkeypatch.setattr("app.services.video_frames._source_url", lambda key, url: key)
    monkeypatch.setattr(
        "app.services.videos.read._frame", lambda url, at: None if url in broken else encoded("JPEG", (64, 64)),
    )
    return broken


def _link(post) -> str:
    return f"{settings.frontend_url}/uk/calendar?focus={post.id}&view=list"


def _images(result) -> list[bytes]:
    return [base64.b64decode(c.data) for c in result.content if c.type == "image"]


async def test_get_draft_by_id_link_and_preview_link_is_one_draft(db, fake_redis, one):
    from app.mcp.tools_drafts import get_draft

    post = make_post(db, one)
    preview = post_share_links.preview_url_for(post, db=db, create=True)
    for named in (str(post.id), _link(post), preview):
        assert (await get_draft(post_id=named))["draft"]["id"] == str(post.id)


async def test_a_link_to_anothers_post_is_not_found(db, fake_redis, one, files):
    from app.mcp.tools_draft_media import get_draft_media
    from app.mcp.tools_drafts import get_draft

    theirs = make_post(db, make_user(db))
    preview = post_share_links.preview_url_for(theirs, db=db, create=True)
    nobody = f"{settings.frontend_url}/calendar?focus={uuid.uuid4()}"
    for tool in (get_draft, get_draft_media):
        for named in (_link(theirs), preview, nobody):
            with pytest.raises(ToolError) as raised:
                await tool(post_id=named)
            assert error(raised)["code"] == "not_found" and "hint" not in error(raised)
        with pytest.raises(ToolError) as raised:
            await tool(post_id=f"https://elsewhere.example/calendar?focus={theirs.id}")
        assert error(raised)["code"] == "invalid_argument"


async def test_media_carry_the_library_files_id(db, fake_redis, one):
    from app.mcp.tools_drafts import get_draft

    post = make_post(db, one)
    asset = make_asset(db, one)
    make_post_media(db, post, asset_id=asset.id)
    make_post_media(db, post, position=1)
    first, second = (await get_draft(post_id=str(post.id)))["draft"]["parts"][0]["media"]
    assert first["asset_id"] == str(asset.id) and "asset_id" not in second


async def test_pictures_of_every_part_and_one_broken_file(db, fake_redis, one, files):
    from app.mcp.tools_draft_media import get_draft_media

    post = make_post(db, one)
    segment = make_post_segment(db, post)
    photo = make_post_media(db, post)
    bad = make_post_media(db, post, position=1)
    song = make_post_media(db, post, media_type="audio", position=2)
    video = make_post_media(db, post, media_type="video", segment_id=segment.id, duration_seconds=600.0)
    make_post_media(db, post, status="removed", position=3)
    make_post_media(db, post, unplaced=True, position=4)
    files.add(bad.r2_key)

    result = await get_draft_media(post_id=_link(post))
    media = {m["media_id"]: m for m in result.structured_content["media"]}
    assert list(media) == [str(photo.id), str(bad.id), str(song.id), str(video.id)]
    assert media[str(bad.id)]["not_shown"] == "unreadable" and media[str(song.id)]["not_shown"] == "audio"
    assert media[str(video.id)]["part"] == 2 and len(media[str(video.id)]["frames_at"]) == 3
    assert "not_shown" not in media[str(photo.id)] and str(post.id) in result.structured_content["url"]
    images = _images(result)
    assert len(images) == 4 and sum(map(len, images)) <= ops.TOTAL_BYTES

    from PIL import Image

    assert Image.open(io.BytesIO(images[0])).size == (1280, 640)


async def test_the_cap_and_one_named_file(db, fake_redis, one, files):
    from app.mcp.tools_draft_media import get_draft_media

    post = make_post(db, one)
    photos = [make_post_media(db, post, position=n) for n in range(9)]
    video = make_post_media(db, post, media_type="video", position=9, duration_seconds=3000.0)

    whole = await get_draft_media(post_id=str(post.id))
    assert len(_images(whole)) == ops.MAX_PICTURES
    left = [m["media_id"] for m in whole.structured_content["media"] if m.get("not_shown") == "limit"]
    assert left == [str(photos[8].id), str(video.id)]

    alone = await get_draft_media(post_id=str(post.id), media_id=str(video.id))
    [only] = alone.structured_content["media"]
    assert len(only["frames_at"]) == len(_images(alone)) == ops.MAX_PICTURES

    with pytest.raises(ToolError) as raised:
        await get_draft_media(post_id=str(post.id), media_id=str(uuid.uuid4()))
    assert error(raised)["code"] == "not_found"


def test_a_noisy_photo_fits_its_budget():
    import os

    from PIL import Image

    out = io.BytesIO()
    Image.frombytes("RGB", (1600, 1600), os.urandom(1600 * 1600 * 3)).save(out, "PNG")
    assert len(ops._fit(out.getvalue(), ops.TOTAL_BYTES // ops.MAX_PICTURES, ops.PHOTO_SIDE)) <= 87_500


async def test_v1_finds_a_draft_by_its_link(db, fake_redis, one, fastapi_app):
    from app.services import api_keys

    _row, key = api_keys.create_key(db, one, name="script", scopes=[SCOPE_PUBLISH])
    post = make_post(db, one, status="archived")
    theirs = make_post(db, make_user(db))

    async def ask(link):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
            answer = await client.get("/api/v1/drafts", params={"link": link}, headers={"Authorization": f"Bearer {key}"})
        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["has_more"] is False
        return [item["id"] for item in body["items"]]

    assert await ask(_link(post)) == [str(post.id)]
    assert await ask(post_share_links.preview_url_for(post, db=db, create=True)) == [str(post.id)]
    assert await ask(_link(theirs)) == [] and await ask("https://elsewhere.example/p/abc") == []


async def test_a_saved_video_frame_is_seen_by_the_app_and_is_plain_json_over_rest(db, fake_redis, one, monkeypatch):
    """An AI app wrote the next part's room blind: it had the frame's id and link, never the picture."""
    import json

    from app.api.v1_invoke import json_answer
    from app.mcp import frame_ops
    from app.mcp.tools_videos import save_video_frame
    from app.services import video_frames

    asset = make_asset(db, one)
    frame = video_frames.Frame(data=encoded("PNG", (1080, 1920)), mime_type="image/png", width=1080, height=1920,
                               at_seconds=3.9)
    monkeypatch.setattr(video_frames, "frame_to_library", lambda *a, **kw: (asset, False, frame))
    result = await save_video_frame(video_id=str(uuid.uuid4()), at_seconds=3.9, keep=True)
    [shown] = _images(result)
    assert len(shown) <= frame_ops.SHOWN_BYTES
    assert json.loads(result.content[0].text)["asset"] == result.structured_content["asset"]
    assert json.loads(json_answer(result).body) == result.structured_content
    # A picture that cannot be made smaller costs the picture, never the saved frame.
    monkeypatch.setattr("app.mcp.draft_media_ops._fit", lambda *a: 1 / 0)
    result = await save_video_frame(video_id=str(uuid.uuid4()), at_seconds=3.9, keep=True)
    assert _images(result) == [] and result.structured_content["at_seconds"] == 3.9
