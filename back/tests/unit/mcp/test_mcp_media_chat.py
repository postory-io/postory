"""``attach_media_from_chat``: the chat's files onto a draft.

Every file goes through the one attach (``media_ops.attach_one``), so the
platform rules, the draft-only and mid-publish refusals and the R2 path are the
URL tool's — asserted here only where the chat path could break them: several
files in one call, a file that arrives as a reference instead of a file, one
bad file among good ones, the same bytes twice. The download is faked at
``media_fetch.fetch_media``, R2 is a dict (``_media_support.store``).

The upload card's own path is ``test_mcp_upload_card.py``; the pure parts
(parsing, the token's home, the route's pre-body refusals) are
``test_mcp_upload_card_pure.py``.
"""

from __future__ import annotations

import json

import pytest
from fastmcp.exceptions import ToolError

from app.mcp.errors import McpFailure
from app.models.mcp_oauth import McpAuditEvent, McpCallLog
from tests.factories import make_post, make_post_media, make_publish_task, make_user
from tests.factories.connections import make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import (  # noqa: F401  (fixture imports)
    encoded,
    error,
    rows,
    solo,
    store,
)

pytestmark = pytest.mark.db

SIGNED = "https://files.oaiusercontent.com/file-{n}?sig=SECRET{n}"


def _file(n: int, name: str = "photo.png") -> dict:
    return {"download_url": SIGNED.format(n=n), "file_id": f"file-{n}",
            "mime_type": "image/png", "file_name": name}


def _fetched(fmt: str = "PNG", seed: int = 0):
    from app.mcp.media_bodies import Fetched

    mime = {"PNG": "image/png", "JPEG": "image/jpeg", "GIF": "image/gif", "WEBP": "image/webp"}[fmt]
    # A different size per seed: different bytes, so no dedupe between files.
    return Fetched(data=encoded(fmt, size=(8 + seed, 8)), mime=mime,
                   ext=fmt.lower().replace("jpeg", "jpg"), width=8 + seed, height=8)


@pytest.fixture()
def chat_files(monkeypatch):
    """``fetch_media`` by URL: ``plan[url]`` is a ``Fetched`` or an exception.
    Records every URL asked, so "refused before any download" is provable."""
    asked: list[str] = []
    plan: dict = {}

    def fake(url: str, **kwargs):
        asked.append(url)
        outcome = plan.get(url) or _fetched(seed=len(asked))
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", fake)
    return asked, plan


async def _call(**kwargs) -> dict:
    from app.mcp.tools_media_chat import attach_media_from_chat

    return await attach_media_from_chat(**kwargs)


async def test_one_chat_file_attaches_and_the_trail_keeps_no_link(
    db, fake_redis, solo, store, chat_files
):
    user, connection = solo
    asked, _plan = chat_files
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id), files=[_file(1)])

    assert body["status"] == "attached" and "upload_card" not in body
    [media] = body["attached"]
    assert media["file_name"] == "photo.png" and media["mime_type"] == "image/png"
    assert asked == [SIGNED.format(n=1)]
    assert len(rows(db, post)) == 1 and "content_shas" not in body
    db.expire_all()
    event = db.query(McpAuditEvent).filter(McpAuditEvent.tool == "attach_media_from_chat").one()
    assert event.status == "ok" and event.args_summary["files_count"] == 1
    assert len(event.args_summary["content_shas"]) == 1
    logged = db.query(McpCallLog).filter(McpCallLog.tool == "attach_media_from_chat").one()
    trail = json.dumps(event.args_summary) + json.dumps(logged.args)
    assert "SECRET" not in trail and "files.oaiusercontent.com" in json.dumps(logged.args)


async def test_three_chat_files_attach_in_order(db, fake_redis, solo, store, chat_files):
    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id), files=[_file(1, "a.png"), _file(2, "b.png"), _file(3, "c.png")])

    assert body["status"] == "attached"
    assert [m["file_name"] for m in body["attached"]] == ["a.png", "b.png", "c.png"]
    assert len(rows(db, post)) == 3


async def test_a_reference_instead_of_a_file_opens_the_card_and_keeps_the_rest(
    db, fake_redis, solo, store, chat_files
):
    """ChatGPT mobile sometimes sends the file id as a bare string."""
    user, connection = solo
    asked, _plan = chat_files
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id), files=["file-abc", _file(2)])

    assert body["status"] == "awaiting_upload" and body["upload_card"] is True
    assert [f["code"] for f in body["failed"]] == ["file_not_received"]
    assert len(body["attached"]) == 1 and asked == [SIGNED.format(n=2)]
    assert "X:" in body["rules"]


async def test_no_files_shows_the_card_and_downloads_nothing(db, fake_redis, solo, store, chat_files):
    user, connection = solo
    asked, _plan = chat_files
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id))

    assert body["status"] == "awaiting_upload" and body["upload_card"] is True
    assert "attached" not in body and asked == [] and rows(db, post) == []


async def test_an_expired_chat_link_fails_that_file_with_the_way_out(
    db, fake_redis, solo, store, chat_files
):
    user, connection = solo
    _asked, plan = chat_files
    plan[SIGNED.format(n=1)] = McpFailure("Postory could not download that URL.", code="unreachable_url")
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id), files=[_file(1)])

    assert body["status"] == "failed"
    [failed] = body["failed"]
    assert failed["code"] == "download_failed" and "no files" in failed["hint"]
    assert rows(db, post) == [] and store["objects"] == {}


async def test_the_image_past_xs_twenty_fails_alone(db, fake_redis, solo, store, chat_files):
    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    for position in range(16):  # X takes 20: room for four more
        make_post_media(db, post, position=position, user_id=user.id)

    body = await _call(post_id=str(post.id), files=[_file(n) for n in range(1, 6)])

    assert body["status"] == "partial"
    assert len(body["attached"]) == 4 and [f["index"] for f in body["failed"]] == [4]
    assert len(rows(db, post)) == 20


async def test_a_gif_cannot_join_images_on_x(db, fake_redis, solo, store, chat_files):
    user, connection = solo
    _asked, plan = chat_files
    plan[SIGNED.format(n=2)] = _fetched("GIF", seed=5)
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id), files=[_file(1), _file(2, "loop.gif")])

    assert body["status"] == "partial" and [f["index"] for f in body["failed"]] == [1]
    assert len(rows(db, post)) == 1


@pytest.mark.parametrize("fmt", ["WEBP", "GIF"])
async def test_threads_takes_jpeg_and_png_only(db, fake_redis, store, chat_files, monkeypatch, fmt):
    user = make_user(db)
    connection = make_threads_connection(db, user)
    as_caller(monkeypatch, db, user)
    _asked, plan = chat_files
    plan[SIGNED.format(n=1)] = _fetched(fmt)
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id), files=[_file(1)])

    assert body["status"] == "failed" and body["platform"] == "threads"
    assert rows(db, post) == []


async def test_heic_is_refused_with_the_convert_hint(db, fake_redis, solo, store, chat_files):
    from app.mcp.media_chat_ops import CONVERT_HINT

    user, connection = solo
    _asked, plan = chat_files
    plan[SIGNED.format(n=1)] = McpFailure("not an image", code="not_an_image")
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id), files=[_file(1, "IMG_0001.HEIC")])

    [failed] = body["failed"]
    assert failed["code"] == "not_an_image" and CONVERT_HINT in failed["message"]


async def test_an_image_over_8_mb_is_too_large(db, fake_redis, solo, store, chat_files):
    from app.mcp.media_bodies import image_too_large

    user, connection = solo
    _asked, plan = chat_files
    plan[SIGNED.format(n=1)] = image_too_large()
    post = make_post(db, user, social_connection_id=connection.id)

    body = await _call(post_id=str(post.id), files=[_file(1)])

    assert body["status"] == "failed" and body["failed"][0]["code"] == "too_large"


async def test_the_same_bytes_twice_are_one_attachment(db, fake_redis, solo, store, chat_files):
    """A retried call (or the card after a chat file) must not double the image."""
    user, connection = solo
    _asked, plan = chat_files
    same = _fetched(seed=3)
    plan[SIGNED.format(n=1)] = same
    plan[SIGNED.format(n=2)] = same
    post = make_post(db, user, social_connection_id=connection.id)

    first = await _call(post_id=str(post.id), files=[_file(1)])
    again = await _call(post_id=str(post.id), files=[_file(2)])

    assert first["attached"][0].get("duplicate") is None
    assert again["attached"][0]["duplicate"] is True
    assert again["attached"][0]["id"] == first["attached"][0]["id"]
    assert len(rows(db, post)) == 1 and len(store["objects"]) == 1


async def test_a_duplicate_removed_since_is_attached_again(db, fake_redis, solo, store, chat_files):
    """The dedupe key outlives a removed row: it must not point at nothing."""
    from app.models.post_media import PostMedia

    user, connection = solo
    _asked, plan = chat_files
    same = _fetched(seed=4)
    plan[SIGNED.format(n=1)] = same
    plan[SIGNED.format(n=2)] = same
    post = make_post(db, user, social_connection_id=connection.id)
    first = await _call(post_id=str(post.id), files=[_file(1)])
    db.query(PostMedia).filter(PostMedia.id == first["attached"][0]["id"]).delete()
    db.flush()

    again = await _call(post_id=str(post.id), files=[_file(2)])

    assert again["attached"][0].get("duplicate") is None and len(rows(db, post)) == 1


async def test_refused_before_any_download_on_a_scheduled_post(db, fake_redis, solo, store, chat_files):
    user, connection = solo
    asked, _plan = chat_files
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")

    with pytest.raises(ToolError) as raised:
        await _call(post_id=str(post.id), files=[_file(1)])
    assert error(raised)["code"] == "conflict" and asked == []


async def test_refused_before_any_download_mid_publish(db, fake_redis, solo, store, chat_files):
    user, connection = solo
    asked, _plan = chat_files
    post = make_post(db, user, social_connection_id=connection.id)
    make_publish_task(db, user, post_id=post.id, connection=connection, status="pending")

    with pytest.raises(ToolError) as raised:
        await _call(post_id=str(post.id), files=[_file(1)])
    assert error(raised)["code"] == "delivery_publishing" and asked == []


async def test_a_missing_part_is_refused_before_any_download(db, fake_redis, solo, store, chat_files):
    user, connection = solo
    asked, _plan = chat_files
    post = make_post(db, user, social_connection_id=connection.id)
    make_post_media(db, post, user_id=user.id)

    with pytest.raises(ToolError):
        await _call(post_id=str(post.id), part=3, files=[_file(1)])
    assert asked == []
