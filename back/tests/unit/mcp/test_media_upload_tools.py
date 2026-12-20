"""``upload_media`` and ``confirm_media_upload``: a file an AI app's own shell sends. The same operation
as ``/api/v1``'s direct upload (``test_media_manage``), with what the model does next in words. R2 is a dict."""

from __future__ import annotations

import uuid

import pytest
from fastmcp.exceptions import ToolError

from app.mcp.tools_media_upload import confirm_media_upload, upload_media
from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.services.media_types import mime_for_name
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import error, make_asset, solo, store  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db

LINK = "https://acc.r2.cloudflarestorage.com/bucket/key?X-Amz-Signature=secret"


@pytest.fixture(autouse=True)
def r2(monkeypatch, fake_redis, store):  # noqa: F811
    asked = []
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_upload_url",
                        lambda key, content_type, **kw: asked.append((key, content_type)) or LINK)
    monkeypatch.setattr("app.services.media.checked_image_size", lambda key, size: (8, 8))
    monkeypatch.setattr("app.services.media_video.inspect_upload", lambda asset, size: False)
    return asked


async def test_a_video_on_disk_becomes_a_library_file_a_draft_takes(db, solo, store, r2):  # noqa: F811
    from app.mcp.tools_drafts import create_draft

    user, connection = solo
    started = await upload_media(file_name="nathan reel.MP4", file_size=44_000_000)
    assert started["status"] == "awaiting_file" and started["duplicate"] is False and "confirm" not in started
    assert started["upload"]["url"] == LINK and started["upload"]["headers"] == {"Content-Type": "video/mp4"}
    # The words carry the command, the next tool, and the store a closed sandbox must open — never the signed link.
    said = started["message"]
    assert '-H "Content-Type: video/mp4"' in said and "confirm_media_upload" in said
    assert "acc.r2.cloudflarestorage.com" in said and "attach_media_from_chat" in said and "Signature" not in said
    asset = db.get(MediaAsset, uuid.UUID(started["asset_id"]))
    assert asset.status == "pending" and asset.user_id == user.id and r2 == [(asset.r2_key, "video/mp4")]

    # Not sent yet: refused, the reservation stays, and the same confirm works once it is there.
    with pytest.raises(ToolError) as early:
        await confirm_media_upload(asset_id=started["asset_id"])
    assert error(early)["code"] == "upload_not_found"
    store["objects"][asset.r2_key] = 44_000_000
    saved = await confirm_media_upload(asset_id=started["asset_id"])
    assert saved["status"] == "saved" and saved["asset_id"] == started["asset_id"]
    assert saved["asset"]["type"] == "video" and saved["asset"]["source"] == "api"
    again = await confirm_media_upload(asset_id=started["asset_id"])
    assert again["asset_id"] == saved["asset_id"]

    draft = await create_draft(parts=[{"text": "The reel"}], asset_ids=[saved["asset_id"]],
                               connection_ids=[str(connection.id)])
    post = db.get(Post, uuid.UUID(draft["draft"]["id"]))
    assert [m.media_type for m in post.media] == ["video"] and post.status == "draft"


async def test_a_saved_video_that_does_not_read_as_one_says_so(db, solo, store, monkeypatch):  # noqa: F811
    async def save(name: str) -> dict:
        started = await upload_media(file_name=name, file_size=len(name))
        store["objects"][db.get(MediaAsset, uuid.UUID(started["asset_id"])).r2_key] = len(name)
        return await confirm_media_upload(asset_id=started["asset_id"])

    assert "could not read a video" in (await save("broken.mp4"))["message"]
    monkeypatch.setattr("app.services.media_video.inspect_upload", lambda asset, size: setattr(asset, "width", 1080))
    assert "message" not in await save("a good one.mp4")


async def test_bytes_already_in_the_library_answer_that_file(db, solo, store):  # noqa: F811
    user, _ = solo
    twin = make_asset(db, user, store, name="twin.png", size=4096, content_etag="a" * 32)
    found = await upload_media(file_name="x.png", file_size=4096, content_md5="A" * 32)
    assert found["duplicate"] is True and found["asset_id"] == str(twin.id) and "upload" not in found


async def test_a_file_postory_does_not_take_is_refused_before_any_link(db, solo, r2):  # noqa: F811
    for name in ("photo.heic", "notes", "deck.pdf"):
        with pytest.raises(ToolError) as raised:
            await upload_media(file_name=name, file_size=10)
        assert error(raised)["code"] == "unsupported_media_type", name
    assert r2 == [] and db.query(MediaAsset).count() == 0
    assert (await upload_media(file_name="clip", file_size=10, mime_type="video/quicktime"))["upload"]


async def test_another_users_upload_is_not_found(db, solo, store):  # noqa: F811
    from tests.factories import make_user

    theirs = make_asset(db, make_user(db), store, name="t.png")
    with pytest.raises(ToolError) as raised:
        await confirm_media_upload(asset_id=str(theirs.id))
    refused = error(raised)
    assert refused["code"] == "media_not_found" and "upload_media" in refused["message"]


def test_the_call_log_keeps_the_link_without_its_signature():
    from app.mcp.call_log import _without_secrets

    kept = _without_secrets({"asset_id": "a", "upload": {"method": "PUT", "url": LINK}})
    assert "secret" not in str(kept) and kept["upload"]["method"] == "PUT"


def test_a_files_name_says_its_type():
    assert mime_for_name("A.JPG") == "image/jpeg" and mime_for_name("a.b.mov") == "video/quicktime"
    assert mime_for_name("mp4") is None and mime_for_name("x.heic") is None
