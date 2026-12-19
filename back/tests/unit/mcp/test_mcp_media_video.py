"""``attach_media_from_url`` with a video — the attach end to end, no egress.

Split from ``test_mcp_media.py`` on the image · video seam, when
video support would have pushed that file past the 500-line cap. Unlike there,
the downloader here is the REAL ``fetch_media`` over a ``MockTransport``: what
these cases prove — the body never passes through the buffering walk, a mixing
refusal lands between the sniff and the body, the temp file is gone afterwards
— lives inside the fetch, so faking it would prove nothing. R2 is still the
in-memory store from ``_media_support``.
"""

from __future__ import annotations

import hashlib

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.mcp_oauth import McpAuditEvent
from app.utils import url_safety
from tests.factories import make_post, make_post_media
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import (  # noqa: F401  (fixture imports)
    error,
    rows,
    solo,
    store,
)

pytestmark = pytest.mark.db

VIDEO_URL = "https://cdn.example.com/clips/demo.mp4"
_MB = 1024 * 1024


def _movie(size: int) -> bytes:
    head = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    return head + b"\x00" * (size - len(head))


@pytest.fixture()
def served(monkeypatch):
    """Serve ``chunks`` for any URL; returns how many chunks were PULLED, so a
    refusal before the body is provable. Also spies on the spool, so a test can
    check the temp file was closed (which deletes it)."""
    from app.mcp import media_fetch

    monkeypatch.setattr(url_safety, "_resolve", lambda hostname: ["93.184.216.34"])
    pulled: list[int] = []
    spooled: list = []
    real_spool = media_fetch.spool_video

    def spy(*args):
        spooled.append(real_spool(*args))
        return spooled[-1]

    monkeypatch.setattr("app.mcp.media_fetch.spool_video", spy)

    def serve(*chunks: bytes) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            def body():
                for chunk in chunks:
                    pulled.append(len(chunk))
                    yield chunk

            return httpx.Response(200, headers={"content-type": "video/mp4"}, content=body())

        monkeypatch.setattr(
            "app.mcp.media_fetch.pinned_transport_sync",
            lambda pin: httpx.MockTransport(handler),
        )

    return serve, pulled, spooled


async def test_a_video_attaches_streamed_not_buffered(
    db, fake_redis, solo, store, served, monkeypatch
):
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    serve, _pulled, spooled = served
    movie = _movie(3 * _MB)
    serve(movie[: _MB], movie[_MB:])

    def buffered(*args, **kwargs):
        raise AssertionError("a video went through an in-memory path")

    monkeypatch.setattr("app.utils.url_safety.fetchers._store_body", buffered)
    monkeypatch.setattr("app.services.r2_storage.upload_bytes", buffered)
    post = make_post(db, user, social_connection_id=connection.id)

    body = await attach_media_from_url(post_id=str(post.id), url=VIDEO_URL)

    media = body["media"]
    assert (media["type"], media["mime_type"]) == ("video", "video/mp4")
    assert media["size_bytes"] == len(movie) and media["file_name"] == "demo.mp4"
    [row] = rows(db, post)
    assert (row.media_type, row.status) == ("video", "uploaded")
    assert store["objects"] == {row.r2_key: len(movie)}
    assert spooled and spooled[0].file.closed
    db.expire_all()
    event = db.query(McpAuditEvent).filter(McpAuditEvent.tool == "attach_media_from_url").one()
    assert event.args_summary["content_sha"] == hashlib.sha256(movie).hexdigest()


async def test_a_video_over_the_cap_is_too_large_and_leaves_nothing(
    db, fake_redis, solo, store, served, monkeypatch
):
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    serve, _pulled, spooled = served
    from dataclasses import replace

    from app.services.networks.registry import PROVIDERS

    x = PROVIDERS["x"]
    monkeypatch.setattr(x, "media", replace(x.media, max_video_bytes=_MB))
    serve(_movie(2 * _MB))
    post = make_post(db, user, social_connection_id=connection.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=VIDEO_URL)

    body = error(raised)
    assert (body["code"], body["message"]) == (
        "too_large", "That video is larger than 1 MB."
    )
    # The point of the equality this replaced was "and nothing else" — the size
    # is never echoed back, and no hint or link softens it. `acting_as` is the
    # one addition, on every refusal by design (`mcp/identity.py`).
    assert set(body) == {"code", "message", "acting_as"}
    assert rows(db, post) == [] and store["objects"] == {}
    assert spooled == []  # the spool raised, and closed its own file


async def test_a_video_cannot_join_images_and_its_body_is_never_read(
    db, fake_redis, solo, store, served
):
    """X's one-entity rule runs at the sniff: the first chunk is enough."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    serve, pulled, spooled = served
    movie = _movie(2 * _MB)
    serve(movie[:64], movie[64:])
    post = make_post(db, user, social_connection_id=connection.id)
    make_post_media(db, post, user_id=user.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=VIDEO_URL)

    body = error(raised)
    assert body["code"] == "validation_failed"
    assert body["issues"][0]["code"] == "mixed_media"
    assert pulled == [64] and spooled == []
    assert len(rows(db, post)) == 1 and store["objects"] == {}


async def test_nothing_is_downloaded_for_a_part_that_already_has_a_video(
    db, fake_redis, solo, store, served
):
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    serve, pulled, _spooled = served
    serve(_movie(128))
    post = make_post(db, user, social_connection_id=connection.id)
    make_post_media(db, post, user_id=user.id, media_type="video")

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=VIDEO_URL)

    assert error(raised)["code"] == "validation_failed"
    assert pulled == []


async def test_storage_down_at_the_video_upload_compensates(
    db, fake_redis, solo, store, served, monkeypatch
):
    from botocore.exceptions import EndpointConnectionError

    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    serve, _pulled, spooled = served
    serve(_movie(256))
    post = make_post(db, user, social_connection_id=connection.id)

    def unreachable(key, fileobj, content_type):
        raise EndpointConnectionError(endpoint_url="https://r2.invalid")

    monkeypatch.setattr("app.services.r2_storage.upload_fileobj", unreachable)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=VIDEO_URL)

    assert error(raised)["code"] == "storage_unavailable"
    assert rows(db, post) == [] and len(store["deleted"]) == 1
    assert spooled[0].file.closed


async def test_a_video_upload_past_the_budget_is_refused_and_compensated(
    db, fake_redis, solo, store, served, monkeypatch
):
    """The upload reads through ``DeadlineReader``: past the budget the read
    refuses, and the claimed row and object are undone like any failure."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    serve, _pulled, _spooled = served
    serve(_movie(256))
    monkeypatch.setattr("app.services.posts.media_from_url.VIDEO_BUDGET_S", -1.0)
    post = make_post(db, user, social_connection_id=connection.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=VIDEO_URL)

    assert error(raised)["code"] == "too_large"
    assert rows(db, post) == [] and store["objects"] == {}


async def test_a_video_threads_refuses_by_its_facts_is_not_kept(
    db, fake_redis, solo, store, served, monkeypatch
):
    """A video's length is read only at the confirm: the stored row is judged
    again, so a six-minute video is refused (and removed) on Threads at the attach,
    with the new-file hint, not left to fail at schedule."""
    from app.mcp.tools_media import attach_media_from_url
    from app.services import media_video
    from tests.factories import make_connection

    user, _x = solo
    threads = make_connection(db, user, platform="threads")
    serve, _pulled, _spooled = served
    serve(_movie(2 * _MB))

    def six_minutes(media, total_size):
        media.frame_rate, media.width, media.duration_seconds = 30.0, 320, 360.0
        return False

    monkeypatch.setattr(media_video, "inspect_upload", six_minutes)
    post = make_post(db, user, social_connection_id=threads.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=VIDEO_URL)

    body = error(raised)
    assert (body["code"], body["issues"][0]["code"]) == ("validation_failed", "video_too_long")
    assert body["hint_id"] == "media_file_unfit" and body["platform"] == "threads"
    assert body["post_id"] == str(post.id)
    assert rows(db, post) == []
    # Its library copy (made at the confirm) went with it.
    from app.models.media_asset import MediaAsset

    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id, MediaAsset.deleted_at.is_(None)).count() == 0
