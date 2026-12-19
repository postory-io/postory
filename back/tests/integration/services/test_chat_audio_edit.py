"""The chat's audio through the database, the moto fake of R2 and real ffmpeg: a Media audio
gets one "Audio N" on every way into a chat, and the ``audio`` action edits it into the next one, by a number, a
library id or the ``$N`` of an earlier action."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import audio_edit_adapters as audio
from app.agents.graph.agent_v2 import video_edit_adapters as video_edit
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.executor import answered_by_code, depends_on
from app.agents.graph.agent_v2.library_save_file import saved_by_action
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.schedule_cards import ACTION_CARDS_LOG_KEY
from app.agents.shared.constants import RUN_SCOPE_KEY, TURN_RECORD_KEY
from app.agents.tools import tool_connectors_toolset as toolset
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.services.chat_attachments import library_audio, registry
from app.services.media_library_uploads import save_file
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = [pytest.mark.integration, pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="no ffmpeg")]
CHAT = "chat-1"


def _tone(tmp_path, name="song.mp3", tone=440, seconds=3) -> bytes:
    path = tmp_path / name
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}",
                    "-y", str(path)], check=True)
    return path.read_bytes()


def _asset(db, user, body, name="song.mp3", mime="audio/mpeg") -> MediaAsset:
    db.commit()
    asset, _ = save_file(db, user, body, file_name=name, mime_type=mime, source="connector")
    return asset


def _file(asset) -> dict:
    return {"asset_id": str(asset.id), "name": asset.file_name, "media_type": "audio", "duration_seconds": 3.0,
            "url": asset.public_url}


def _state(user) -> dict:
    return {"_user_id": str(user.id), "_session_id": CHAT, TURN_RECORD_KEY: {"task_id": "t1"}, "posts": []}


def _actions(*actions):
    return Batch.model_validate({"actions": list(actions)}).actions


async def _run(state, action, n=1):
    state[RUN_SCOPE_KEY] = f"a{n}"
    ctx = SimpleNamespace(state=state, invocation_id="i1")
    return ctx, [r async for r in audio.run_audio(ctx, action, {})][-1]


async def test_a_saved_song_is_one_audio_n_however_often_it_comes(db, user, r2, tmp_path):
    song, other = _asset(db, user, _tone(tmp_path)), _asset(db, user, _tone(tmp_path, "b.mp3", 880), "b.mp3")
    state = _state(user)
    files = [_file(song), {"asset_id": str(uuid.uuid4()), "media_type": "image", "name": "x.png"}]
    await library_audio.number(state, user.id, CHAT, files)
    assert files[0]["audio_n"] == 1 and "audio_n" not in files[1]
    again = [_file(song), _file(other)]
    await library_audio.number(state, user.id, CHAT, again)
    assert [f["audio_n"] for f in again] == [1, 2]
    assert [e["n"] for e in registry.registry(state)] == [1, 2]
    assert db.query(ChatAttachment).filter(ChatAttachment.user_id == user.id).count() == 2
    # What the model and the card read.
    assert library_audio.said(again) == '"song.mp3" is Audio 1 of this chat. "b.mp3" is Audio 2 of this chat.'
    assert [f["audio_n"] for f in toolset.saved_cards(again)[0]["saved_files"]] == [1, 2]
    # One taken out of the chat and saved again is a new number, never the old one reused.
    state[registry.REMOVED_KEY] = [registry.registry(state)[0]["id"]]
    back = [_file(song)]
    await library_audio.number(state, user.id, CHAT, back)
    assert back[0]["audio_n"] == 3


async def test_a_file_gone_from_media_keeps_the_turn_going(db, user, r2):
    files = [{"asset_id": str(uuid.uuid4()), "media_type": "audio", "name": "gone.mp3"}]
    await library_audio.number(_state(user), user.id, CHAT, files)
    assert "audio_n" not in files[0]


async def test_a_connector_call_that_returns_the_song_numbers_it(db, user, r2, tmp_path, monkeypatch):
    song = _asset(db, user, _tone(tmp_path))

    async def answered(**_):
        return {"outcome": "ok", "result": "done", "saved_files": [_file(song)], "call_id": str(uuid.uuid4())}

    monkeypatch.setattr(toolset.broker_client, "broker_call", answered)
    state = _state(user)
    tool = SimpleNamespace(name="suno__get", connection_id="c1", connector="Suno", provider_slug="suno",
                           server_tool="get", destructive=False)
    out = await toolset.call(tool, {}, SimpleNamespace(state=state, user_id=user.id, function_call_id=None,
                                                       session=SimpleNamespace(id=CHAT)))
    assert out["audio"] == '"song.mp3" is Audio 1 of this chat.'
    assert state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]["saved_files"][0]["audio_n"] == 1


async def test_an_edit_is_the_chats_next_audio_and_the_next_actions_source(db, user, r2, tmp_path):
    song = _asset(db, user, _tone(tmp_path))
    state = _state(user)
    await library_audio.number(state, user.id, CHAT, [_file(song)])
    cut, longer = _actions({"kind": "audio", "parts": [{"audio": 1, "start": 1, "end": 2}]},
                           {"kind": "audio", "parts": [{"audio": "$1"}], "length": 4, "fade_out": 1})
    assert check_batch(state, [cut, longer], []) == []
    ctx, done = await _run(state, cut)
    assert done.ok and done.text == 'Made Audio 2 ("song edited.mp3", 0:01), saved to Media too.'
    ctx, done = await _run(state, longer, 2)
    assert done.ok and "Audio 3" in done.text and "0:04" in done.text
    made = db.get(MediaAsset, uuid.UUID(saved_by_action(ctx)["2"]))
    assert made.media_type == "audio" and made.duration_seconds == pytest.approx(4, abs=0.1)
    # The same edit asked again is the same file and the same number.
    _ctx, done = await _run(state, cut, 3)
    assert done.ok and "Audio 2" in done.text and "already in Media" in done.text
    assert [e["n"] for e in registry.registry(state)] == [1, 2, 3]


async def test_a_song_of_media_comes_into_the_chat_as_it_is(db, user, r2, tmp_path):
    song = _asset(db, user, _tone(tmp_path))
    state = _state(user)
    take = _actions({"kind": "audio", "parts": [{"audio": str(song.id)}]})[0]
    for _ in range(2):  # asked again: the same number, no second file
        ctx, done = await _run(state, take)
        assert done.ok and done.text.startswith('"song.mp3" (0:0') and done.text.endswith("is Audio 1 of this chat.")
    assert saved_by_action(ctx)["1"] == str(song.id) and len(registry.registry(state)) == 1
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == 1


async def test_a_refused_edit_says_why(db, user, second_user, r2, tmp_path):
    song = _asset(db, user, _tone(tmp_path))
    theirs = _asset(db, second_user, _tone(tmp_path, "c.mp3", 700), "c.mp3")
    state = _state(user)
    await library_audio.number(state, user.id, CHAT, [_file(song)])
    past, nothing, foreign = _actions(
        {"kind": "audio", "parts": [{"audio": "1", "start": 50, "end": 60}]},
        {"kind": "audio", "parts": [{"audio": "1"}]},
        {"kind": "audio", "parts": [{"audio": str(theirs.id), "end": 1}]})
    _ctx, done = await _run(state, past)
    assert (done.ok, done.code) == (False, "audio_range_invalid") and "Audio 1 is 0:03 long" in done.text
    _ctx, done = await _run(state, nothing)
    assert (done.ok, done.code) == (False, "audio_edit_nothing")
    _ctx, done = await _run(state, foreign)
    assert (done.ok, done.code) == (False, "reference_unavailable")
    assert len(registry.registry(state)) == 1


async def test_an_m4a_sent_a_moment_ago_is_edited(db, user, r2, tmp_path):
    """Its length is read by a job after the upload: the edit does not wait for it."""
    song = _asset(db, user, _tone(tmp_path, "voice.m4a"), "voice.m4a", "audio/mp4")
    db.query(MediaAsset).filter(MediaAsset.id == song.id).update({"duration_seconds": None})
    db.commit()
    state = _state(user)
    files = [_file(song)]
    await library_audio.number(state, user.id, CHAT, files)
    assert files[0]["audio_n"] == 1
    _ctx, done = await _run(state, _actions({"kind": "audio", "parts": [{"audio": "1"}]})[0])
    assert done.ok and '"voice edited.mp3"' in done.text


def test_the_batch_knows_what_an_audio_comes_from():
    state = {"_user_id": str(uuid.uuid4()), "posts": []}

    def codes(*actions):
        return [(e["action"], e["field"], e["code"]) for e in check_batch(state, _actions(*actions), [])]

    save = {"kind": "library", "op": "save_file", "files": ["1a2b3c4d:1"]}
    trim = {"kind": "audio", "parts": [{"audio": "$1", "end": 5}]}
    assert codes(save, trim) == []
    assert codes(trim) == [(1, "parts", "no_such_audio")]  # itself
    assert codes({"kind": "audio", "parts": [{"audio": "9"}]}) == [(1, "parts", "no_such_audio")]
    assert codes({"kind": "audio", "parts": []}) == [(1, "parts", "audio_nothing")]
    assert codes(save, {"kind": "audio", "parts": [{"audio": "$1", "start": 5, "end": 2}]}) == [(2, "parts", "audio_range")]
    lay = {"kind": "video", "edit_parts": [{"video": 1}], "audio": ["$2"], "audio_mode": "under"}
    raw = [save, trim, lay]
    assert (2, "audio", "no_such_audio") not in codes(*raw)
    assert depends_on(trim, [save]) == [1] and depends_on(lay, [save, trim]) == [2]
    assert answered_by_code(_actions(save, trim)[1])
    # A song in place of the sound: whether it repeats is said, or the rest of the video is silent.
    unsaid = (3, "audio_loop", "edit_loop_unsaid")
    assert unsaid not in codes(*raw)
    assert unsaid in codes(save, trim, {**lay, "audio_mode": "replace"})
    assert unsaid not in codes(save, trim, {**lay, "audio_mode": "replace", "audio_loop": False})


@pytest.mark.parametrize("fields,lasting", [
    ({"audio_mode": "under"}, {"loop": True, "fade_out": 2.0}),
    ({"audio_mode": "replace", "audio_loop": True}, {"loop": True, "fade_out": 2.0}),
    ({"audio_mode": "over"}, {"loop": False, "fade_out": 0.0}),
    ({"audio_mode": "under", "audio_loop": False, "audio_fade": 1}, {"loop": False, "fade_out": 1.0}),
])
def test_music_lasts_to_the_videos_end_and_a_voice_is_said_once(fields, lasting):
    action = _actions({"kind": "video", "edit_parts": [{"video": 1}], "audio": ["1"], **fields})[0]
    assert video_edit._lasting(action) == lasting
