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
