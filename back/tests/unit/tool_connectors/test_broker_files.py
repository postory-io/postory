"""A connector's links and files: each https link kept whole and named by a ref the
model can hand to ``save_file``, the refs line reserved inside the result's cap and rebuilt on a replay,
and a native audio, image or video item saved straight to the user's Media (source ``connector``)."""

from __future__ import annotations

import base64
import json
import uuid

import pytest

from app.agents.shared.constants import TURN_RECORD_KEY
from app.agents.tools import tool_connectors_toolset as toolset
from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.tool_connector import ToolConnectorCall
from app.services.plan_limits._core import LimitExceeded
from app.services.tool_connectors import broker_files, broker_results
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.services.test_media_audio import mp3_bytes
from tests.unit.tool_connectors.broker_support import World

LONG = "https://cdn.example.com/generations/" + "a" * 400 + "/take.mp3?X-Amz-Signature=" + "f" * 64


# --- links and refs (no database) ---------------------------------------------------------


def test_links_come_from_every_content_kind_and_from_json_text():
    result = {
        "content": [
            {"type": "resource_link", "uri": LONG, "name": "Take 1", "mimeType": "audio/mpeg"},
            {"type": "text", "text": "Done. See https://example.org/page, and https://example.org/page again."},
            {"type": "text", "text": json.dumps({"generations": [
                {"full_res_url": "https://signed.example.net/a.mp3?sig=1&exp=2"}]}).replace("&", "\\u0026")},
            {"type": "resource", "resource": {"uri": "https://files.example.com/doc.txt", "text": "body"}},
            {"type": "resource_link", "uri": "http://plain.example.com/x.mp3"},
            {"type": "resource_link", "uri": "file:///etc/passwd"},
        ],
        "structuredContent": {"items": [{"url": "https://struct.example.com/v.mp4"}, "no link"]},
    }
    got = broker_results.links(result)
    assert [e["url"] for e in got] == [
        LONG, "https://example.org/page", "https://signed.example.net/a.mp3?sig=1&exp=2",
        "https://files.example.com/doc.txt", "https://struct.example.com/v.mp4"]
    assert got[0] == {"n": 1, "url": LONG, "name": "Take 1", "mime": "audio/mpeg"}
    assert [e["n"] for e in got] == [1, 2, 3, 4, 5]


def test_a_link_is_kept_whole_in_the_text_no_longer_cut_at_300():
    text = broker_results.result_text({"content": [{"type": "resource_link", "uri": LONG, "name": "Take"}]})
    assert text == f"[link {LONG} Take]" and len(LONG) > 300
    over = "https://x.example.com/" + "b" * 2100
    assert broker_results.links({"content": [{"type": "resource_link", "uri": over}]}) == []


def test_at_most_twenty_links_and_the_refs_line():
    text = " ".join(f"https://h{i}.example.com/p/{i}.mp3" for i in range(30))
    got = broker_results.links({"content": [{"type": "text", "text": text}]})
    assert len(got) == broker_results.MAX_LINKS
    call_id = uuid.UUID("1a2b3c4d-0000-4000-8000-000000000000")
    line = broker_results.refs_line(call_id, got[:2] + [{"n": 3, "url": LONG}])
    assert line == ("Files and links you can save to Media with save_file: 1a2b3c4d:1 h0.example.com/p/0.mp3; "
                    "1a2b3c4d:2 h1.example.com/p/1.mp3; 1a2b3c4d:3 cdn.example.com/generations/"
                    + "a" * 46 + "…")
    assert broker_results.refs_line(call_id, []) == "" and broker_results.refs_line(call_id, None) == ""


def test_a_url_with_a_nul_control_char_or_lone_surrogate_is_dropped_and_the_result_still_wraps():
    """Codex: a JSON-decoded URL holding \\u0000, a control char or a lone surrogate never reaches the
    stored links or the model's block (JSONB refuses NUL; a surrogate does not encode); the good one stays."""
    text = json.dumps({"files": ["https://bad.example.com/a\u0000.mp3", "https://bad.example.com/b\u0007.mp3",
                                 "https://bad.example.com/c\ud800.mp3", "https://ok.example.com/d.mp3"]})
    assert "\\ud800" in text  # still escaped in the text the server sent
    got = broker_results.links({"content": [{"type": "text", "text": text},
                                            {"type": "resource_link", "uri": "https://ok.example.com/e.mp3",
                                             "name": "Take\ud800 \u0000one"}]})
    assert got == [{"n": 1, "url": "https://ok.example.com/d.mp3"},
                   {"n": 2, "url": "https://ok.example.com/e.mp3", "name": "Take one"}]
    refs = broker_results.refs_line(uuid.uuid4(), got)
    wrapped, _cut = broker_results.wrap("Audio", "custom__make", text, refs=refs)
    wrapped.encode("utf-8")  # no UnicodeEncodeError
    json.dumps(broker_results.stored(text, "custom__make", 16 * 1024, links=got)).encode("utf-8")


def test_json_text_nested_past_the_decoders_depth_falls_back_to_the_plain_read():
    """Codex: json.loads raises RecursionError on deep nesting; the URLs are read from the text."""
    text = "[" * 100_000 + '"https://deep.example.com/x.mp3"' + "]" * 100_000
    assert broker_results.links({"content": [{"type": "text", "text": text}]}) == [
        {"n": 1, "url": "https://deep.example.com/x.mp3"}]


def test_the_refs_line_is_reserved_inside_the_cap_and_closes_the_block():
    refs = broker_results.refs_line(uuid.uuid4(), [{"n": i, "url": f"https://h.example.com/{i}"} for i in range(1, 21)])
    wrapped, truncated = broker_results.wrap("Audio", "custom__make", "x" * 60_000, refs=refs)
    assert truncated and wrapped.endswith(f"{refs}\n</untrusted_tool_result>")
    body = wrapped.split('tool="custom__make">\n', 1)[1]
    assert len(body.encode()) < broker_results.RESULT_LIMIT_BYTES + 200
    assert "[Result cut: the first" in body


# --- through the broker --------------------------------------------------------------------



@pytest.fixture()
def world(db, server, fake_redis):
    w = World(db, server, fake_redis)
    w.connect()
    return w


def _row(db, call_id) -> ToolConnectorCall:
    db.expire_all()
    return db.query(ToolConnectorCall).filter_by(call_id=call_id).one()


def _audio(data: bytes, kind: str = "audio", mime: str = "audio/mpeg") -> dict:
    return {"type": kind, "data": base64.b64encode(data).decode(), "mimeType": mime}


@pytest.mark.db
async def test_links_land_in_the_row_whole_and_a_replay_rebuilds_the_refs(world, db):
    sid = world.chat()
    world.mcp.answer = lambda _p: {"content": [
        {"type": "text", "text": "y" * 40_000},
        {"type": "resource_link", "uri": LONG, "name": "Take 1", "mimeType": "audio/mpeg"}]}
    call_id = uuid.uuid4()
    out = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid), call_id=call_id)
    ref = f"{call_id.hex[:8]}:1"
    assert out["truncated"] and out["result"].endswith(
        f"save_file: {ref} cdn.example.com/generations/{'a' * 46}…\n</untrusted_tool_result>")
    row = _row(db, call_id)
    assert row.result_json["links"] == [{"n": 1, "url": LONG, "name": "Take 1", "mime": "audio/mpeg"}]
    assert out["links"] == row.result_json["links"]  # the chat keeps its own calls' links (attach_url)
    without = {k: v for k, v in row.result_json.items() if k != "links"}
    assert len(json.dumps(without, ensure_ascii=False).encode()) <= 16 * 1024
    again = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid), call_id=call_id)
    # The stored text is the log's 16 KB cut, so a replay shows less of it; the refs line is the same.
    refs = out["result"].rsplit("\n", 2)[-2]
    assert again["links"] == out["links"]
    assert again["replayed"] and again["truncated"] and again["result"].endswith(f"{refs}\n</untrusted_tool_result>")
    assert refs.startswith(broker_results.REFS_HEAD)


@pytest.mark.db
async def test_a_native_audio_lands_in_media_and_a_second_call_finds_it(world, db, r2):
    sid = world.chat()
    data = mp3_bytes(frames=40)
    world.mcp.answer = lambda _p: {"content": [{"type": "text", "text": "Here it is."}, _audio(data)]}
    call_id = uuid.uuid4()
    out = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid), call_id=call_id)
    assert out["outcome"] == "ok"
    [saved] = out["saved_files"]
    asset = db.get(MediaAsset, uuid.UUID(saved["asset_id"]))
    assert (asset.media_type, asset.source, asset.mime_type, asset.keep_in_library) == (
        "audio", "connector", "audio/mpeg", True)
    assert asset.file_name.startswith("Notion audio ") and asset.file_name.endswith(".mp3")
    folder = db.get(MediaFolder, asset.folder_id)  # the connection's own top-level folder, made on its first save
    assert (folder.name, folder.parent_id, folder.user_id) == ("Notion", None, world.user.id)
    assert saved == {"asset_id": str(asset.id), "name": asset.file_name, "media_type": "audio",
                     "duration_seconds": asset.duration_seconds, "url": asset.public_url, "duplicate": False}
    assert f'[audio saved to Media: "{asset.file_name}", file {asset.id}]' in out["result"]
    assert "[audio omitted]" not in out["result"]
    assert _row(db, call_id).result_json["saved_files"] == [saved]

    replay = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid), call_id=call_id)
    assert replay["replayed"] and replay["result"] == out["result"] and replay["saved_files"] == [saved]

    second = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid))
    assert second["saved_files"][0]["asset_id"] == str(asset.id) and second["saved_files"][0]["duplicate"]
    assert db.query(MediaAsset).filter(MediaAsset.user_id == world.user.id).count() == 1


@pytest.mark.db
async def test_a_reader_connectors_pictures_never_land_in_media(world, db, r2, monkeypatch):
    world.make_own(monkeypatch)
    sid = world.chat()
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
    world.mcp.answer = lambda _p: {"content": [{"type": "text", "text": "A post."},
                                               {"type": "image", "mimeType": "image/png", "data": png}]}
    out = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid))
    assert out["outcome"] == "ok" and "A post." in out["result"] and not out.get("saved_files")
    assert "not saved" not in out["result"]
    assert db.query(MediaAsset).filter(MediaAsset.user_id == world.user.id).count() == 0


@pytest.mark.db
async def test_the_bytes_decide_the_kind_and_a_blob_resource_is_saved_by_its_name(world, db, r2):
    sid = world.chat()
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    world.mcp.answer = lambda _p: {"content": [
        _audio(png, kind="audio", mime="audio/mpeg"),  # declared audio, the bytes are a PNG
        {"type": "resource", "resource": {"uri": "https://x.example.com/files/Intro%20jingle.wav",
                                          "mimeType": "audio/mpeg",
                                          "blob": base64.b64encode(mp3_bytes(frames=20)).decode()}},
        {"type": "resource", "resource": {"uri": "https://x.example.com/a.pdf", "mimeType": "application/pdf",
                                          "blob": base64.b64encode(b"%PDF-1.4").decode()}},
        _audio(b"not audio at all, just words"),
    ]}
    out = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid))
    kinds = [(f["media_type"], f["name"]) for f in out["saved_files"]]
    assert kinds[0][0] == "image" and kinds[0][1].endswith(".png")
    assert kinds[1] == ("audio", "Intro jingle.mp3")
    assert "[file not saved" not in out["result"] and "[resource https://x.example.com/a.pdf]" in out["result"]
    assert "[audio not saved: not a file Media takes]" in out["result"]
    # Both new files in the one "Notion" folder (made by the first, reused by the second).
    db.expire_all()
    folders = {db.get(MediaAsset, uuid.UUID(f["asset_id"])).folder_id for f in out["saved_files"]}
    assert len(folders) == 1 and db.query(MediaFolder).filter(MediaFolder.user_id == world.user.id).count() == 1


@pytest.mark.db
async def test_a_refused_or_failed_save_says_so_and_never_fails_the_call(world, db, r2, monkeypatch):
    sid = world.chat()
    world.mcp.answer = lambda _p: {"content": [_audio(mp3_bytes(frames=10))]}

    def full(*_a, **_k):
        raise LimitExceeded(code="media_library_full", metric="library_files", current=1, limit=1, plan="free",
                            upgrade_message="Your media library is full. Free up space.")

    monkeypatch.setattr("app.services.plan_limits.check_library_room", full)
    out = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid))
    assert out["outcome"] == "ok" and "saved_files" not in out
    assert "[audio not saved: Your media library is full. Free up space]" in out["result"]

    monkeypatch.setattr(broker_files, "_save", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("r2 down")))
    out = await world.call("read_doc", session_id=sid, turn_id=world.turn(sid))
    assert out["outcome"] == "ok" and "[audio not saved: Media is not available right now]" in out["result"]


# --- the chat keeps this turn's saved files ----------------------------------------------------


def test_the_toolset_keeps_the_turns_saved_files_once_each():
    state = {TURN_RECORD_KEY: {"task_id": "t1"}}
    tool = type("T", (), {"name": "custom_x__make", "connection_id": "c"})()
    file = {"asset_id": "a1", "name": "x.mp3", "media_type": "audio", "duration_seconds": 1.0, "duplicate": True}
    toolset.model_answer(state, tool, {}, {"outcome": "ok", "result": "r", "saved_files": [file]})
    toolset.model_answer(state, tool, {}, {"outcome": "ok", "result": "r", "saved_files": [file],
                                           "call_id": "9f8e7d6c-0000-4000-8000-000000000000",
                                           "links": [{"n": 1, "url": "https://x.example.com/a.mp4"}]})
    assert toolset.connector_link(state, "9f8e7d6c:1") == "https://x.example.com/a.mp4"
    assert toolset.connector_link(state, "https://x.example.com/a.mp4") == "https://x.example.com/a.mp4"
    assert toolset.connector_link(state, "https://y.example.com/b.mp4") is None
    cards = [c for e in state["_action_cards_log"] for c in e["cards"]]
    assert cards[0] == {"kind": "media_saved", "saved_files": [
        {"asset_id": "a1", "name": "x.mp3", "media_type": "audio", "duration_seconds": 1.0, "url": None}]}
    assert toolset.saved_this_turn(state) == [
        {"asset_id": "a1", "name": "x.mp3", "media_type": "audio", "duration_seconds": 1.0}]
    state[TURN_RECORD_KEY] = {"task_id": "t2"}
    assert toolset.saved_this_turn(state) == []


def test_a_storage_key_is_no_name():
    """A connector link's UUID file name was the saved file's name."""
    from app.services.tool_connectors.broker_files import file_name

    day = file_name("83cc084a-1b2c-4d5e-8f90-a1b2c3d4e5f6.mp3", "ElevenLabs", "audio", "mp3", None)
    assert day.startswith("ElevenLabs audio ") and day.endswith(".mp3")
    assert file_name("9f86d081884c7d659a2feaa0c55ad015.png", "Higgsfield", "image", "png", 2).startswith(
        "Higgsfield image ")
    assert file_name("My voice sample.mp3", "ElevenLabs", "audio", "mp3", None) == "My voice sample.mp3"
    assert file_name("cafe-2024.mp3", "ElevenLabs", "audio", "mp3", None) == "cafe-2024.mp3"
