"""Authorized archive image access, safe fetching and native MCP wire shape."""
import base64
import io
import json
from datetime import datetime, timezone

import httpx
import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from PIL import Image

from app.mcp import tools_post_media as media
from app.mcp.errors import McpFailure, error_body
from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.server import register_tools
from app.mcp.widgets import PAYLOAD_KEY, tool_ui_uri
from app.models.x_import import XImportedPost, XImportedReply
from tests.factories import make_user, make_x_connection
from tests.support.fakes.http import mock_http  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._caller import as_caller

URL = "https://cdn.bsky.app/img/feed_fullsize/plain/test.jpg"


def png():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def serve(monkeypatch):
    from app.utils import url_safety
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["93.184.216.34"])

    def install(handler):
        monkeypatch.setattr("app.mcp.media_fetch.pinned_transport_sync",
                            lambda pin: httpx.MockTransport(handler))
    return install


@pytest.mark.db
async def test_native_wire_and_authorization(db, monkeypatch, fake_redis, serve):
    owner, importer, outsider = make_user(db), make_user(db), make_user(db)
    connection = make_x_connection(db, owner)
    other = make_x_connection(db, outsider)
    row = XImportedPost(user_id=importer.id, social_connection_id=connection.id,
                        platform_post_id="123", text="hello", media_urls=[URL, URL + "?second"])
    db.add(row)
    db.flush()
    as_caller(monkeypatch, db, owner)
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(200, content=png(), headers={"content-type": "image/jpeg"})
    serve(handler)
    server = FastMCP("media-test", middleware=[StructuredContentStrip()])
    register_tools(server)
    async with Client(server) as client:
        tools = {t.name: t for t in await client.list_tools()}
        assert tools["get_post_media"].annotations.read_only_hint is True
        descriptor = tools["get_post_media"].model_dump(mode="json", by_alias=True)
        assert descriptor["_meta"]["ui"]["resourceUri"] == tool_ui_uri("get_post_media")
        assert descriptor["_meta"]["openai/outputTemplate"] == tool_ui_uri("get_post_media")
        result = await client.call_tool("get_post_media", {
            "post_id": "123", "connection_id": str(connection.id), "media_index": 1,
        })
        assert not result.is_error and result.structured_content is None
        assert [part.type for part in result.content] == ["text", "image"]
        assert result.content[1].mime_type == "image/png"
        assert base64.b64decode(result.content[1].data) == png()
        text_body = json.loads(result.content[0].text)
        assert text_body["media_url"] == URL + "?second"
        assert "link" in text_body["display_hint"]
        assert "Never replace it" in text_body["display_hint"]
        payload = result.meta[PAYLOAD_KEY]
        # Every card draws its times on the user's clock (`stamp_clock`).
        assert isinstance(payload.pop("tz"), str)
        payload.pop("region", None)
        assert payload == {
            "v": 1, "widget": "media", "mode": "post_image", "source_url": URL + "?second",
            "source_host": "cdn.bsky.app", "media_index": 1,
        }
        assert owner.email not in json.dumps(payload)
        assert requested == [URL + "?second"]
        for args, code in [
            ({"post_id": "123", "connection_id": str(other.id)}, "not_found"),
            ({"post_id": "missing"}, "not_found"),
            ({"post_id": "123", "media_index": 2}, "invalid_argument"),
        ]:
            denied = await client.call_tool("get_post_media", args, raise_on_error=False)
            assert denied.is_error and code in denied.content[0].text
        assert len(requested) == 1  # rejected before any network request
    as_caller(monkeypatch, db, owner, scopes=["postory:read"])
    with pytest.raises(ToolError, match="scope"):
        await media.get_post_media(post_id="123")
    assert len(requested) == 1


@pytest.mark.db
async def test_absence_account_selection_and_reply(db, monkeypatch, fake_redis, serve):
    user = make_user(db)
    # Explicit connect times: `created_at` defaults to the TRANSACTION clock,
    # identical for both rows, and the default account below is decided by
    # connection recency (no import runs here).
    conn = make_x_connection(
        db, user, created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)
    )
    as_caller(monkeypatch, db, user)
    row = XImportedReply(user_id=user.id, social_connection_id=conn.id,
                         platform_post_id="reply", parent_post_id="parent", media_urls=[])
    db.add(row)
    db.flush()
    with pytest.raises(ToolError, match="media_not_found"):
        await media.get_post_media(post_id="reply")
    row.media_urls = [URL]
    db.flush()
    serve(lambda req: httpx.Response(200, content=png()))
    assert (await media.get_post_media(post_id="reply")).content[1].type == "image"
    with pytest.raises(ToolError, match="not_found"):
        await media.get_post_media(post_id="parent")
    # The post id fixes the account, so a second account (and no
    # default) neither makes the unnamed call ask nor hides the post: every own
    # archive account is searched and the answer names the one that holds it.
    second = make_x_connection(
        db, user, platform_user_id="second", platform_username="second",
        created_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )
    unnamed = await media.get_post_media(post_id="reply")
    assert unnamed.content[1].type == "image"
    assert unnamed.structured_content["connection_id"] == str(conn.id)
    named = await media.get_post_media(post_id="reply", connection_id=str(conn.id))
    assert named.content[1].type == "image"
    # Naming the other account still scopes the lookup to it.
    with pytest.raises(ToolError, match="not_found"):
        await media.get_post_media(post_id="reply", connection_id=str(second.id))


@pytest.mark.db
async def test_a_draft_or_scheduled_post_id_is_not_found_and_says_where_its_media_is(db, monkeypatch, fake_redis):
    """A Postory post id (a draft, a scheduled post) is no
    imported post; the refusal names get_draft. Someone else's gets no hint."""
    from tests.factories import make_post

    user, other = make_user(db), make_user(db)
    conn = make_x_connection(db, user)
    draft = make_post(db, user, content="a draft", social_connection_id=conn.id)
    theirs = make_post(db, other, content="theirs")
    db.flush()
    as_caller(monkeypatch, db, user)
    with pytest.raises(ToolError) as raised:
        await media.get_post_media(post_id=str(draft.id))
    body = json.loads(str(raised.value))
    assert body["code"] == "not_found" and "get_draft" in body["hint"]
    with pytest.raises(ToolError) as raised:
        await media.get_post_media(post_id=str(theirs.id))
    assert "hint" not in json.loads(str(raised.value))


@pytest.mark.parametrize("case,code", [
    ("redirect", "private_address"), ("timeout", "unreachable_url"),
    ("html", "unsupported_media_type"), ("size", "too_large"),
    ("video", "unsupported_media_type"), ("missing", "unreachable_url"),
])
def test_safe_image_fetch(serve, case, code):
    from app.services.media import MAX_IMAGE_SIZE

    def handler(request):
        if case == "redirect":
            return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})
        if case == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if case == "html":
            return httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})
        if case == "size":
            return httpx.Response(200, content=png(), headers={"content-length": str(MAX_IMAGE_SIZE + 1)})
        if case == "video":
            return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 80)
        return httpx.Response(404)
    serve(handler)
    with pytest.raises(McpFailure) as raised:
        media._fetch_image(URL)
    assert error_body(raised.value)["code"] == code


@pytest.mark.db
async def test_received_urls_and_native_image(db, monkeypatch, fake_redis, serve):
    from tests.unit.mcp.test_mcp_received_replies import _received
    from app.mcp.tools_received import list_received_replies
    user = make_user(db)
    conn = make_x_connection(db, user)
    as_caller(monkeypatch, db, user)
    row = _received(db, conn, "123", hours=1)
    row.media_urls = [URL]
    db.flush()
    serve(lambda req: httpx.Response(200, content=png()))
    body = await list_received_replies()
    assert body["media_note"] == media.MEDIA_NOTE
    item = body["items"][0]
    assert item["media_urls"] == row.media_urls
    pointer = item["media_view"]
    assert pointer["tool"] == "get_post_media"
    assert (await media.get_post_media(**pointer["arguments"])).content[1].type == "image"


def _expired_instagram_post(db, monkeypatch):
    from datetime import timedelta
    from tests.factories import make_connection

    user = make_user(db)
    conn = make_connection(db, user, platform="instagram")
    as_caller(monkeypatch, db, user)
    stamp = int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp())
    dead = f"https://scontent.cdninstagram.com/v/a.jpg?oe={stamp:X}"
    row = XImportedPost(user_id=user.id, social_connection_id=conn.id, platform_post_id="ig1", media_urls=[dead])
    db.add(row)
    db.flush()
    return row


@pytest.mark.db
async def test_an_expired_instagram_link_is_read_fresh_and_served(db, monkeypatch, fake_redis, serve, mock_http):
    row = _expired_instagram_post(db, monkeypatch)
    fresh = "https://scontent.cdninstagram.com/v/b.jpg"
    mock_http.get(host="graph.instagram.com", path__regex=r"/ig1$").respond(
        json={"media_type": "IMAGE", "media_url": fresh})
    requested = []
    serve(lambda req: requested.append(req) or httpx.Response(200, content=png()))
    result = await media.get_post_media(post_id="ig1")
    assert result.structured_content["media_url"] == fresh and result.content[1].type == "image"
    assert [r.url.path for r in requested] == ["/v/b.jpg"]
    db.refresh(row)
    assert row.media_urls == [fresh]


@pytest.mark.db
async def test_an_expired_instagram_link_with_no_fresh_one_names_instagram(db, monkeypatch, fake_redis, serve, mock_http):
    _expired_instagram_post(db, monkeypatch)
    mock_http.get(host="graph.instagram.com").respond(400, json={"error": {"code": 100}})
    requested = []
    serve(lambda req: requested.append(req) or httpx.Response(200, content=png()))
    with pytest.raises(ToolError, match="Instagram gave no fresh one") as raised:
        await media.get_post_media(post_id="ig1")
    assert "media_expired" in str(raised.value) and requested == []


def test_archive_pointer_preserves_urls():
    from types import SimpleNamespace
    from app.services.x_import_items import _item
    row = SimpleNamespace(social_connection_id="account", provisional=False, platform_post_id="123")
    item = _item(row, lambda r: {"id": "123", "media_urls": [URL], "text": "hello"})
    assert item["media_urls"] == [URL]
    assert item["media_view"]["arguments"] == {"post_id": "123", "connection_id": "account"}


def test_media_note_once_per_response_only_with_media():
    pointer = {"tool": "get_post_media", "arguments": {"post_id": "1", "connection_id": "a"}}
    body = media.add_media_note({"items": [{"id": "0"}, {"id": "1", "media_view": pointer},
                                           {"id": "2", "media_view": pointer}]})
    assert body["media_note"] == media.MEDIA_NOTE
    assert len(media.MEDIA_NOTE) <= 250 and media.MEDIA_NOTE.isascii()
    assert "get_post_media" in media.MEDIA_NOTE and "refresh" in media.MEDIA_NOTE
    # search_replies_by_parent: the pointer sits on a nested reply.
    nested = media.add_media_note({"items": [{"parent": {"id": "p"},
                                              "replies": [{"id": "1", "media_view": pointer}]}]})
    assert nested["media_note"] == media.MEDIA_NOTE
    for bare in ({"items": [{"id": "0", "replies": [{"id": "1"}]}]}, {"items": []}):
        assert "media_note" not in media.add_media_note(bare)
    # On a POST item `replies` is the reply count: an int is not a nested list
    # (list_posts raised TypeError on every text post with a reply).
    assert "media_note" not in media.add_media_note({"items": [{"id": "0", "replies": 3}]})
    counted = media.add_media_note({"items": [{"id": "0", "replies": 3},
                                              {"id": "1", "replies": 0, "media_view": pointer}]})
    assert counted["media_note"] == media.MEDIA_NOTE
