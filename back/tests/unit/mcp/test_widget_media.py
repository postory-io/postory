"""The media card: what it receives for the library and a saved file — an allowlist built from the tool's own dict, never the dict.

Each line here is a hole that would open silently if it broke:

* every key is on the card's allowlist; no id but through ``links.*`` (from a
  UUID-validated id), no token;
* an image URL survives only on an origin the card's CSP allows; a refused one
  is marked ``preview: "blocked"`` (the card draws a labelled placeholder);
* the grid is bounded, a row with no UUID id is dropped, an audio file has no src;
* ``get_post_media`` keeps its verified-source rule;
* the media card's mutating hosts are display-only; over the wire the model's
  ``content`` is the full JSON as before and the card's ``_meta`` the payload.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import Client, FastMCP

from app.config import settings
from app.mcp import links
from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.widgets import DISPLAY_ONLY_TOOLS, PAYLOAD_KEY, TOOL_WIDGET, WIDGETS, tool_registration, widget_result
from app.mcp.widgets import payloads as P
from app.mcp.widgets import payloads_media as M
from app.mcp.widgets.dev import cards_media
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture imports)

MEDIA = "https://media.postory.test"
BSKY_MEDIA = "https://cdn.bsky.app/img/feed_fullsize/plain/test.jpg"
FOLDER = {"id": "0d000000-0000-4000-8000-000000000001", "name": "Spring <b>launch</b>"}
POST = "0b000000-0000-4000-8000-0000000000e1"


@pytest.fixture()
def media_origin(monkeypatch):
    """Postory's media on an https origin, so the card's CSP lists it."""
    monkeypatch.setattr(settings, "r2_public_url", MEDIA + "/bucket")
    monkeypatch.setattr(settings, "mcp_card_media_origins", "")


def _row(n: int, **extra) -> dict:
    row = {"id": f"0f000000-0000-4000-8000-0000000000{n:02d}", "file_name": f"f{n}.jpg", "type": "image",
           "mime_type": "image/jpeg", "size_bytes": 1000 + n, "width": 10, "height": 8,
           "used_in_posts": n % 3, "url": f"{MEDIA}/bucket/u/library/{n}.jpg",
           "created_at": "2026-11-18T09:00:00Z"}
    row.update(extra)
    return row


def _keys(payload: dict, allowed) -> None:
    assert set(payload) <= set(allowed), set(payload) - set(allowed)


# --------------------------------------------------------------------------- #
# The card and its hosts
# --------------------------------------------------------------------------- #
def test_the_media_card_hosts_its_tools_and_the_writes_are_display_only():
    spec = WIDGETS["media"]
    assert spec.tools == ("get_post_media", "list_media_library", "save_media_to_library", "save_video_frame",
                          "edit_audio", "put_image_on_background")
    assert spec.display_only == ("save_media_to_library", "save_video_frame", "edit_audio", "put_image_on_background")
    assert not spec.connect
    for tool in spec.tools:
        assert TOOL_WIDGET[tool] is spec
        app, meta = tool_registration(tool)
        assert app["resourceUri"] == meta["openai/outputTemplate"] == spec.uri
        assert ("visibility" in app) == (tool in spec.display_only), tool
    assert {"save_video_frame", "save_media_to_library"} <= DISPLAY_ONLY_TOOLS
    assert set(P.BUILDERS) >= set(spec.tools)


# --------------------------------------------------------------------------- #
# library
# --------------------------------------------------------------------------- #
def test_a_library_page_is_tiles_on_the_allowlist(media_origin):
    body = {
        "items": [
            _row(1, folder=FOLDER, alt_text="Cups <i>on</i> a shelf"),
            _row(2, url="https://evil.example/2.jpg"),
            _row(3, type="video", mime_type="video/mp4", duration_seconds=27.44, url=f"{MEDIA}/bucket/v.mp4"),
            _row(4, url=f"{MEDIA}:8443/bucket/4.jpg"),
            {"id": "not-a-uuid", "file_name": "x.jpg", "url": f"{MEDIA}/bucket/x.jpg"},
        ],
        "has_more": True, "next_cursor": "c", "total": 31,
        "usage": {"files": 31, "bytes": 9, "max_bytes": 1, "over_limit": True},
        "folders": [FOLDER, {"id": "bad", "name": "No id"}],
    }
    payload = P.build_payload("list_media_library", body, {"folder": "spring <b>launch</b>", "q": " cups "})
    _keys(payload, M.LIBRARY_KEYS)
    assert payload["mode"] == "library" and payload["widget"] == "media"
    assert payload["total"] == 31 and payload["more"] == 27 and payload["has_more"] is True
    assert payload["over_limit"] is True and payload["q"] == "cups"
    assert payload["link"] == links.media_library_url()
    assert payload["folders"] == [{"name": "Spring <b>launch</b>"}]
    assert payload["folder"] == {"name": "Spring <b>launch</b>"}
    files = payload["files"]
    assert len(files) == 4  # the row with no UUID id is dropped
    for tile in files:
        _keys(tile, M.TILE_KEYS)
        assert "id" not in tile and "url" not in tile
    one, evil, video, port = files
    assert one["src"] == f"{MEDIA}/bucket/u/library/1.jpg" and "preview" not in one
    assert one["alt"] == "Cups <i>on</i> a shelf"  # raw: the card sets textContent
    assert one["folder"] == {"name": "Spring <b>launch</b>"}
    assert evil["preview"] == "blocked" and "src" not in evil
    assert port["preview"] == "blocked" and "src" not in port
    assert video["type"] == "video" and video["src"] == f"{MEDIA}/bucket/v.mp4" and "preview" not in video
    assert video["duration_seconds"] == 27.4
    dumped = json.dumps(payload)
    assert "next_cursor" not in dumped and "evil.example" not in dumped and "not-a-uuid" not in dumped


def test_an_audio_file_is_its_name_with_no_picture(media_origin):
    """A voice was drawn as a broken picture: no src, the card draws its file face."""
    voice = _row(1, type="audio", mime_type="audio/mpeg", duration_seconds=9.0, url=f"{MEDIA}/bucket/a.mp3")
    [tile] = P.build_payload("list_media_library", {"items": [voice], "total": 1}, {})["files"]
    assert tile["type"] == "audio" and "src" not in tile and "preview" not in tile


def test_a_library_page_is_bounded_and_names_root_and_ids(media_origin):
    rows = [_row(n % 100) for n in range(80)]
    payload = P.build_payload("list_media_library", {"items": rows, "has_more": True, "total": 80}, {})
    assert len(payload["files"]) == M.TILES_MAX == 60 and payload["more"] == 20
    assert "folder" not in payload and "folders" in payload
    root = P.build_payload("list_media_library", {"items": [], "has_more": False, "total": 0}, {"folder": "ROOT"})
    assert root["folder"] == {"root": True} and root["files"] == [] and root["more"] == 0
    by_id = P.build_payload("list_media_library", {"items": [_row(1, folder=FOLDER)], "total": 1},
                            {"folder": FOLDER["id"].upper()})
    assert by_id["folder"] == {"name": FOLDER["name"]}


# --------------------------------------------------------------------------- #
# saved, post image
# --------------------------------------------------------------------------- #
def test_a_saved_file_is_one_tile(media_origin):
    body = {"asset": _row(1, folder=FOLDER), "duplicate": True, "usage": {"files": 1}}
    payload = P.build_payload("save_media_to_library", body, {"media_id": "m", "folder": "x"})
    _keys(payload, M.SAVED_KEYS)
    assert payload["mode"] == "saved" and payload["duplicate"] is True
    assert payload["file"]["src"] == f"{MEDIA}/bucket/u/library/1.jpg" and "id" not in payload["file"]
    assert P.build_payload("save_media_to_library", {"asset": {"id": "x"}}, {}) is None
    # A video's still nobody kept: no "saved", no way to a library that has not got it.
    still = P.build_payload("save_video_frame", {"asset": {**_row(1), "temporary": True}, "duplicate": False}, {})
    _keys(still, M.SAVED_KEYS)
    assert still["temporary"] is True and "link" not in still


def test_the_post_image_only_carries_an_exact_csp_source():
    body = {
        "media_url": BSKY_MEDIA, "media_index": 1,
        "post_id": "123", "display_hint": "model-only", "acting_as": {"postory": "owner@example.com"},
    }
    payload = P.build_payload("get_post_media", body, {"post_id": "123"})
    assert set(payload) == set(P.MEDIA_KEYS)
    assert payload == {
        "v": P.PAYLOAD_VERSION, "widget": "media", "mode": "post_image", "source_url": BSKY_MEDIA,
        "source_host": "cdn.bsky.app", "media_index": 1,
    }
    assert "owner@example.com" not in json.dumps(payload)
    for unsafe in (
        "https://cdn.bsky.app.evil.test/a.jpg",
        "https://evil.test\\@cdn.bsky.app/a.jpg",
        "https://evil.test@cdn.bsky.app/a.jpg",
        "https://cdn.bsky.app:443/a.jpg",
        "http://cdn.bsky.app/a.jpg",
        "https://example.test/a.jpg",
        "https://cdn.bsky.app/" + "a" * 2049,
    ):
        refused = P.build_payload("get_post_media", {**body, "media_url": unsafe}, None)
        assert refused["source_url"] is None and refused["source_host"] is None, unsafe
    blocked = P.build_payload("get_post_media", {**body, "confirmation_token": "SECRET"}, None)
    assert blocked == payload  # the allowlist drops unrelated and forbidden input
    assert "SECRET" not in json.dumps(blocked)


# --------------------------------------------------------------------------- #
# The harness states
# --------------------------------------------------------------------------- #
def test_the_harness_draws_every_state_through_the_real_builder():
    from app.mcp.widgets.dev.harness import call_result, error_result, page

    states, calls = cards_media.states(call_result, error_result)
    assert calls == {}
    meta = {name: (s["result"] or {}).get("_meta", {}).get(PAYLOAD_KEY) for name, s in states.items()}
    assert meta["full"]["mode"] == "library" and len(meta["full"]["files"]) == 8
    assert meta["raw fallback (library, no _meta)"] is None
    assert meta["post image (blocked origin)"]["source_url"] is None
    # The gallery swap is undone after the states are built.
    assert M._image_src(cards_media.FIXTURE_ORIGIN + "/library/spring-1.jpg") is None
    html = page("media")
    assert "Postory media" in html and "Spring launch" in html


# --------------------------------------------------------------------------- #
# Over the wire, on the real tools
# --------------------------------------------------------------------------- #
def _server() -> FastMCP:
    from app.mcp.server import register_tools

    server = FastMCP("widget-media-test", middleware=[StructuredContentStrip()])
    register_tools(server)
    return server


@pytest.mark.db
async def test_the_library_and_an_image_in_it_over_the_wire(db, fake_redis, store, monkeypatch, media_origin):
    from decimal import Decimal

    from app.mcp import tools_images
    from app.services.images import generate, jobs
    from app.services.media_library_folders import create_folder
    from tests.factories import make_credit_purchase, make_user, make_x_connection
    from tests.unit.mcp._caller import as_caller

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    folder = create_folder(db, user.id, None, "Launch")
    db.commit()
    monkeypatch.setattr(generate, "call_provider", lambda prompt, model, aspect, **kw: generate.ProviderImage(
        data=encoded("PNG", (64, 48)), cost_usd=Decimal("0.0391")))
    monkeypatch.setattr("app.tasks.images.generate_image.delay", lambda gid, **kw: None)
    monkeypatch.setattr(tools_images, "WAIT_S", 0)

    async with Client(_server()) as client:
        quote = await client.call_tool("generate_image", {"prompt": "a lime", "folder": "launch"})
        token = json.loads(quote.content[0].text)["confirmation_token"]
        started = await client.call_tool("generate_image", {"confirmation_token": token})
        jobs.run_generation(db, json.loads(started.content[0].text)["generation_id"])

        listed = await client.call_tool("list_media_library", {"folder": "Launch"})
        grid = listed.meta[PAYLOAD_KEY]
        assert grid["mode"] == "library" and grid["folder"] == {"name": "Launch"}
        rows = json.loads(listed.content[0].text)["items"]
        assert [t["name"] for t in grid["files"]] == [i["file_name"] for i in rows] and len(rows) == 1
        assert grid["files"][0]["src"] == rows[0]["url"] and folder.name == "Launch"


# --------------------------------------------------------------------------- #
# a tile the chat cannot load is a quiet file face, not an error
# --------------------------------------------------------------------------- #
def test_a_stale_dev_origin_gets_no_src_and_the_tile_draws_a_file_face(media_origin):
    """The worktree walk's 16 blank tiles: rows saved while the stack's public
    URL was ``http://minio.dev.localhost:9100`` (not https, not on the card's
    CSP). The builder drops such a URL; the card draws the file's type."""
    stale = _row(1, url="http://minio.dev.localhost:9100/postory-media/u/library/1.jpg", file_name="Chat photo.jpg")
    [tile] = P.build_payload("list_media_library", {"items": [stale], "total": 1}, {})["files"]
    assert "src" not in tile and tile["name"] == "Chat photo.jpg"
    from pathlib import Path

    card = (Path(M.__file__).parent / "templates" / "media.html").read_text()
    tile_code = card[card.index("function tile(f, opts)"):card.index("function chip(")]
    assert "NO_PREVIEW" not in tile_code and tile_code.count("fileFace(f.name)") == 2
    face = card[card.index("function fileFace(name)"):card.index("function tile(f, opts)")]
    assert 'icon("image")' in face and "toUpperCase()" in face and "blocked" not in face
