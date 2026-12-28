"""A library video named by its file id in a chat's ``video`` action: it comes into the chat as its
next Video N, whichever field names it, and the batch goes on with that number."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import library_videos
from app.agents.graph.agent_v2.actions import Batch, batch_schema
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, apply_actions
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.agent_v2.video_adapters import _library_lines
from app.agents.shared.constants import TURN_RECORD_KEY
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.services.chat_attachments import registry

pytestmark = pytest.mark.integration
CHAT = "chat-1"


def _asset(db, user, name="beach.mp4", media_type="video", mime="video/mp4") -> str:
    asset = MediaAsset(id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/library/{uuid.uuid4()}", media_type=media_type,
                       public_url="https://cdn.test/f", mime_type=mime, file_size=48_000, file_name=name,
                       duration_seconds=8.0, status="uploaded", keep_in_library=True, source="upload")
    db.add(asset)
    db.commit()
    return str(asset.id)


def _state(user) -> dict:
    return {"_user_id": str(user.id), "_session_id": CHAT, TURN_RECORD_KEY: {"task_id": "t1"}, "posts": []}


def _errors(state, actions) -> list[str]:
    return [e["code"] for e in check_batch(state, Batch.model_validate({"actions": actions}).actions, [])]


async def test_every_video_field_takes_a_library_video(db, user):
    beach, city = _asset(db, user), _asset(db, user, "city.mp4")
    state = _state(user)
    raw = [{"kind": "video", "prompt": "She turns.", "model": "seedance", "continue_video": beach},
           {"kind": "video", "prompt": "At night.", "from_video": city, "reference_videos": [beach, "2"]},
           {"kind": "video", "edit_parts": [{"video": beach.upper(), "end": 2}, {"video": "2"}]},
           {"kind": "video", "from_video": city, "frame_at": 1}]
    out, errors = await library_videos.numbered(state, raw)
    assert errors == []
    assert (out[0]["continue_video"], out[1]["from_video"], out[1]["reference_videos"]) == (1, 2, [1, "2"])
    assert [p["video"] for p in out[2]["edit_parts"]] == [1, "2"] and out[3]["from_video"] == 2
    assert [(e["n"], e["source_asset_id"], e["seconds"]) for e in registry.registry(state)] == [(1, beach, 8.0), (2, city, 8.0)]
    assert not {"no_such_video", "no_such_reference_video", "no_such_edit_video", "no_such_frame_video"} & set(_errors(state, out))
    assert raw[0]["continue_video"] == beach  # the model's own call is left as it was


async def test_a_video_already_in_the_chat_keeps_its_number(db, user):
    beach = _asset(db, user)
    state = _state(user)
    for _ in range(2):
        out, _errors_ = await library_videos.numbered(state, [{"kind": "video", "continue_video": beach}])
        assert out[0]["continue_video"] == 1
    assert db.query(ChatAttachment).filter(ChatAttachment.user_id == user.id).count() == 1
    action = Batch.model_validate({"actions": out}).actions[0]
    assert _library_lines(state, action) == ['Video 1 is "beach.mp4" from your library.']


async def test_what_is_no_video_of_theirs_is_refused_by_its_field(db, user, second_user):
    state = _state(user)
    others, photo, gone = _asset(db, second_user), _asset(db, user, "a.png", "image", "image/png"), str(uuid.uuid4())
    _out, errors = await library_videos.numbered(state, [
        {"kind": "video", "continue_video": others}, {"kind": "video", "from_video": photo},
        {"kind": "video", "reference_videos": [gone]}])
    assert [(e["action"], e["field"], e["code"]) for e in errors] == [
        (1, "continue_video", library_videos.CODE), (2, "from_video", library_videos.CODE),
        (3, "reference_videos", library_videos.CODE)]
    assert registry.registry(state) == [] and db.query(ChatAttachment).count() == 0


async def test_a_batch_with_a_library_video_is_accepted(db, user):
    beach = _asset(db, user)
    state = _state(user)
    ctx = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1",
                          session=SimpleNamespace(events=[], id=CHAT, state=state))
    out = await apply_actions(ctx, actions=[{"kind": "video", "from_video": beach, "frame_at": 1}],
                              message="Taking the still.", reply_language="English")
    assert out["status"] == "ok", out
    assert state[BATCH_KEY]["actions"][0]["from_video"] == 1


async def test_an_edit_of_a_library_video_says_which_file_it_is(db, user, monkeypatch):
    from app.agents.graph.agent_v2 import video_adapters, video_edit_adapters
    from app.agents.graph.agent_v2.adapters import ActionResult

    async def run_edit(_ctx, _action, _made):
        yield ActionResult(ok=True, noop=True, text="Trimming Video 1.")

    monkeypatch.setattr(video_edit_adapters, "run_edit", run_edit)
    state = _state(user)
    out, _ = await library_videos.numbered(state, [{"kind": "video", "edit_parts": [{"video": _asset(db, user), "start": 2}]}])
    action = Batch.model_validate({"actions": out}).actions[0]
    results = [r async for r in video_adapters.run_video(SimpleNamespace(state=state), action, {})]
    assert [r.text for r in results] == ['Video 1 is "beach.mp4" from your library. Trimming Video 1.']


def test_a_number_is_read_as_the_model_writes_it_and_the_schema_says_a_string():
    action = Batch.model_validate({"actions": [{"kind": "video", "continue_video": "3", "from_video": "",
                                                "reference_videos": [1, "2"]}]}).actions[0]
    assert (action.continue_video, action.from_video, action.reference_videos) == (3, 0, [1, 2])
    video = next(o for o in batch_schema()["items"]["anyOf"] if o["properties"]["kind"]["enum"] == ["video"])
    fields = video["properties"]
    assert fields["continue_video"]["type"] == fields["from_video"]["type"] == "string"
    assert fields["reference_videos"]["items"] == {"type": "string"}
    assert fields["edit_parts"]["items"]["properties"]["video"]["type"] == "string"


def _saved(state, asset_id):
    """The state as save_file action 1 of this turn leaves it."""
    from app.agents.graph.agent_v2.apply_tool import turn_id
    from app.agents.graph.agent_v2.library_save_file import SAVED_BY_ACTION_KEY

    state[SAVED_BY_ACTION_KEY] = {"turn": turn_id(state, "i1"), "made": {"1": asset_id}}
    return SimpleNamespace(state=state, invocation_id="i1")


_SAVE = {"kind": "library", "op": "save_file", "files": ["1a2b3c4d:1"]}


def test_a_video_field_names_what_an_earlier_action_of_the_call_saves(user):
    from app.agents.graph.agent_v2.executor import depends_on

    state = _state(user)
    copy = {"kind": "video", "model": "happywan", "prompt": "Only the hero changes.", "reference_videos": ["$1"]}
    cut = {"kind": "video", "edit_parts": [{"video": "$1", "end": 20}]}
    refused = {"no_such_saved_video", "no_such_reference_video", "no_such_edit_video"}
    assert not refused & set(_errors(state, [_SAVE, copy, cut]))
    assert "no_such_saved_video" in _errors(state, [copy])  # names itself
    assert "no_such_saved_video" in _errors(state, [cut, copy])  # an earlier action that saves nothing
    kept = [a.model_dump() for a in Batch.model_validate({"actions": [_SAVE, copy, cut]}).actions]
    assert [depends_on(a, kept[:n], {}, state) for n, a in enumerate(kept)] == [[], [1], [1]]


async def test_a_clip_saved_in_the_same_call_is_its_video_n_when_the_video_runs(db, user):
    clip = _asset(db, user, "short.mp4")
    ctx = _saved(_state(user), clip)
    actions = Batch.model_validate({"actions": [
        {"kind": "video", "model": "happywan", "prompt": "x", "reference_videos": ["$1"]},
        {"kind": "video", "edit_parts": [{"video": "$1", "start": 2}]}]}).actions
    copy, cut = [await library_videos.with_saved(ctx, a) for a in actions]
    assert copy.reference_videos == [1] and [(p.video, p.start) for p in cut.edit_parts] == [(1, 2.0)]
    assert [(e["n"], e["source_asset_id"]) for e in registry.registry(ctx.state)] == [(1, clip)]


async def test_a_saved_picture_starts_no_video(db, user):
    from app.agents.graph.agent_v2 import video_adapters

    ctx = _saved(_state(user), _asset(db, user, "a.png", "image", "image/png"))
    action = Batch.model_validate({"actions": [
        {"kind": "video", "model": "happywan", "prompt": "x", "reference_videos": ["$1"]}]}).actions[0]
    results = [r async for r in video_adapters.run_video(ctx, action, {})]
    assert [(r.ok, r.code) for r in results] == [(False, "no_saved_video")]


async def test_a_clip_longer_than_the_model_follows_is_said_to_the_agent_with_the_way_to_cut_it(db, user):
    talk = _asset(db, user, "talk.mp4")
    db.query(MediaAsset).filter(MediaAsset.id == uuid.UUID(talk)).update({"duration_seconds": 79.0})
    db.commit()
    state = _state(user)
    ask = {"kind": "video", "prompt": "Follow it.", "reference_videos": [talk]}
    out, _none = await library_videos.numbered(state, [{**ask, "model": "happywan"}])
    [error] = check_batch(state, Batch.model_validate({"actions": out}).actions, [])
    assert error["code"] == "reference_too_long"
    assert "Video 1: 79 s" in error["hint"] and "at most 45 s" in error["hint"] and "edit_parts" in error["hint"]
    assert _errors(state, [{"kind": "video", "edit_parts": [{"video": 1, "end": 40}]}]) == []


async def test_a_library_video_is_watched_by_its_file(db, user, second_user, monkeypatch):
    from app.agents.graph.agent_v2.tools import watch_video
    from app.agents.graph.pipeline import chat_videos

    seen = []

    async def watch(_state, entry):
        seen.append(entry["n"])
        return SimpleNamespace(short=None, note=None, code="read_failed", line="")

    monkeypatch.setattr(chat_videos, "watch", watch)
    ctx = SimpleNamespace(state=_state(user))
    await watch_video(ctx, file_id=_asset(db, user))
    assert seen == [1]
    assert (await watch_video(ctx, file_id=_asset(db, second_user)))["error"] == "no_such_library_video"
    assert seen == [1]
