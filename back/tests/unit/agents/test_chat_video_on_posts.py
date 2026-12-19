"""A chat video onto posts as a chat photo goes: "add video 3 to all posts" puts it on
each post named (one edit action each, the photos' targets), each network's rule kept and a post that can't take it
named with why; "replace the photo with video 3" replaces it; the agent's media read names it "chat video 3", so
"is video 3 on post 1?" finds it.

The video is an AI video made in the chat: its chat attachment copies its library file (``source_asset_id``), as
``videos.chat`` registers it. Storage is the moto R2 fake; no model is called.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.agent_v2.actions import Batch, EditAction
from app.agents.graph.agent_v2.edit_adapters import media_fields
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.pipeline import post_media
from app.agents.graph.pipeline.post_photos import edit_attach_photos
from app.agents.graph.pipeline.schemas import EditPlan
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services import r2_storage
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.unit.agents.test_chat_photos_on_posts import SID, _photos

pytestmark = pytest.mark.db


def _ai_video(db, user, r2) -> ChatAttachment:
    """An AI video made in this chat: its library file and the chat attachment copying it."""
    asset_id, pid = uuid.uuid4(), uuid.uuid4()
    key = f"{user.id}/library/{asset_id}.mp4"
    r2.put_object(Bucket=r2_storage.settings.r2_bucket_name, Key=key, Body=b"clip")
    db.add(MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="video",
                      mime_type="video/mp4", file_size=4, file_name="v.mp4", status="uploaded", duration_seconds=8,
                      width=720, height=1280))
    now = datetime.now(timezone.utc)
    row = ChatAttachment(id=pid, user_id=user.id, session_id=SID, r2_key=key, incoming_key=f"chat-incoming/{user.id}/{pid}",
                         public_url=f"http://media/{key}", mime_type="video/mp4", file_size=4, width=720, height=1280,
                         status="uploaded", sent_at=now, expires_at=now + timedelta(days=30), source_asset_id=asset_id)
    db.add(row)
    db.commit()
    return row


def _state(user, rows, posts) -> dict:
    """The chat's numbering: photos first, then the videos (``videos.chat.entry``)."""
    entries = [{"n": n, "id": str(r.id), "url": r.public_url, "r2_key": r.r2_key, "mime": r.mime_type,
                **({"source_asset_id": str(r.source_asset_id), "ai_video": True} if r.source_asset_id else {})}
               for n, r in enumerate(rows, 1)]
    return {"_session_id": SID, "_user_id": str(user.id), "chat_photos": entries, "_turn_meta": {"photos": []},
            "posts": posts}


def _edit(state, target: str, **fields) -> list[str]:
    """One v2 edit action on board post ``target`` ("1"), as ``run_edit`` maps it to today's edit step."""
    post_id = state["posts"][int(target) - 1]["id"]
    action = EditAction(kind="edit", targets=[target], **fields)
    return asyncio.run(edit_attach_photos(state, EditPlan(**media_fields(state, action, post_id))))


def _media(db, state, index: int) -> list[PostMedia]:
    db.expire_all()
    post_id = state["posts"][index]["db_post_id"]
    return db.query(PostMedia).filter(PostMedia.post_id == uuid.UUID(str(post_id)),
                                      PostMedia.status == "uploaded").order_by(PostMedia.position).all()


def test_add_video_to_all_posts_puts_it_on_each_and_the_read_names_it(db, user, r2):
    photo = _photos(db, user, 1)[0]
    video = _ai_video(db, user, r2)
    state = _state(user, [photo, video], [make_session_post(id="a"), make_session_post(id="b")])

    assert _edit(state, "1", photos=[2]) == ["Added video 2 to post 1."]
    assert _edit(state, "2", photos=[2]) == ["Added video 2 to post 2."]

    for index in (0, 1):
        [row] = _media(db, state, index)
        assert row.media_type == "video" and row.asset_id == video.source_asset_id
    asyncio.run(post_media.load(state))
    assert [label for _item, label in post_media.labelled(state, "a")] == ["video, chat video 2"]
    assert "[2] 1: video, chat video 2" in post_media.post_media_block(state)


def test_all_posts_is_one_edit_action_per_post_as_for_photos():
    state = {"_turn_message": "add video 2 to all posts", "chat_photos": [
        {"n": 1, "id": "p1", "mime": "image/jpeg"}, {"n": 2, "id": "v2", "mime": "video/mp4"}],
        "posts": [{"id": "a", "post": "A"}, {"id": "b", "post": "B"}]}
    one = {"kind": "edit", "targets": ["1", "2"], "photos": [2]}
    each = [{"kind": "edit", "targets": [t], "photos": [2]} for t in ("1", "2")]
    assert "media_one_post" in [e["code"] for e in check_batch(state, Batch.model_validate({"actions": [one]}).actions, [])]
    assert check_batch(state, Batch.model_validate({"actions": each}).actions, []) == []


def test_a_post_whose_network_refuses_the_video_is_named_with_why(db, user, r2):
    """X takes a video alone: post 2 holds a photo, so video 2 goes on post 1 and post 2 is named."""
    photo = _photos(db, user, 1)[0]
    video = _ai_video(db, user, r2)
    state = _state(user, [photo, video], [make_session_post(id="a"), make_session_post(id="b")])
    assert _edit(state, "2", photos=[1]) == ["Added photo 1 to post 2."]

    assert _edit(state, "1", photos=[2]) == ["Added video 2 to post 1."]
    [refused] = _edit(state, "2", photos=[2])

    assert refused.startswith("Video 2 was not added to post 2: ") and len(refused) > len("Video 2 was not added to post 2: ")
    assert [m.media_type for m in _media(db, state, 1)] == ["image"]


def test_one_video_per_post_a_second_is_named(db, user, r2):
    first, second = _ai_video(db, user, r2), _ai_video(db, user, r2)
    state = _state(user, [first, second], [make_session_post(id="a")])
    assert _edit(state, "1", photos=[1]) == ["Added video 1 to post 1."]

    [refused] = _edit(state, "1", photos=[2])

    assert refused.startswith("Video 2 was not added to post 1: ")
    assert [m.asset_id for m in _media(db, state, 0)] == [first.source_asset_id]


def test_replace_the_photo_with_the_video_and_the_video_with_another(db, user, r2):
    photo = _photos(db, user, 1)[0]
    first, second = _ai_video(db, user, r2), _ai_video(db, user, r2)
    state = _state(user, [photo, first, second], [make_session_post(id="a")])
    _edit(state, "1", photos=[1])

    assert _edit(state, "1", photos=[2], photos_replace=True) == ["Took the earlier photo off post 1.",
                                                                  "Added video 2 to post 1."]
    assert [m.asset_id for m in _media(db, state, 0)] == [first.source_asset_id]
    assert _edit(state, "1", photos=[3], photos_replace=True) == ["Took the earlier video off post 1.",
                                                                  "Added video 3 to post 1."]
    assert [m.asset_id for m in _media(db, state, 0)] == [second.source_asset_id]
    assert _edit(state, "1", photos=[3]) == ["Video 3 is already on post 1."]


def test_a_video_takes_the_place_of_a_video_uploaded_to_the_post(db, user, r2):
    """"Use video 1 instead" on a draft whose video was uploaded to it (no chat copy): X takes one video, so the
    uploaded one comes off — before, it stayed and the chat video was refused."""
    from tests.factories import make_post, make_post_media

    draft = make_post(db, user, content="draft")
    make_post_media(db, draft, media_type="video")
    db.commit()
    video = _ai_video(db, user, r2)
    state = _state(user, [video], [make_session_post(id="a", saved_draft_id=str(draft.id))])

    assert _edit(state, "1", photos=[1], photos_replace=True) == ["Took the earlier video off post 1.",
                                                                  "Added video 1 to post 1."]
    db.expire_all()
    rows = db.query(PostMedia).filter(PostMedia.post_id == draft.id, PostMedia.status == "uploaded").all()
    assert [m.asset_id for m in rows] == [video.source_asset_id]
