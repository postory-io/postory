"""A YouTube video's cover set from the chat (``pipeline/settings_cover`` through ``set_settings``).

The cover is ``thumbnail_media_id``: a library file. A chat photo by its number goes to the
library, never onto the post; a library file by its id; one of the post's own media (a post made before the
setting) moves off the post's shared media; null removes it. A WebP, a video, another user's file or a missing
photo is refused with its line. Storage is the moto R2 fake; no model is called.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.media_undo import TURN_MEDIA_UNDO_KEY
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
from app.config import settings
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services import r2_storage
from tests.factories import make_post, make_user
from tests.factories.connections import make_connection
from tests.factories.posts import make_post_media
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.images import image_bytes

pytestmark = pytest.mark.db
SID = "chat-cover"
KEY = "thumbnail_media_id"


@pytest.fixture()
def user(db):
    u = make_user(db)
    db.commit()
    return u


def _youtube(db, user):
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt")
    draft = make_post(db, user, content="my video", status="draft", social_connection_id=yt.id)
    db.commit()
    return yt, draft


def _photo(db, user, mime="image/jpeg") -> ChatAttachment:
    now = datetime.now(timezone.utc)
    pid = uuid.uuid4()
    key = f"{user.id}/chat/{pid}.{mime.split('/')[1]}"
    r2_storage.upload_bytes(key, image_bytes(pid.hex), mime)
    row = ChatAttachment(id=pid, user_id=user.id, session_id=SID, r2_key=key, incoming_key=f"in/{pid}",
                         public_url=f"{settings.r2_public_url}/{key}", mime_type=mime, file_size=1000, width=2,
                         height=2, status="uploaded", sent_at=now, expires_at=now + timedelta(days=30))
    db.add(row)
    db.commit()
    return row


def _state(yt, draft, *photos, message="make photo 1 the cover of the YouTube video") -> dict:
    card = {"id": "p1", "post": "my video", "parts": None, "social_connection_id": str(yt.id), "accounts_set": True,
            "updated_at": "2026-11-28T08:00:00+00:00", "per_connection_settings": {str(yt.id): {"target": True}},
            "saved_draft_id": str(draft.id), "saved_revision": "2026-11-28T08:00:00+00:00"}
    return {"_turn_message": message, "_timezone": "UTC", "_session_id": SID, "social_connection_id": str(yt.id),
            "posts": [card], SCHEDULE_ACCOUNTS_KEY: {str(yt.id): "youtube"},
            "_connected_accounts": [{"id": str(yt.id), "platform": "youtube", "username": "me_yt"}],
            "chat_photos": [{"n": i, "id": str(p.id), "url": p.public_url, "r2_key": p.r2_key, "mime": p.mime_type}
                            for i, p in enumerate(photos, 1)]}


def _cover(user, state, value, quote="make photo 1 the cover"):
    state["_user_id"] = str(user.id)
    op = {"action": "set_settings", "list": "board", "position": 1,
          "settings": [{"key": KEY, "value": value, "value_quote": quote, "network": "youtube"}]}
    return run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [op]}))[0]


def _line(state, r) -> str:
    from app.agents.graph.schedule_finalize import result_line

    return result_line(state, {**r, "board_n": 1}, False)


def _stored(db, draft, yt):
    db.expire_all()
    return (draft.per_connection_settings or {}).get(str(yt.id), {}).get(KEY)


def _post_media(db, draft) -> list[PostMedia]:
    db.expire_all()
    return db.query(PostMedia).filter(PostMedia.post_id == draft.id, PostMedia.status == "uploaded").all()


def test_a_chat_photo_becomes_the_cover_in_the_library_never_on_the_post(db, user, r2):
    yt, draft = _youtube(db, user)
    photo = _photo(db, user)
    state = _state(yt, draft, photo)

    [r] = _cover(user, state, json.dumps({"chat_photo": 1}))  # the planners' reference (v1 and v2 alike)

    assert r["code"] == "setting_set", r
    stored = _stored(db, draft, yt)
    asset = db.get(MediaAsset, uuid.UUID(stored))
    assert asset.user_id == user.id and asset.keep_in_library and asset.mime_type == "image/jpeg"
    assert state["posts"][0]["per_connection_settings"][str(yt.id)][KEY] == stored
    assert _post_media(db, draft) == []  # never the post's shared media: no other network gets it
    assert _line(state, r) == "Post 1 — Cover on YouTube @me_yt: photo 1."
    [undo] = state[TURN_SETUP_UNDO_KEY]
    assert undo["post_id"] == "p1" and KEY not in (undo["before"]["per_connection_settings"].get(str(yt.id)) or {})


def test_a_library_file_changes_it_and_null_removes_it(db, user, r2):
    from tests.unit.mcp._media_support import make_asset

    yt, draft = _youtube(db, user)
    first, second = make_asset(db, user, name="one.png"), make_asset(db, user, name="two.png")
    draft.per_connection_settings = {str(yt.id): {"target": True, KEY: str(first.id)}}
    db.commit()
    state = _state(yt, draft, message="use two.png as the cover instead")
    state["posts"][0]["per_connection_settings"] = {str(yt.id): {"target": True, KEY: str(first.id)}}

    [r] = _cover(user, state, json.dumps(str(second.id)), quote="use two.png as the cover")
    assert r["code"] == "setting_set" and _stored(db, draft, yt) == str(second.id)
    assert _line(state, r) == 'Post 1 — Cover on YouTube @me_yt: "two.png" from your library.'

    state["_turn_message"] = "no cover"
    [r] = _cover(user, state, "null", quote="no cover")
    assert r["code"] == "setting_set" and _stored(db, draft, yt) is None
    assert _line(state, r) == "Post 1 — Cover on YouTube @me_yt: none."


def test_a_webp_or_video_photo_another_users_file_and_a_missing_photo_are_refused(db, user, r2):
    from tests.unit.mcp._media_support import make_asset

    yt, draft = _youtube(db, user)
    webp, video = _photo(db, user, "image/webp"), _photo(db, user, "video/mp4")
    other = make_user(db)
    theirs = make_asset(db, other, name="theirs.png")
    db.commit()
    state = _state(yt, draft, webp, video, message="make photo 1 the cover, photo 2, theirs, photo 7")
    before = db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count()

    for value, code, line in (
        ({"chat_photo": 1}, "cover_unsupported_type", "A YouTube cover must be a JPEG or PNG image"),
        ({"chat_photo": 2}, "cover_unsupported_type", "That's a video"),
        (str(theirs.id), "cover_unavailable", "That file isn't in your media library"),
        ({"chat_photo": 7}, "cover_no_photo", "There is no photo 7 in this chat"),
        ("photo 1", "cover_needs_file", "Which photo should be the YouTube cover?"),
    ):
        [r] = _cover(user, state, json.dumps(value), quote="make photo 1 the cover")
        assert r["code"] == code and not r["ok"], (value, r)
        assert _line(state, r).startswith(line), _line(state, r)
    assert _stored(db, draft, yt) is None
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == before  # nothing saved on the way


def test_a_photo_beside_the_video_moves_off_the_shared_media_and_undo_has_both_halves(db, user, r2):
    yt, draft = _youtube(db, user)
    key = f"media/{user.id}/legacy.png"
    r2_storage.upload_bytes(key, image_bytes("legacy"), "image/png")
    video = make_post_media(db, draft, media_type="video", position=0)
    photo = make_post_media(db, draft, media_type="image", mime_type="image/png", r2_key=key, position=1,
                            file_size=len(image_bytes("legacy")))
    db.commit()
    video_id, photo_id = str(video.id), str(photo.id)
    state = _state(yt, draft, message="make that photo the cover")

    [r] = _cover(user, state, json.dumps(photo_id), quote="make that photo the cover")

    assert r["code"] == "setting_set" and r["params"].get("moved") is True, r
    asset = db.get(MediaAsset, uuid.UUID(_stored(db, draft, yt)))
    assert asset.keep_in_library and asset.mime_type == "image/png"
    left = [str(m.id) for m in _post_media(db, draft)]
    assert left == [video_id]  # the video stays; the photo is the cover alone  # the video stays, the photo is the cover alone
    assert _line(state, r) == ("Post 1 — Cover on YouTube @me_yt: the photo that was on the post. I took it off "
                               "the post's media, so your other networks won't get it.")
    [media_undo] = state[TURN_MEDIA_UNDO_KEY]
    assert {m["id"] for m in media_undo["before"]} == {video_id, photo_id}
    assert state[TURN_SETUP_UNDO_KEY] and state["posts"][0]["media_rev"] == 1


def test_v2_maps_a_photo_number_to_the_resolvers_reference_and_checks_it():
    from app.agents.graph.agent_v2.actions import ScheduleAction
    from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
    from app.agents.graph.agent_v2.refs import Targets
    from app.agents.graph.agent_v2.validate import check_schedule

    action = ScheduleAction.model_validate({"kind": "schedule", "op": "set_settings", "targets": ["1"], "settings": [
        {"key": KEY, "value": "", "photo": 2, "value_quote": "make it the cover", "network": "youtube"}]})
    [op] = schedule_ops(action, Targets(board=["p1"]))
    assert json.loads(op["settings"][0]["value"]) == {"chat_photo": 2}

    state = {"_turn_message": "make it the cover", "posts": [{"id": "p1", "post": "v"}],
             "chat_photos": [{"n": 1, "id": "a", "mime": "image/jpeg"}]}
    errors = check_schedule(state, 1, action, [action])
    assert [(e["field"], e["code"]) for e in errors] == [("settings.photo", "no_such_photo")]


def test_undo_takes_the_cover_back_and_puts_the_moved_photo_back_on_the_post(db, user, r2):
    import asyncio
    from copy import deepcopy

    from app.agents.graph.pipeline.manage_undo import run_undo
    from app.agents.tools.post_undo import LAST_CHANGE_KEY, change_delta

    yt, draft = _youtube(db, user)
    key = f"media/{user.id}/legacy2.png"
    r2_storage.upload_bytes(key, image_bytes("legacy2"), "image/png")
    make_post_media(db, draft, media_type="video", position=0)
    photo = make_post_media(db, draft, media_type="image", mime_type="image/png", r2_key=key, position=1,
                            file_size=len(image_bytes("legacy2")))
    db.commit()
    photo_id = str(photo.id)
    state = _state(yt, draft, message="make that photo the cover")
    start = deepcopy(state)
    [r] = _cover(user, state, json.dumps(photo_id), quote="make that photo the cover")
    assert r["params"]["moved"] is True
    state[LAST_CHANGE_KEY] = change_delta(start, state["posts"], [], setup=state.pop(TURN_SETUP_UNDO_KEY),
                                          media=state.pop(TURN_MEDIA_UNDO_KEY))[LAST_CHANGE_KEY]

    result = asyncio.run(run_undo(state))

    assert result["success"], result
    assert _stored(db, draft, yt) is None
    kinds = sorted(m.media_type for m in _post_media(db, draft))
    assert kinds == ["image", "video"]  # the photo is back beside the video, from its library copy


def test_the_receipt_cards_undo_puts_the_moved_photo_back_too(db, user, r2):
    import asyncio

    from app.agents.graph.pipeline.setup_receipt import setup_cards
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services.sessions.setup_card_undo import undo_setup_card

    yt, draft = _youtube(db, user)
    key = f"media/{user.id}/legacy3.png"
    r2_storage.upload_bytes(key, image_bytes("legacy3"), "image/png")
    make_post_media(db, draft, media_type="video", position=0)
    photo = make_post_media(db, draft, media_type="image", mime_type="image/png", r2_key=key, position=1,
                            file_size=len(image_bytes("legacy3")))
    db.commit()
    photo_id = str(photo.id)
    state = _state(yt, draft, message="make that photo the cover")
    _cover(user, state, json.dumps(photo_id), quote="make that photo the cover")
    [card] = setup_cards(state, state["posts"], state[TURN_SETUP_UNDO_KEY])
    assert card["undo"]["media"]["post_id"] == "p1"
    state[ACTION_CARDS_LOG_KEY] = [{"ts": 0, "cards": [card]}]
    state[TURN_SETUP_UNDO_KEY] = state[TURN_MEDIA_UNDO_KEY] = None

    delta = asyncio.run(undo_setup_card(state, str(user.id), card["offer_id"]))

    assert _stored(db, draft, yt) is None
    assert sorted(m.media_type for m in _post_media(db, draft)) == ["image", "video"]
    assert delta[ACTION_CARDS_LOG_KEY][0]["cards"][0]["undone"] is True


def test_the_v1_planner_sees_each_youtube_cover_the_posts_media_and_the_chats_photos(db, user, r2):
    import asyncio

    from app.agents.graph.pipeline.settings_cover import cover_block
    from app.services.sessions.card_issues import load_card_facts
    from tests.unit.mcp._media_support import make_asset

    yt, draft = _youtube(db, user)
    video = make_post_media(db, draft, media_type="video", position=0)
    first = make_asset(db, user, name="thumb.png")
    draft.per_connection_settings = {str(yt.id): {"target": True, KEY: str(first.id)}}
    db.commit()
    photo = _photo(db, user)
    state = _state(yt, draft, photo)
    state["posts"][0]["per_connection_settings"] = {str(yt.id): {"target": True, KEY: str(first.id)}}
    state["_user_id"] = str(user.id)

    block = asyncio.run(cover_block(state, load_card_facts(str(user.id), state)))

    assert "YOUTUBE COVERS" in block
    assert f"post 1, youtube @me_yt: cover file_id {first.id} (image, thumb.png)" in block
    assert f"media_id {video.id} (video" in block and "Photos in this chat" in block
    assert asyncio.run(cover_block({**state, "posts": []}, [])) == ""


def test_a_post_with_no_youtube_account_gets_no_cover_block(db, user, r2):
    import asyncio

    from app.agents.graph.pipeline.settings_cover import cover_block

    assert asyncio.run(cover_block({"_user_id": str(user.id), "posts": [{"id": "p1"}]},
                                   [{"accounts": [{"id": str(uuid.uuid4()), "settings": {}}]}])) == ""
