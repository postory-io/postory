"""A video's still is temporary ("…"):
cut in the chat or by an AI app it is no library file and the sweep deletes it; only an ask to keep it
makes one. Through the database and the moto fake of R2; the decoder itself: ``unit/videos/test_video_frames.py``."""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from PIL import Image

from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.video_frame_adapters import run_frame
from app.agents.graph.schedule_cards import ACTION_CARDS_LOG_KEY
from app.agents.shared.constants import TURN_RECORD_KEY
from app.mcp import frame_ops, video_ops
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.services import video_frames
from app.services.chat_attachments import cleanup, registry
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration
CHAT = "chat-1"


@pytest.fixture
def clip(db, user, r2, monkeypatch):  # noqa: F811
    """A chat video of the user's; its still is a small PNG."""
    out = io.BytesIO()
    Image.new("RGB", (72, 128), (200, 40, 40)).save(out, "PNG")
    monkeypatch.setattr(video_frames, "grab", lambda url, at, **_: video_frames.Frame(
        data=out.getvalue(), mime_type="image/png", width=72, height=128, at_seconds=at))
    row = ChatAttachment(id=uuid.uuid4(), user_id=user.id, session_id=CHAT, r2_key="v.mp4", incoming_key="",
                         public_url="https://media.test/v.mp4", mime_type="video/mp4", file_size=10, status="uploaded")
    db.add(row)
    db.commit()
    return row


def _files(db, user) -> list[MediaAsset]:
    db.expire_all()
    return db.query(MediaAsset).filter(MediaAsset.user_id == user.id, MediaAsset.deleted_at.is_(None)).all()


async def _take(user, clip, **more):
    state = {"_user_id": str(user.id), "_session_id": CHAT, TURN_RECORD_KEY: {"task_id": "t1"}, "posts": [],
             registry.REGISTRY_KEY: [{"n": 1, "id": str(clip.id), "url": clip.public_url, "mime": "video/mp4",
                                      "seconds": 5.0}]}
    action = VideoAction(kind="video", quote="", from_video=1, frame_at=2.0, **more)
    [done] = [r async for r in run_frame(SimpleNamespace(state=state, invocation_id="i1"), action, {})]
    return state, done


@pytest.mark.parametrize("period, days", [(0, 30), (7, 7), (90, 30)])
async def test_a_chat_s_still_is_its_photo_no_library_file_and_goes(db, user, clip, period, days):
    user.media_published_retention_days = period
    db.commit()
    state, done = await _take(user, clip)
    assert done.ok and done.photos == [2] and _files(db, user) == []
    [card] = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    [file] = card["saved_files"]
    assert file["asset_id"] is None and file["photo_n"] == 2 and file["large"] is True

    still = db.get(ChatAttachment, uuid.UUID(file["chat_photo_id"]))
    assert still.expires_at - still.sent_at == timedelta(days=days)
    still.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    assert cleanup.cleanup_chat_photos(db)["expired"] == 1


async def test_a_still_they_ask_to_have_in_media_is_a_kept_file(db, user, clip):
    state, done = await _take(user, clip, keep_frame=True)
    [asset] = _files(db, user)
    assert done.ok and asset.keep_in_library and asset.file_name == "Video 1 frame 0-02.png"
    [file] = state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]["saved_files"]
    assert file["asset_id"] == str(asset.id)
    assert db.get(ChatAttachment, uuid.UUID(file["chat_photo_id"])).expires_at is None


def test_an_ai_app_s_still_is_an_input_of_the_next_clip_and_goes_in_a_day(db, user, clip, monkeypatch):
    monkeypatch.setattr(frame_ops, "require_writer", lambda session, caller: session.merge(user, load=False))
    info, shown = frame_ops.save(SimpleNamespace(user_id=user.id), str(clip.id), 2.0, None)
    assert shown and info["asset"]["temporary"] is True and _files(db, user) == []
    assert video_ops._frame(db, user.id, info["asset"]["id"]) == {"kind": "chat_photo", "id": info["asset"]["id"]}

    row = db.get(ChatAttachment, uuid.UUID(info["asset"]["id"]))
    row.created_at = datetime.now(timezone.utc) - cleanup.UNSENT_MAX_AGE - timedelta(minutes=1)
    db.commit()
    assert cleanup.cleanup_chat_photos(db)["unsent"] == 1

    kept, _ = frame_ops.save(SimpleNamespace(user_id=user.id), str(clip.id), 2.0, None, True)
    assert [str(a.id) for a in _files(db, user)] == [kept["asset"]["id"]] and "temporary" not in kept["asset"]
