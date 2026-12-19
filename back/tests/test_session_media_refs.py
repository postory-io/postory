"""A chat reply's media refs resolved to what the chat shows (
``GET /api/sessions/{id}/media-refs``, ``services/sessions/media_refs.py``): a connector ref to the link THIS
user's call of THIS chat returned, a file id to the user's own library file; anything else is absent."""

from __future__ import annotations

import uuid

import pytest

from app.models.media_asset import MediaAsset
from app.models.tool_connector import ToolConnectorCall
from app.services.sessions import media_refs
from tests.factories import auth_headers
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.test_adk_session_queries import adk_db  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

VIDEO = "https://d1.cloudfront.example/u/abc/clip.mp4"


def _call(db, user_id, session_id: str, links: list[dict]) -> str:
    call_id = uuid.uuid4()
    db.add(ToolConnectorCall(user_id=user_id, call_id=call_id, session_id=session_id, turn_id="t0",
                             connection_name="Higgsfield", tool="show_generations", kind="read", decision="auto",
                             status="ok", result_json={"text": "{}", "bytes": 2, "tool": "x", "links": links}))
    db.commit()
    return call_id.hex[:8]


def _asset(db, user_id, **kw) -> MediaAsset:
    row = MediaAsset(id=uuid.uuid4(), user_id=user_id, r2_key=f"{user_id}/library/{uuid.uuid4()}",
                     file_size=10, status="uploaded", keep_in_library=True, source="upload", **kw)
    db.add(row)
    db.commit()
    return row


def _chat(adk_db, user) -> str:
    return adk_db.seed(user.id, session_id=str(uuid.uuid4()), state={}, messages=[("user", "what videos do i have?")])


def test_the_owner_gets_each_ref_of_their_chat_and_library(client, db, user, as_user, adk_db, fake_redis):
    sid, other_sid = _chat(adk_db, user), _chat(adk_db, user)
    p = _call(db, user.id, sid, [{"n": 1, "url": VIDEO},
                                 {"n": 2, "url": "https://cdn.example/a/voice", "name": "Rachel", "mime": "audio/mpeg"},
                                 {"n": 3, "url": "https://docs.example/page"}])
    elsewhere = _call(db, user.id, other_sid, [{"n": 1, "url": "https://cdn.example/other.png"}])
    image = _asset(db, user.id, public_url="https://pub.r2.dev/u/cat.png", media_type="image", mime_type="image/png",
                   file_name="cat.png")
    song = _asset(db, user.id, public_url="https://pub.r2.dev/u/song.mp3", media_type="audio", mime_type="audio/mpeg",
                  file_name="song.mp3")
    gone = _asset(db, user.id, public_url="https://pub.r2.dev/u/gone.png", media_type="image", mime_type="image/png",
                  file_name="gone.png")
    gone.deleted_at = gone.created_at
    db.commit()
    refs = [f"{p}:1", f"{p}:2", f"{p}:3", f"{p}:9", f"{elsewhere}:1", str(image.id), str(song.id), str(gone.id),
            str(uuid.uuid4()), "https://attacker.example/x.png"]
    body = client.get(f"/api/sessions/{sid}/media-refs", params={"refs": ",".join(refs)}, headers=as_user).json()
    assert body["items"] == [
        {"ref": f"{p}:1", "url": VIDEO, "kind": "video", "name": "clip.mp4", "host": "d1.cloudfront.example"},
        {"ref": f"{p}:2", "url": "https://cdn.example/a/voice", "kind": "audio", "name": "Rachel", "host": "cdn.example"},
        {"ref": f"{p}:3", "url": "https://docs.example/page", "kind": "link", "name": "page", "host": "docs.example"},
        {"ref": str(image.id), "url": "https://pub.r2.dev/u/cat.png", "kind": "image", "name": "cat.png",
         "host": "pub.r2.dev"},
        {"ref": str(song.id), "url": "https://pub.r2.dev/u/song.mp3", "kind": "audio", "name": "song.mp3",
         "host": "pub.r2.dev"},
    ]  # another chat's ref, an unknown one, a deleted file, a URL: absent
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == 3  # nothing saved


def test_another_users_chat_or_file_is_never_resolved(client, db, user, second_user, adk_db, fake_redis):
    sid = _chat(adk_db, user)
    p = _call(db, user.id, sid, [{"n": 1, "url": VIDEO}])
    theirs = _asset(db, second_user.id, public_url="https://pub.r2.dev/them.png", media_type="image",
                    mime_type="image/png", file_name="them.png")
    # Another user asking for the owner's chat: 404, nothing of it.
    response = client.get(f"/api/sessions/{sid}/media-refs", params={"refs": f"{p}:1"}, headers=auth_headers(second_user))
    assert response.status_code == 404 and "cloudfront" not in response.text
    # The owner asking for another user's file id: absent.
    mine = client.get(f"/api/sessions/{sid}/media-refs", params={"refs": f"{p}:1,{theirs.id}"},
                      headers=auth_headers(user)).json()
    assert [i["ref"] for i in mine["items"]] == [f"{p}:1"]


def test_kind_by_type_then_mime_then_extension():
    assert media_refs.kind_of("https://x.example/a", media_type="video") == "video"
    assert media_refs.kind_of("https://x.example/a.png", mime="audio/ogg") == "audio"
    assert media_refs.kind_of("https://x.example/a.PNG?sig=1") == "image"
    assert media_refs.kind_of("https://x.example/a.opus") == "audio"
    assert media_refs.kind_of("https://x.example/a.mov#t=1") == "video"
    assert media_refs.kind_of("https://x.example/a.pdf", mime="application/pdf") == "link"
    assert media_refs.kind_of("https://x.example/") == "link"


def test_refs_are_parsed_distinct_well_formed_and_capped():
    file_id = str(uuid.uuid4())
    assert media_refs.parse_refs(f" 1a2b3c4d:1 ,1a2b3c4d:1,{file_id},zz:1,javascript:x,1a2b3c4d:123,") == [
        "1a2b3c4d:1", file_id]
    many = ",".join(f"1a2b3c4d:{n}" for n in range(30))
    assert len(media_refs.parse_refs(many)) == media_refs.MAX_REFS


def test_save_puts_a_connector_file_in_media_and_says_why_when_it_cannot(client, db, user, as_user, adk_db, fake_redis,
                                                                         monkeypatch):
    """``POST …/media-refs/save`` (a voice MiniMax made had no way into Media or Elements): the
    agent's own save of one ref; a ref not this chat's is a 404, a file that could not be stored a 422 with why."""
    from app.agents.graph.agent_v2 import library_save_file as lsf

    sid = _chat(adk_db, user)
    asked: list = []
    answers = {
        "1a2b3c4d:1": ([{"asset_id": "a1", "name": "MiniMax voice.mp3", "media_type": "audio", "duration_seconds": 13.2,
                         "url": "https://pub.r2.dev/u/v.mp3", "duplicate": False, "ref": "1a2b3c4d:1",
                         "voice": {"connector": "MiniMax", "voice_id": "English_CalmWoman"}}], []),
        "1a2b3c4d:2": ([], [lsf.NOT_FOUND_LINE]),
        "1a2b3c4d:3": ([], ['The MiniMax file "v.mp3" wasn\'t saved: the link has expired.']),
    }

    def fake_save(user_id, session_id, refs, folder):
        asked.append((user_id, session_id, refs, folder))
        return answers[refs[0]]

    monkeypatch.setattr(lsf, "save_refs", fake_save)
    ok = client.post(f"/api/sessions/{sid}/media-refs/save", json={"ref": "1a2b3c4d:1"}, headers=as_user)
    assert ok.status_code == 200 and ok.json() == {"asset_id": "a1", "name": "MiniMax voice.mp3", "media_type": "audio",
                                                   "audio_n": None, "url": "https://pub.r2.dev/u/v.mp3", "duration_seconds": 13.2,
                                                   "duplicate": False,
                                                   "voice": {"connector": "MiniMax", "voice_id": "English_CalmWoman"}}
    assert asked == [(user.id, sid, ["1a2b3c4d:1"], None)]
    assert client.post(f"/api/sessions/{sid}/media-refs/save", json={"ref": "1a2b3c4d:2"},
                       headers=as_user).status_code == 404
    failed = client.post(f"/api/sessions/{sid}/media-refs/save", json={"ref": "1a2b3c4d:3"}, headers=as_user)
    assert failed.status_code == 422 and "expired" in failed.json()["detail"]
    # Not a connector ref (a URL, a file id): nothing is fetched.
    assert client.post(f"/api/sessions/{sid}/media-refs/save", json={"ref": "https://x.example/a"},
                       headers=as_user).status_code in (404, 422)
    assert len(asked) == 3


def test_a_saved_voice_keeps_which_connector_voice_it_is():
    """A voice saved from a connector's speech says which voice it is — on the save's line (the agent's
    save_element text), on the media_saved card, and from the call's own voice_id argument only."""
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.library_save_file import saved_line, voice_of
    from app.agents.tools.tool_connectors_toolset import saved_cards

    tts = SimpleNamespace(connection_name="MiniMax", args_json={"text": "Hello", "voice_id": "English_CalmWoman"})
    assert voice_of(tts) == {"connector": "MiniMax", "voice_id": "English_CalmWoman"}
    assert voice_of(SimpleNamespace(connection_name="Higgsfield", args_json={"prompt": "a cat"})) is None
    assert voice_of(SimpleNamespace(connection_name="X", args_json={"voice_id": ""})) is None
    file = {"asset_id": "a1", "name": "v.mp3", "media_type": "audio", "duration_seconds": 13.4, "url": "u",
            "voice": {"connector": "MiniMax", "voice_id": "English_CalmWoman"}}
    assert saved_line(file).endswith("to Media. It is the MiniMax voice English_CalmWoman.")
    assert saved_cards([file])[0]["saved_files"][0]["voice"] == {"connector": "MiniMax", "voice_id": "English_CalmWoman"}
    assert "voice" not in saved_cards([{**file, "voice": None}])[0]["saved_files"][0]
