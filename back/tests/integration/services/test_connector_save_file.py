"""The chat's ``save_file`` through the database and the moto fake of R2: a connector
link's ref resolved only among this user's calls of this chat, the file saved to Media (source connector),
one deduplicated to an OLDER library file still found by the next library read of the turn and attached
to a Mastodon post, a private address refused in a plain line, and the batch's checks."""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.agent_v2 import library_save_file as lsf
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.executor import depends_on
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.shared.constants import TURN_RECORD_KEY
from app.agents.tools.tool_connectors_toolset import keep_links, keep_saved, saved_this_turn
from app.mcp.media_bodies import FetchedAudio
from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.post_media import PostMedia
from app.models.tool_connector import ToolConnectorCall
from tests.factories import make_post, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.unit.services.test_media_audio import mp3_bytes

pytestmark = pytest.mark.integration

URL = "https://storage.example.com/eleven-public-prod/voices/abc/preview.mp3"


def _call(db, user, session_id: str, links: list[dict]) -> uuid.UUID:
    call_id = uuid.uuid4()
    db.add(ToolConnectorCall(user_id=user.id, call_id=call_id, session_id=session_id, turn_id="t0",
                             connection_name="ElevenLabs", tool="get_voices", kind="read", decision="auto",
                             status="ok", result_json={"text": "{}", "bytes": 2, "tool": "x", "links": links}))
    db.commit()
    return call_id


def _ref(call_id: uuid.UUID, n: int = 1) -> str:
    return f"{call_id.hex[:8]}:{n}"


@pytest.fixture()
def fetched(monkeypatch):
    """The guarded download answers these bytes as an MP3 (no network)."""
    data = mp3_bytes(frames=40)

    def fetch(url, video_cap):
        assert url == URL and isinstance(video_cap, int)
        return FetchedAudio(file=io.BytesIO(data), size=len(data), mime="audio/mpeg", ext="mp3", sha256="x",
                            duration_seconds=1.045)

    monkeypatch.setattr(lsf, "_fetch", fetch)
    return data


def _older_copy(db, user, data: bytes) -> MediaAsset:
    from app.services.media_library_uploads import save_file

    db.commit()
    asset, _ = save_file(db, user, data, file_name="Old take.mp3", mime_type="audio/mpeg", source="upload")
    asset.created_at = datetime.now(timezone.utc) - timedelta(days=30)
    db.commit()
    for i in range(14):  # newer files push it out of the newest 12
        db.add(MediaAsset(id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/library/n{i}.png", public_url="",
                          media_type="image", mime_type="image/png", file_size=10, file_name=f"n{i}.png",
                          status="uploaded", keep_in_library=True, source="upload"))
    db.commit()
    return asset


def test_a_link_ref_is_saved_to_media_by_its_name(db, user, r2, fetched):
    call_id = _call(db, user, "chat-1", [{"n": 1, "url": URL, "name": "Rachel preview"}])
    saved, lines = lsf.save_refs(user.id, "chat-1", [_ref(call_id)], None)
    assert lines == [] and len(saved) == 1
    asset = db.get(MediaAsset, uuid.UUID(saved[0]["asset_id"]))
    assert (asset.media_type, asset.source, asset.file_name) == ("audio", "connector", "Rachel preview.mp3")
    assert saved[0]["duration_seconds"] == pytest.approx(1.045, abs=0.01) and not saved[0]["duplicate"]
    assert db.get(MediaFolder, asset.folder_id).name == "ElevenLabs"  # the connection's folder
    assert lsf.saved_line(saved[0]) == 'Saved "Rachel preview.mp3" (audio, 0:01) to Media.'


def test_a_file_its_answer_leaves_unnamed_takes_the_name_the_agent_gives(db, user, r2, fetched):
    # HeyGen's get_video answers a bare storage URL: every video of a day was "HeyGen video <date>".
    call_id = _call(db, user, "chat-1", [{"n": 1, "url": URL, "name": "2ba3bb82decf5afddc4db3dfb68af20e.mp4"}])
    saved, _ = lsf.save_refs(user.id, "chat-1", [_ref(call_id)], None, "Postory intro")
    assert [f["name"] for f in saved] == ["Postory intro.mp3"]
    other = make_user(db)
    named = _call(db, other, "chat-1", [{"n": 1, "url": URL, "name": "Rachel preview"}])
    saved, _ = lsf.save_refs(other.id, "chat-1", [_ref(named)], None, "Postory intro")
    assert [f["name"] for f in saved] == ["Rachel preview.mp3"]  # a name of its own stays


def test_no_download_holds_a_database_transaction_open(db, user, r2, fetched, monkeypatch):
    """Each large file kept a pooled connection for the length of its download."""
    sessions, open_at_fetch = [], []
    find, fetch = lsf._find, lsf._fetch
    monkeypatch.setattr(lsf, "_find", lambda session, *a: sessions.append(session) or find(session, *a))
    monkeypatch.setattr(lsf, "_fetch", lambda *a: open_at_fetch.append(sessions[-1].in_transaction()) or fetch(*a))
    call_id = _call(db, user, "chat-1", [{"n": 1, "url": URL}, {"n": 2, "url": URL}])
    saved, lines = lsf.save_refs(user.id, "chat-1", [_ref(call_id, 1), _ref(call_id, 2)], None)
    assert len(saved) == 2 and not lines and open_at_fetch == [False, False]


def test_a_ref_of_another_user_another_chat_or_none_is_not_found(db, user, r2, fetched):
    other = make_user(db)
    theirs = _call(db, other, "chat-1", [{"n": 1, "url": URL}])
    elsewhere = _call(db, user, "chat-2", [{"n": 1, "url": URL}])
    mine = _call(db, user, "chat-1", [{"n": 1, "url": URL}])
    refs = [_ref(theirs), _ref(elsewhere), _ref(mine, 2), "deadbeef:1"]
    saved, lines = lsf.save_refs(user.id, "chat-1", refs, None)
    assert saved == []
    assert lines == [lsf.NOT_FOUND_LINE] * len(refs) and not any(r in " ".join(lines) for r in refs)
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == 0


def test_a_private_address_is_refused_in_a_plain_line(db, user, r2):
    call_id = _call(db, user, "chat-1", [{"n": 1, "url": "https://127.0.0.1/voice.mp3"},
                                         {"n": 2, "url": "https://10.0.0.5:8443/voice.mp3"}])
    saved, lines = lsf.save_refs(user.id, "chat-1", [_ref(call_id, 1), _ref(call_id, 2)], None)
    assert saved == []
    assert lines == [lsf.UNSAFE_LINE.format(ref='The ElevenLabs file "voice.mp3"')] * 2


async def test_a_save_deduplicated_to_an_older_file_is_found_and_attached_the_same_turn(db, user, r2, fetched):
    from app.agents.graph.agent_v2.tools import _media
    from app.agents.graph.pipeline.post_library import _attach, stashed

    older = _older_copy(db, user, fetched)
    call_id = _call(db, user, "chat-1", [{"n": 1, "url": URL}])
    saved, lines = lsf.save_refs(user.id, "chat-1", [_ref(call_id)], None)
    assert lines == [] and saved[0]["asset_id"] == str(older.id) and saved[0]["duplicate"]
    assert lsf.saved_line(saved[0]) == '"Old take.mp3" (audio, 0:01) is in your Media already.'
    db.expire_all()
    assert db.get(MediaAsset, older.id).folder_id is None  # a file the user had stays where it is
    assert db.query(MediaFolder).filter(MediaFolder.user_id == user.id).count() == 0

    post = make_post(db, user, status="draft")
    db.commit()
    state = {"_user_id": str(user.id), TURN_RECORD_KEY: {"task_id": "turn-1"},
             "posts": [{"id": "board-1", "post": "Listen", "saved_draft_id": str(post.id)}]}
    keep_saved(state, saved)
    # get_post_setup's library read (and the edit's reload) lists it first, though 14 newer files exist.
    _held, library = await _media(state, "board-1")
    assert library[0]["file_id"] == str(older.id) and len(stashed(state)) == 13
    _card, _created, added, _already, refused = _attach(
        str(user.id), state, state["posts"][0], [(1, str(older.id))], "post 1", [("mastodon", None)],
        {1: older.file_name})
    assert (added, refused) == ([1], [])
    db.expire_all()
    assert db.query(PostMedia).filter(PostMedia.post_id == post.id).one().asset_id == older.id
    # The list ends with the turn.
    state[TURN_RECORD_KEY] = {"task_id": "turn-2"}
    assert saved_this_turn(state) == []
    _held, library = await _media(state, "board-1")
    assert str(older.id) not in [f["file_id"] for f in library]


def test_the_batch_checks_save_file_and_a_library_file_of_an_earlier_save():
    state = {"_user_id": str(uuid.uuid4()), "_turn_message": "add that preview to my media gallery", "posts": []}

    def codes(*actions):
        batch = Batch.model_validate({"actions": list(actions)})
        return [(e["field"], e["code"]) for e in check_batch(state, batch.actions, [])]

    save = {"kind": "library", "op": "save_file", "files": ["1a2b3c4d:1"], "quote": "add that preview to my media gallery"}
    assert codes(save) == []
    assert ("files", "needs_file_refs") in codes({**save, "files": []})
    assert ("files", "bad_file_ref") in codes({**save, "files": ["https://storage.example.com/a.mp3"]})
    assert depends_on({"kind": "edit", "targets": ["1"], "library_file": "$1"}) == [1]
    assert lsf.file_ref("$2") == 2 and lsf.file_ref(str(uuid.uuid4())) is None


def test_attach_url_takes_a_link_or_ref_of_this_chats_connector_calls_and_refuses_others():
    from app.agents.tools.tool_connectors_toolset import LINKS_KEY, keep_links

    call_id = uuid.UUID("1a2b3c4d-0000-4000-8000-000000000000")
    state = {"_user_id": str(uuid.uuid4()), "_turn_message": "create a post with this image",
             "posts": [{"id": "p1", "post": "Hello"}], TURN_RECORD_KEY: {"task_id": "t1"}}
    keep_links(state, call_id, [{"n": 1, "url": "https://cdn.example.com/hf_1.mp4"},
                                {"n": 2, "url": "https://cdn.example.com/hf_2.png"}])
    assert state[LINKS_KEY] == {"links": {"1a2b3c4d:1": "https://cdn.example.com/hf_1.mp4",
                                          "1a2b3c4d:2": "https://cdn.example.com/hf_2.png"}}

    def codes(url):
        batch = Batch.model_validate({"actions": [{"kind": "media", "op": "attach_url", "target": "1", "url": url}]})
        return [e["code"] for e in check_batch(state, batch.actions, [])]

    assert "link_not_sent" not in codes("https://cdn.example.com/hf_2.png")
    assert "link_not_sent" not in codes("1a2b3c4d:2")  # a ref: resolved again from the call log when it runs
    assert "link_not_sent" in codes("https://elsewhere.example.com/hf_2.png")  # no call of this chat gave it
    other = {**state, LINKS_KEY: {"links": {}}}  # another chat: its own links only
    batch = Batch.model_validate({"actions": [{"kind": "media", "op": "attach_url", "target": "1",
                                               "url": "https://cdn.example.com/hf_2.png"}]})
    assert "link_not_sent" in [e["code"] for e in check_batch(other, batch.actions, [])]


async def test_an_attach_url_ref_resolves_only_from_this_users_calls_of_this_chat(db, user):
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.media_data_adapters import _connector_url

    call_id = _call(db, user, "chat-1", [{"n": 1, "url": URL}])
    ctx = lambda sid: SimpleNamespace(state={"_user_id": str(user.id)}, session=SimpleNamespace(id=sid))  # noqa: E731
    assert await _connector_url(ctx("chat-1"), _ref(call_id)) == (URL, "connector", "", "ElevenLabs")
    from app.agents.graph.agent_v2.media_data_adapters import ATTACH_NOT_FOUND_LINE

    assert await _connector_url(ctx("chat-2"), _ref(call_id)) == ("", "", ATTACH_NOT_FOUND_LINE, "")
    assert await _connector_url(ctx("chat-1"), "https://user.example.com/a.png") == (
        "https://user.example.com/a.png", "chat", "", "")
    # The link itself (this chat kept it from the call's answer) resolves to its connection too.
    kept = ctx("chat-1")
    keep_links(kept.state, call_id, [{"n": 1, "url": URL}])
    assert await _connector_url(kept, URL) == (URL, "connector", "", "ElevenLabs")


@pytest.mark.parametrize("source, kept", [("connector", True), ("chat", False)])
def test_attach_url_of_a_connectors_file_keeps_it_in_media_too(db, user, r2, monkeypatch, source, kept):
    """"Create a post with this image" / "add this video to the post" said of a connector's file: one ask, the file
    on the post AND kept in Media (source connector), no save step; a link the user sent stays the post's alone."""
    from app.agents.graph.agent_v2 import media_data_adapters as mda
    from app.mcp.media_bodies import Fetched
    from tests.unit.mcp._media_support import encoded

    image = Fetched(data=encoded("PNG"), mime="image/png", ext="png", width=8, height=8)
    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", lambda url, **kw: image)
    monkeypatch.setattr("app.mcp.media_fetch.refuse_non_web_url", lambda url: None)
    post = make_post(db, user, status="draft")
    db.commit()
    board = {"id": "board-1", "post": "Look", "saved_draft_id": str(post.id)}
    added, card, _created, refusal = mda._attach_url(str(user.id), {"_user_id": str(user.id)}, board,
                                                     "https://cdn.example.com/hf_2.png", "", 1, source, "Higgsfield")
    assert (added, card, refusal) == (True, str(post.id), "")
    db.expire_all()
    row = db.query(PostMedia).filter(PostMedia.post_id == post.id).one()
    asset = db.get(MediaAsset, row.asset_id)
    assert asset.keep_in_library is kept and asset.media_type == "image"
    assert asset.source == ("connector" if kept else "chat")
    folder = db.get(MediaFolder, asset.folder_id) if asset.folder_id else None
    assert (folder.name, folder.parent_id) == ("Higgsfield", None) if kept else folder is None


def test_attach_url_leaves_a_file_the_users_own_upload_made_mid_store_where_it_is(db, user, r2, monkeypatch):
    """The same bytes uploaded by the user while the connector's file was storing: the attach's confirm dedupes to
    THEIR newer file, which stays where they put it, never moved into the connection's folder."""
    from app.agents.graph.agent_v2 import media_data_adapters as mda
    from app.database import SessionLocal
    from app.mcp.media_bodies import Fetched
    from app.models.user import User
    from app.services import r2_storage
    from app.services.media_library_uploads import save_file
    from tests.unit.mcp._media_support import encoded

    data = encoded("PNG")
    image = Fetched(data=data, mime="image/png", ext="png", width=8, height=8)
    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", lambda url, **kw: image)
    monkeypatch.setattr("app.mcp.media_fetch.refuse_non_web_url", lambda url: None)
    upload, theirs = r2_storage.upload_bytes, {}

    def upload_and_race(key, body, mime):
        upload(key, body, mime)
        if not theirs:  # once: their own save stores through this hook too
            theirs["racing"] = True
            own = SessionLocal()  # their request: a session of its own
            try:
                asset, _ = save_file(own, own.get(User, user.id), body, file_name="mine.png",
                                     mime_type="image/png", source="upload")
                theirs["asset"], theirs["folder"] = asset.id, asset.folder_id
            finally:
                own.close()

    monkeypatch.setattr(r2_storage, "upload_bytes", upload_and_race)
    post = make_post(db, user, status="draft")
    db.commit()
    board = {"id": "board-1", "post": "Look", "saved_draft_id": str(post.id)}
    added, *_ = mda._attach_url(str(user.id), {"_user_id": str(user.id)}, board,
                                "https://cdn.example.com/hf_3.png", "", 1, "connector", "Higgsfield")
    assert added
    db.expire_all()
    row = db.query(PostMedia).filter(PostMedia.post_id == post.id).one()
    assert row.asset_id == theirs["asset"]  # deduped to their file
    asset = db.get(MediaAsset, row.asset_id)
    assert asset.folder_id == theirs["folder"] and asset.source == "upload"
    assert not db.query(MediaFolder).filter(MediaFolder.user_id == user.id, MediaFolder.name == "Higgsfield").count()


def test_one_top_folder_per_service_made_once_and_reused(db, user):
    from app.services.media_library_folders import ensure_top_folder

    first = ensure_top_folder(db, user.id, "Higgsfield")
    assert ensure_top_folder(db, user.id, "higgsfield ") == first  # any case: the same folder
    assert ensure_top_folder(db, make_user(db).id, "Higgsfield") != first  # one per user
    db.commit()
    assert db.query(MediaFolder).filter(MediaFolder.user_id == user.id).count() == 1


def test_a_library_file_of_an_earlier_save_still_gets_the_part_and_network_checks():
    """Codex: a "$N" library_file skipped the part and media_per_network checks, so a Threads-only
    replace on a post shared with X would have dropped X's media."""
    a1, b2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000b2"
    state = {"_user_id": str(uuid.uuid4()), "_turn_message": "save it and put it on the threads post",
             "_connected_accounts": [{"id": a1, "platform": "x"}, {"id": b2, "platform": "threads"}],
             "posts": [{"id": "p1", "post": "Hi", "social_connection_id": a1, "accounts_set": True,
                        "per_connection_settings": {b2: {"target": True}}}]}
    save = {"kind": "library", "op": "save_file", "files": ["1a2b3c4d:1"],
            "quote": "save it and put it on the threads post"}
    edit = {"kind": "edit", "targets": ["1"], "library_file": "$1", "photos_replace": True, "network": "threads"}

    def codes(*actions):
        batch = Batch.model_validate({"actions": list(actions)})
        return {e["code"] for e in check_batch(state, batch.actions, [])}

    assert "media_per_network" in codes(save, edit)
    assert "bad_library_file_ref" not in codes(save, edit)
    assert "media_per_network" not in codes(save, {**edit, "network": ""})
    assert "bad_library_file_ref" in codes({**edit, "library_file": "$1"})  # no save_file before it


def test_a_media_edit_on_part_2_for_one_network_of_a_shared_post_is_refused():
    """Re-inspection T034-R1-RECHECK-01: media_per_network was an elif after the part check, so part 2 with
    network threads on a post shared with X skipped it (X's part 2 changed too). Any media edit, saved ref or not."""
    a1, b2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000b2"
    shared = {"id": "p1", "post": "One", "parts": ["One", "Two"], "social_connection_id": a1, "accounts_set": True,
              "per_connection_settings": {b2: {"target": True}}}
    alone = {"id": "p2", "post": "One", "parts": ["One", "Two"], "social_connection_id": b2, "accounts_set": True}
    state = {"_user_id": str(uuid.uuid4()), "_turn_message": "save it and put it on part 2 for threads",
             "_connected_accounts": [{"id": a1, "platform": "x"}, {"id": b2, "platform": "threads"}],
             "posts": [shared, alone]}
    save = {"kind": "library", "op": "save_file", "files": ["1a2b3c4d:1"],
            "quote": "save it and put it on part 2 for threads"}
    edit = {"kind": "edit", "targets": ["1"], "library_file": "$1", "part": 2, "network": "threads"}

    def codes(*actions):
        batch = Batch.model_validate({"actions": list(actions)})
        return {e["code"] for e in check_batch(state, batch.actions, [])}

    assert "media_per_network" in codes(save, edit)
    assert "media_per_network" in codes({**edit, "library_file": str(uuid.uuid4())})  # not a saved ref either
    assert codes(save, {**edit, "network": ""}) & {"media_per_network", "no_such_part"} == set()
    assert codes(save, {**edit, "targets": ["2"]}) & {"media_per_network", "no_such_part"} == set()  # its only network
    assert "no_such_part" in codes(save, {**edit, "part": 3, "network": ""})


GCS = "https://storage.googleapis.com/eleven-public-prod/premade/voices/abc/preview.mp3"


@pytest.fixture()
def gcs_text_plain(monkeypatch):
    """The real guarded download, against a host that serves an MP3 as ``text/plain``."""
    import httpx

    from app.utils import url_safety

    data = mp3_bytes(frames=40)
    monkeypatch.setattr(url_safety, "_resolve", lambda hostname: ["93.184.216.34"])
    monkeypatch.setattr("app.mcp.media_fetch.pinned_transport_sync", lambda pin: httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-type": "text/plain"}, content=data)))
    return data


def test_a_text_plain_mp3_is_saved_as_audio_by_its_ref(db, user, r2, gcs_text_plain):
    call_id = _call(db, user, "chat-1", [{"n": 1, "url": GCS, "name": "Postory voice preview"}])
    saved, lines = lsf.save_refs(user.id, "chat-1", [_ref(call_id)], None)
    assert lines == [] and saved[0]["media_type"] == "audio" and saved[0]["name"] == "Postory voice preview.mp3"
    assert db.get(MediaFolder, db.get(MediaAsset, uuid.UUID(saved[0]["asset_id"])).folder_id).name == "ElevenLabs"


async def test_a_text_plain_mp3_goes_on_a_post_by_its_ref_and_into_media(db, user, r2, gcs_text_plain):
    from types import SimpleNamespace

    from app.agents.graph.agent_v2 import media_data_adapters as mda

    call_id = _call(db, user, "chat-1", [{"n": 1, "url": GCS}])
    ctx = SimpleNamespace(state={"_user_id": str(user.id)}, session=SimpleNamespace(id="chat-1"))
    url, source, missing, connector = await mda._connector_url(ctx, _ref(call_id))
    post = make_post(db, user, status="draft")
    db.commit()
    added, _card, _created, refusal = mda._attach_url(
        str(user.id), ctx.state, {"id": "b1", "post": "Hi", "saved_draft_id": str(post.id)}, url, "", 1, source,
        connector)
    assert (added, refusal) == (True, "")
    db.expire_all()
    asset = db.get(MediaAsset, db.query(PostMedia).filter(PostMedia.post_id == post.id).one().asset_id)
    assert (asset.media_type, asset.keep_in_library, asset.source) == ("audio", True, "connector")


def test_a_refused_save_names_the_file_and_its_connection_never_the_ref(db, user, r2, monkeypatch):
    import httpx

    from app.utils import url_safety

    monkeypatch.setattr(url_safety, "_resolve", lambda hostname: ["93.184.216.34"])
    monkeypatch.setattr("app.mcp.media_fetch.pinned_transport_sync", lambda pin: httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-type": "text/plain"}, content=b"<html>x</html>")))
    call_id = _call(db, user, "chat-1", [{"n": 1, "url": GCS, "name": "Postory voice preview"}])
    saved, [line] = lsf.save_refs(user.id, "chat-1", [_ref(call_id)], None)
    assert saved == [] and _ref(call_id) not in line
    assert line.startswith('The ElevenLabs file "Postory voice preview" wasn\'t saved: That URL returned a web page')
    assert "media file (image, video or audio)" in line and "image file" not in line
