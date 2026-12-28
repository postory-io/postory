"""A chat's or a link's file straight into the media library, no draft ("…"):
its ``asset_id`` is what the AI image and video tools take."""

from __future__ import annotations

import io

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import library_files_ops as files
from app.mcp import upload_card_ops as ops
from app.mcp.errors import McpFailure
from app.mcp.ratelimit import RateClass
from app.mcp.widgets import payloads as P
from app.models.media_asset import MediaAsset
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import encoded, error, store  # noqa: F401

pytestmark = pytest.mark.db


@pytest.fixture()
def owner(db, fake_redis, store, monkeypatch):
    user = make_user(db)
    as_caller(monkeypatch, db, user)
    db.commit()
    return user


def _fetched(monkeypatch, data: bytes):
    from app.mcp import media_fetch

    def fetch(url, **kwargs):
        return ops.card_fetch(io.BytesIO(data))(url, **kwargs)

    monkeypatch.setattr(media_fetch, "fetch_media", fetch)


async def _chat(**kwargs) -> dict:
    from app.mcp.tools_media_chat import attach_media_from_chat

    return await attach_media_from_chat(**kwargs)


async def test_a_chat_file_lands_in_the_library_once(db, owner, monkeypatch):
    _fetched(monkeypatch, encoded("PNG", (64, 48)))
    item = {"download_url": "https://files.example/a", "file_id": "f1", "file_name": "my mug.png"}
    body = await _chat(files=[item])
    assert body["status"] == "attached" and body["destination"] == "library"
    [saved] = body["attached"]
    asset = db.get(MediaAsset, __import__("uuid").UUID(saved["asset_id"]))
    assert asset.user_id == owner.id and asset.file_name == "my-mug.png" and saved["type"] == "image"
    again = await _chat(files=[item])
    assert again["attached"][0] == {**saved, "duplicate": True}


async def test_a_link_lands_in_the_library(db, owner, monkeypatch):
    from app.mcp.tools_media import attach_media_from_url

    _fetched(monkeypatch, encoded("PNG", (64, 48)))
    body = await attach_media_from_url(url="https://files.example/logo.png", alt_text=" A logo ")
    assert body["status"] == "saved" and "content_sha" not in body
    assert db.get(MediaAsset, __import__("uuid").UUID(body["asset"]["asset_id"])).alt_text == "A logo"


def test_every_picture_of_a_thread_is_named_as_just_added():
    """Twelve pictures for one thread were added in a card and the next listing named ten (call:9861)."""
    from app.mcp import upload_tokens

    grant = "t251-grant"
    for n in range(12):
        upload_tokens.remember_added(grant, f"asset-{n}", f"x-{n:02}.jpg")
    assert {name for _id, name in upload_tokens.just_added(grant)} == {f"x-{n:02}.jpg" for n in range(12)}


async def test_an_unknown_folder_is_refused_before_any_card(owner):
    with pytest.raises(ToolError) as raised:
        await _chat(folder="no such folder")
    refused = error(raised)
    assert refused["code"] == "media_folder_not_found" and refused["folders"] == []
    assert "leave folder out" in refused["hint"]  # it has none: no list to choose from


async def test_no_file_opens_a_card_that_fills_the_library(db, owner):
    """Claude hands no file over: the card's token names the library, and what it saved is told by asset_id."""
    body = await _chat()
    assert body["status"] == "awaiting_upload" and body["upload_card"] is True and "post_id" not in body
    payload = P.build_payload("attach_media_from_chat", body, {})
    assert payload["library"] is True and payload["state"] == "waiting" and payload["targets"] == []
    token = payload["upload"]["token"]
    assert token not in str(body)

    access = ops.authorize(token, RateClass.MEDIA)
    assert access.library and access.post_id is None and access.targets == ((None, 1),)
    landed = ops.upload(access, io.BytesIO(encoded("PNG", (64, 48))), "cup.png")
    asset = db.query(MediaAsset).filter(MediaAsset.user_id == owner.id).one()
    assert landed["media"]["id"] == str(asset.id) and asset.file_name == "cup.png"
    state = ops.state(ops.authorize(token, RateClass.READ))
    assert [m["id"] for m in state["media"]] == [str(asset.id)] and state["rules"] == files.RULES
    # claude.ai's model hears nothing a card says: its next listing names the file, by the user's own name for it,
    # the same bytes added again too (a duplicate keeps its old name and place in the list).
    from app.mcp.tools_media_library import list_media_library

    again = ops.upload(access, io.BytesIO(encoded("PNG", (64, 48))), "my cup again.png")
    assert again["media"]["id"] == str(asset.id)
    listed = await list_media_library(type="video")
    assert listed["just_added"] == [{"asset_id": str(asset.id), "type": "image", "added_as": "my cup again.png"}]
    # MCP deletes no library file.
    with pytest.raises(McpFailure):
        ops.remove(ops.authorize(token, RateClass.DELETE), asset.id)
    assert db.get(MediaAsset, asset.id) is not None
