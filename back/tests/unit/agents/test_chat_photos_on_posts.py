"""Chat photos onto posts: the target, the copy, the limits,
the create turn (a same-turn schedule carries the media), the edit turn.

``post_photos`` runs the attach on its own ``SessionLocal``; ``db.expire_all()``
makes this session see it. Storage is the moto R2 fake; no model is called.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.create_place import create_place_node, remember_plan_actions
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from app.agents.graph.pipeline.plan_actions import EditImageFields, PlanActionFields
from app.agents.graph.pipeline.post_photos import attach_create_photos, edit_attach_photos
from app.agents.graph.pipeline.schemas import PostPlan
from app.config import settings
from app.models.chat_attachment import ChatAttachment
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from app.services import r2_storage
from app.services.chat_attachments.attach import (
    AttachRefused,
    attach_photos,
    card_target,
    photo_platform,
)
from app.services.studio_drafts import save_session_post
from tests.factories import make_credit_purchase, make_post, make_post_media, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.images import image_bytes

pytestmark = pytest.mark.db
SID = "chat-1"


def _photos(db, user, count: int, sid: str = SID) -> list[ChatAttachment]:
    now = datetime.now(timezone.utc)
    rows = []
    for _ in range(count):
        pid = uuid.uuid4()
        key = f"{user.id}/chat/{pid}.jpg"
        r2_storage.upload_bytes(key, image_bytes(pid.hex), "image/jpeg")
        rows.append(ChatAttachment(
            id=pid, user_id=user.id, session_id=sid, r2_key=key, incoming_key=f"chat-incoming/{user.id}/{pid}",
            public_url=f"{settings.r2_public_url}/{key}", mime_type="image/jpeg", file_size=1000,
            width=40, height=30, status="uploaded", sent_at=now, expires_at=now + timedelta(days=30),
        ))
    db.add_all(rows)
    db.commit()
    return rows


def _registry(rows, this_turn=()) -> dict:
    return {
        "_session_id": SID,
        "chat_photos": [{"n": i, "id": str(r.id), "url": r.public_url, "r2_key": r.r2_key}
                        for i, r in enumerate(rows, 1)],
        "_turn_meta": {"photos": [str(r.id) for r in this_turn]},
    }


def _media(db, post_id) -> list[PostMedia]:
    db.expire_all()
    return db.query(PostMedia).filter(PostMedia.post_id == uuid.UUID(str(post_id)),
                                      PostMedia.status == "uploaded").order_by(PostMedia.position).all()


# --------------------------------------------------------------------------- #
# the service
# --------------------------------------------------------------------------- #
def test_the_target_is_the_saved_draft_else_the_shadow_else_a_new_shadow(db, user, r2):
    draft = make_post(db, user, content="saved", status="draft")
    shadow = make_post(db, user, content="shadow", status="session_shadow")
    db.commit()
    assert card_target(db, user, {}, make_session_post(saved_draft_id=str(draft.id),
                                                        db_post_id=str(shadow.id)))[0].id == draft.id
    assert card_target(db, user, {}, make_session_post(db_post_id=str(shadow.id))) == (shadow, False)
    made, created = card_target(db, user, {}, make_session_post(post="fresh"))
    assert created and made.status == "session_shadow" and made.content == "fresh"

    gone = make_post(db, user, content="sent", status="published")
    db.commit()
    with pytest.raises(AttachRefused) as refused:
        card_target(db, user, {}, make_session_post(saved_draft_id=str(gone.id)))
    assert refused.value.code == "saved_draft_gone"


def test_a_copy_lands_on_the_post_once_and_joins_the_library(db, user, r2):
    rows = _photos(db, user, 1)
    post = make_session_post()
    outcome = attach_photos(db, user, {}, post, [(1, rows[0])], platform="x")
    assert outcome.created_shadow and outcome.added == [1]
    media = _media(db, outcome.post_id)
    assert len(media) == 1 and media[0].file_name.startswith("chat-photo-1-") and media[0].width == 40
    from app.models.media_asset import MediaAsset
    assert media[0].r2_key == db.get(MediaAsset, media[0].asset_id).r2_key
    assert media[0].r2_key.startswith(f"{user.id}/library/")
    assert r2_storage.head_object(media[0].r2_key) is not None
    assert media[0].asset_id is not None  # into the library, like every post image

    again = attach_photos(db, user, {}, {**post, "db_post_id": outcome.post_id}, [(1, rows[0])], platform="x")
    assert again.added == [] and again.already == [1] and len(_media(db, outcome.post_id)) == 1


def test_bluesky_takes_four_and_the_rest_are_named(db, user, r2):
    rows = _photos(db, user, 5)
    outcome = attach_photos(db, user, {}, make_session_post(), list(enumerate(rows, 1)), platform="bluesky")
    assert outcome.added == [1, 2, 3, 4] and outcome.left_out == [5]
    assert outcome.notes == ["Bluesky takes 4 photos per post, so the first 4 were added; photo 5 left out."]
    assert len(_media(db, outcome.post_id)) == 4


def test_instagram_takes_ten_without_any_connected_account(db, user, r2):
    rows = _photos(db, user, 6)
    post = make_session_post(content_platform="instagram")
    platform = photo_platform({}, post)
    assert platform == "instagram"
    outcome = attach_photos(db, user, {}, post, list(enumerate(rows, 1)), platform=platform)
    assert outcome.added == [1, 2, 3, 4, 5, 6] and not outcome.notes
    assert photo_platform({"social_connection_platform": "threads"}, make_session_post()) == "threads"
    assert photo_platform({}, make_session_post(), "bluesky") == "bluesky"
    assert photo_platform({}, make_session_post()) == "x"


def test_replace_takes_the_earlier_chat_photo_off(db, user, r2):
    rows = _photos(db, user, 2)
    first = attach_photos(db, user, {}, make_session_post(), [(1, rows[0])], platform="x")
    post = make_session_post(db_post_id=first.post_id)
    swapped = attach_photos(db, user, {}, post, [(2, rows[1])], platform="x", replace=True)
    assert swapped.removed == 1 and swapped.added == [2]
    assert [m.file_name.split("-")[2] for m in _media(db, first.post_id)] == ["2"]


def _numbers(db, post_id) -> list[str]:
    """The chat numbers of the photos on the post, its waiting (``unplaced``) files failing the test."""
    rows = _media(db, post_id)
    assert not any(m.unplaced for m in rows)
    return [m.file_name.split("-")[2] for m in rows]


def _replace_turn(user, rows, post_id) -> tuple[dict, list[str]]:
    """"Use photo N instead" for the last of ``rows`` on a post that holds the others: ``(state, the lines)``."""
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [make_session_post(id="a", db_post_id=post_id)]}
    return state, asyncio.run(edit_attach_photos(state, _edit_plan(photos_add=[len(rows)], photos_replace=True)))


def _storage_down(*_args, **_kwargs):
    raise RuntimeError("storage is down")


def test_a_replacement_the_network_refuses_leaves_the_old_photo(db, user, r2):
    rows = _photos(db, user, 2)
    first = attach_photos(db, user, {}, make_session_post(), [(1, rows[0])], platform="threads")
    rows[1].file_size = 50_000_000  # over the network's image limit
    db.commit()

    kept = attach_photos(db, user, {}, make_session_post(db_post_id=first.post_id), [(2, rows[1])],
                         platform="threads", replace=True)

    assert kept.added == [] and kept.removed == 0 and [n for n, _why in kept.refused] == [2]
    assert _numbers(db, first.post_id) == ["1"]


@pytest.mark.parametrize("failure", ["quota", "storage"])
def test_a_replacement_that_is_not_stored_leaves_the_old_photo(db, user, r2, monkeypatch, failure):
    from app.services import media as media_service
    from app.services.plan_limits import LimitExceeded

    rows = _photos(db, user, 2)
    first = attach_photos(db, user, {}, make_session_post(), [(1, rows[0])], platform="x")

    def _full(*_args, **_kwargs):
        raise LimitExceeded("media_library_full", "media_library", 1, 1, "free")

    if failure == "quota":
        monkeypatch.setattr(media_service, "check_upload_quota", _full)
    else:
        monkeypatch.setattr(r2_storage, "copy_object", _storage_down)

    state, lines = _replace_turn(user, rows, first.post_id)

    assert len(lines) == 1 and "couldn't be added" in lines[0]
    assert _numbers(db, first.post_id) == ["1"] and not state["posts"][0].get("media_rev")
    assert db.query(PostMedia).filter(PostMedia.post_id == uuid.UUID(first.post_id)).count() == 1


def test_an_old_file_the_library_never_had_outlives_a_replacement_that_is_not_stored(db, user, r2, monkeypatch):
    """Its removal deletes the stored file itself, so there is no putting it back."""
    rows = _photos(db, user, 1)
    draft = make_post(db, user, content="draft")
    old = make_post_media(db, draft, media_type="image")
    db.commit()
    assert old.asset_id is None
    dropped: list[str] = []
    monkeypatch.setattr("app.services.media.delete_object", dropped.append)
    monkeypatch.setattr(r2_storage, "copy_object", _storage_down)
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [make_session_post(id="a", saved_draft_id=str(draft.id))]}

    asyncio.run(edit_attach_photos(state, _edit_plan(photos_add=[1], photos_replace=True)))

    assert [m.id for m in _media(db, draft.id)] == [old.id] and old.r2_key not in dropped


def test_a_replace_puts_on_what_was_stored_and_names_what_was_not(db, user, r2, monkeypatch):
    rows = _photos(db, user, 3)
    first = attach_photos(db, user, {}, make_session_post(), [(1, rows[0])], platform="x")
    real, down = r2_storage.copy_object, rows[2].r2_key

    def _copy(source, *args, **kwargs):
        return _storage_down() if source == down else real(source, *args, **kwargs)

    monkeypatch.setattr(r2_storage, "copy_object", _copy)
    swapped = attach_photos(db, user, {}, make_session_post(db_post_id=first.post_id),
                            [(2, rows[1]), (3, rows[2])], platform="x", replace=True)

    assert swapped.removed == 1 and swapped.added == [2]
    assert swapped.refused == [(3, "storage is unavailable right now")]
    assert _numbers(db, first.post_id) == ["2"]


def test_a_replace_whose_second_removal_fails_says_what_came_off(db, user, r2, monkeypatch):
    from app.services import media as media_service

    rows = _photos(db, user, 3)
    first = attach_photos(db, user, {}, make_session_post(), [(1, rows[0]), (2, rows[1])], platform="x")
    real, taken = media_service.delete_media, []

    def _delete(session, user_id, media_id):
        if taken:
            raise RuntimeError("storage is down")
        taken.append(media_id)
        real(session, user_id, media_id)

    monkeypatch.setattr(media_service, "delete_media", _delete)
    state, lines = _replace_turn(user, rows, first.post_id)

    assert lines == ["Took the earlier photo off post 1.", "Added photo 3 to post 1.",
                     "Some of the earlier media couldn't be taken off the post. Remove it from the post's media row."]
    assert _numbers(db, first.post_id) == ["2", "3"] and state["posts"][0]["media_rev"] == 1


@pytest.mark.parametrize("olds", [1, 2])
def test_a_replace_goes_on_when_the_user_takes_an_old_photo_off_meanwhile(db, user, r2, monkeypatch, olds):
    from app.services import media as media_service
    from app.services.chat_attachments import attach

    rows = _photos(db, user, olds + 1)
    first = attach_photos(db, user, {}, make_session_post(), list(enumerate(rows[:olds], 1)), platform="x")
    real, by_user = attach.remove_media, []

    def _remove(session, owner, post_id, media_ids):
        if not by_user:  # the user's own delete, just before the replace's
            by_user.extend(media_ids)
            media_service.delete_media(session, owner.id, media_ids[0])
        real(session, owner, post_id, media_ids)

    monkeypatch.setattr(attach, "remove_media", _remove)
    swapped = attach_photos(db, user, {}, make_session_post(db_post_id=first.post_id),
                            [(olds + 1, rows[olds])], platform="x", replace=True)

    assert swapped.added == [olds + 1] and swapped.removed == olds - 1  # only what the replace itself took off
    assert swapped.refused == [] and swapped.notes == []
    assert _numbers(db, first.post_id) == [str(olds + 1)]


def test_a_replace_on_a_post_that_starts_publishing_meanwhile_changes_nothing(db, user, r2, monkeypatch):
    from fastapi import HTTPException

    from app.services.chat_attachments import attach

    rows = _photos(db, user, 2)
    first = attach_photos(db, user, {}, make_session_post(), [(1, rows[0])], platform="x")

    def _busy(*_args, **_kwargs):
        raise HTTPException(409, "This post is being published right now.")

    monkeypatch.setattr(attach, "remove_media", _busy)
    _state, lines = _replace_turn(user, rows, first.post_id)

    assert lines == ["This post is being published right now."]
    assert _numbers(db, first.post_id) == ["1"]
    assert db.query(PostMedia).filter(PostMedia.post_id == uuid.UUID(first.post_id)).count() == 1


# --------------------------------------------------------------------------- #
# the create turn
# --------------------------------------------------------------------------- #
def _create_state(user, rows, posts, **extra) -> dict:
    state = {**_registry(rows, this_turn=rows), "_user_id": str(user.id), "posts": [], **extra}
    for post in posts:
        state[f"_pending_post:{post['id']}"] = post
    state[PENDING_CREATED_KEY] = {"request": "x", "post_ids": [p["id"] for p in posts], "count": len(posts)}
    return state


def test_a_create_turn_puts_this_turns_photo_on_its_post(db, user, r2):
    rows = _photos(db, user, 1)
    post = make_session_post(id="a", content_platform="instagram")
    state = _create_state(user, rows, [post])

    staged, notes = asyncio.run(attach_create_photos(state, [post], {"photos": []}))

    pending = state["_pending_post:a"]
    assert pending["db_post_id"] and pending["media_rev"] == 1 and staged == [pending]
    assert notes == ["Added photo 1 to post 1."]
    assert len(_media(db, pending["db_post_id"])) == 1
    # A later save (the card's Save, or a placement) copies the photo onto the draft.
    db.expire_all()
    draft = save_session_post(db, user, state, pending).post
    assert len(_media(db, draft.id)) == 1


def test_a_post_for_each_photo_gets_its_own(db, user, r2):
    rows = _photos(db, user, 2)
    posts = [make_session_post(id="a"), make_session_post(id="b")]
    state = _create_state(user, rows, posts)
    asyncio.run(attach_create_photos(state, posts, {"photos": [1, 2], "photos_one_each": True}))
    first, second = (_media(db, state[f"_pending_post:{k}"]["db_post_id"]) for k in "ab")
    assert [m.file_name.split("-")[2] for m in first] == ["1"]
    assert [m.file_name.split("-")[2] for m in second] == ["2"]


def test_a_same_turn_schedule_carries_the_photo_to_the_scheduled_post(db, user, r2, fake_redis, monkeypatch):
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    make_credit_purchase(db, user, credits=100)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    rows = _photos(db, user, 1)
    when = (datetime.now(timezone.utc) + timedelta(days=21)).strftime("%Y-%m-%dT09:00")
    message = f"a post with photo 1 on X, schedule it on {when[:10]} 9:00"
    post = make_session_post(id="a", social_connection_id=str(conn.id), post="Morning light")
    state = _create_state(user, rows, [post], _turn_message=message, _timezone="UTC",
                          social_connection_id=str(conn.id))
    remember_plan_actions(state, PostPlan(
        brief="Morning light", photos=[1], placement_where="at", placement_schedule=True, placement_quote="schedule it",
        placement_at=when, placement_at_quote=f"{when[:10]} 9:00",
    ))

    event = asyncio.run(create_place_node(FakeCtx(state=state), {"created": True, "notes": []}))

    assert "Added photo 1 to post 1." in event.output["notes"]
    db.expire_all()
    scheduled = db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).one()
    assert scheduled.scheduled_at.strftime("%Y-%m-%dT%H:%M") == when
    assert len(_media(db, scheduled.post_id)) == 1
    assert db.get(Post, scheduled.post_id).status != "session_shadow"


def test_plan_fields_take_numbers_only():
    plan = PlanActionFields(photos=["2", 1, "x", 2, 0], photos_one_each=True)
    assert plan.photos == [2, 1] and plan.photos_one_each
    edit = EditImageFields(photos_add=[3, "3"], photos_replace=True)
    assert edit.photos_add == [3] and edit.photos_replace


# --------------------------------------------------------------------------- #
# the edit turn
# --------------------------------------------------------------------------- #
def _edit_plan(**fields):
    from app.agents.graph.pipeline.schemas import EditPlan

    return EditPlan(**fields)


def test_an_edit_adds_a_photo_to_the_post_it_names(db, user, r2):
    rows = _photos(db, user, 2)
    posts = [make_session_post(id="a"), make_session_post(id="b")]
    state = {**_registry(rows), "_user_id": str(user.id), "posts": posts}

    lines = asyncio.run(edit_attach_photos(state, _edit_plan(photos_add=[2], referenced_position=2)))

    assert lines == ["Added photo 2 to post 2."]
    board = {p["id"]: p for p in state["posts"]}
    assert board["b"]["db_post_id"] and board["b"]["media_rev"] == 1 and not board["a"].get("db_post_id")
    assert len(_media(db, board["b"]["db_post_id"])) == 1


def test_a_photo_for_a_published_post_goes_on_a_new_draft_copying_it(db, user, r2):
    """"add it to post 1" on a post that went out — a new draft copying it."""
    rows = _photos(db, user, 1)
    sent = make_post(db, user, content="went out", status="published")
    db.commit()
    state = {**_registry(rows), "_user_id": str(user.id),
             "posts": [make_session_post(id="a", saved_draft_id=str(sent.id), content_platform="x")]}

    lines = asyncio.run(edit_attach_photos(state, _edit_plan(photos_add=[1])))

    assert lines == ["Post 1 is already published, so I made post 2 — a draft with photo 1."]
    a, b = state["posts"]
    assert a["id"] == "a" and not a.get("media_rev")
    copy = db.get(Post, uuid.UUID(b["saved_draft_id"]))
    assert copy.status == "draft" and copy.content == "went out" and len(_media(db, copy.id)) == 1
    assert state["chat_photos"][0].get("put_on_post")


def test_use_this_one_instead_replaces_the_earlier_photo(db, user, r2):
    rows = _photos(db, user, 2)
    post = make_session_post(id="a")
    state = {**_registry(rows, this_turn=[rows[0]]), "_user_id": str(user.id), "posts": [post]}
    asyncio.run(edit_attach_photos(state, _edit_plan(photos_add=[1])))
    state["_turn_meta"] = {"photos": [str(rows[1].id)]}

    lines = asyncio.run(edit_attach_photos(state, _edit_plan(photos_replace=True)))

    assert lines == ["Took the earlier photo off post 1.", "Added photo 2 to post 1."]
    shadow = state["posts"][0]["db_post_id"]
    assert [m.file_name.split("-")[2] for m in _media(db, shadow)] == ["2"]
    assert state["posts"][0]["media_rev"] == 2


def test_an_edit_with_no_post_or_an_unknown_photo_says_so(db, user, r2):
    rows = _photos(db, user, 1)
    empty = {**_registry(rows), "_user_id": str(user.id), "posts": []}
    assert "no posts" in asyncio.run(edit_attach_photos(empty, _edit_plan(photos_add=[1])))[0]
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [make_session_post(id="a")]}
    lines = asyncio.run(edit_attach_photos(state, _edit_plan(photos_add=[7])))
    assert lines == ["There is no photo 7 in this chat to add (deleted, expired or never sent)."]


def test_an_edit_plan_with_only_photos_is_answered_with_the_receipt(db, user, r2):
    from app.agents.graph.pipeline.edit_plan_resolution import resolve_edit_plan
    from app.agents.graph.pipeline.post_photos import ATTACH_NOTES_KEY

    rows = _photos(db, user, 1)
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [make_session_post(id="a")]}
    plan, answer = asyncio.run(resolve_edit_plan(FakeCtx(state=state), {"photos_add": [1], "operations": []}))
    assert plan is None and answer == "Added photo 1 to post 1." and state[ATTACH_NOTES_KEY] is None


def test_a_photo_ask_in_a_chat_with_no_live_photo_says_to_attach_one(db, user, r2):
    """"add a photo to post 1" with no photo left in the chat — the planner flags the
    ask (photo_to_post, no number fits) and code answers it, never the planner's refusal."""
    from app.agents.graph.pipeline.edit_plan_resolution import resolve_edit_plan
    from app.agents.graph.pipeline.post_photos import NO_PHOTOS_NOTE
    from app.services.chat_attachments.registry import REMOVED_KEY

    posts = [make_session_post(id="a")]
    never = {"_session_id": SID, "_user_id": str(user.id), "posts": posts}
    plan, answer = asyncio.run(resolve_edit_plan(FakeCtx(state=never), {"photo_to_post": True, "operations": []}))
    assert plan is None and answer == NO_PHOTOS_NOTE

    rows = _photos(db, user, 1)
    deleted = {**_registry(rows), REMOVED_KEY: [str(rows[0].id)], "_user_id": str(user.id), "posts": posts}
    assert asyncio.run(edit_attach_photos(deleted, _edit_plan(photo_to_post=True))) == [NO_PHOTOS_NOTE]
    # With a live photo, "add the photo to post 1" (no number, none sent) takes the newest.
    live = {**_registry(rows), "_user_id": str(user.id), "posts": posts}
    assert asyncio.run(edit_attach_photos(live, _edit_plan(photo_to_post=True))) == ["Added photo 1 to post 1."]


def test_an_unnumbered_photo_ask_takes_the_newest_and_names_it(db, user, r2):
    """"add the photo to it" with two photos and none sent puts photo 2 on the post."""
    rows = _photos(db, user, 2)
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [make_session_post(id="a")]}
    assert asyncio.run(edit_attach_photos(state, _edit_plan(photo_to_post=True))) == ["Added photo 2 to post 1."]
    named = {**_registry(rows), "_user_id": str(user.id), "posts": [make_session_post(id="b")]}
    assert asyncio.run(edit_attach_photos(named, _edit_plan(photo_to_post=True, photos_add=[1]))) == ["Added photo 1 to post 1."]


def test_mixed_attachment_receipts_use_the_mime_of_each_item(db, user, r2, monkeypatch):
    from app.agents.graph.pipeline.post_photos import receipt_lines
    from app.services.chat_attachments import attach

    photos = _photos(db, user, 3)
    for attachment in photos[1:]:
        attachment.mime_type = "video/mp4"  # Keep .jpg filenames to catch filename guessing.
    db.commit()
    post = make_session_post(id="tile")
    monkeypatch.setattr(attach, "attach_chat_photo", lambda *a, **kw: object())
    result = attach.attach_photos(db, user, {}, post, list(enumerate(photos, 1)), platform="x")
    assert receipt_lines([post], [("tile", result, "")]) == ["Added photo 1 and videos 2–3 to post 1."]
    several = [make_session_post(id=i) for i in ("a", "b", "c")]
    assert receipt_lines(several, [(p["id"], result, "") for p in several]) == [
        "Added photo 1 and videos 2–3 to posts 1–3."]  # one line, not one a post
    result.already, result.added = result.added, []
    assert receipt_lines([post], [("tile", result, "")]) == ["Photo 1 and videos 2–3 are already on post 1."]


def test_delete_it_after_an_image_means_that_image_on_its_post():
    # Two posts, none selected — the last image turn's post and the image it put there.
    from app.agents.graph.pipeline.post_photos import _last_image_post
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    posts = [{"id": "a", "post": "A"}, {"id": "b", "post": "B"}]
    image = {"kind": "image", "placed": {"session_post_id": "b", "media_id": "m7"}}
    state = {"posts": posts, ACTION_CARDS_LOG_KEY: [{"cards": [{"kind": "receipt"}]}, {"cards": [image]}]}
    assert _last_image_post(state) == (posts[1], ["m7"])
    two = {"kind": "image", "placed": {"session_post_id": "a", "media_id": "m8"}}
    assert _last_image_post({**state, ACTION_CARDS_LOG_KEY: [{"cards": [image, two]}]}) == (None, [])
    assert _last_image_post({"posts": posts}) == (None, [])
    # An image drawn on a post outside a turn is the chat's newest one too.
    log = [{"cards": [image]}, {"outside": True, "cards": [two]}]
    assert _last_image_post({**state, ACTION_CARDS_LOG_KEY: log}) == (posts[0], ["m8"])


@pytest.mark.parametrize("photos,said", [
    ([1, 2, 3], "so photo 3 got no post of its own — ask for a post for it too."),
    ([1, 2, 3, 4], "so photos 3–4 got no post of their own — ask for a post for them too."),
])
def test_one_each_leftover_photos_are_said_in_the_right_number(monkeypatch, photos, said):
    # Fewer posts than photos, one each — the rest are named, "it" for one, "them" for more.
    from app.agents.graph.pipeline import post_photos

    monkeypatch.setattr(post_photos, "chosen_photos", lambda state, named: ([(n, f"id{n}") for n in named], []))
    monkeypatch.setattr(post_photos, "_attach", lambda *a: [])
    posts = [{"id": "a", "post": "A"}, {"id": "b", "post": "B"}]
    _staged, notes = asyncio.run(attach_create_photos(
        {"_user_id": "u", "posts": posts}, posts, {"photos": photos, "photos_one_each": True}))
    assert any(said in note for note in notes), notes


def test_one_each_leftover_counts_this_turns_photos_the_planner_did_not_name(monkeypatch):
    # Three photos sent, the planner names only [1, 2] for two posts — photo 3 is still said.
    from app.agents.graph.pipeline import post_photos

    monkeypatch.setattr(post_photos, "chosen_photos", lambda state, named: ([(n, f"id{n}") for n in named], []))
    monkeypatch.setattr(post_photos, "this_turn_numbers", lambda state: [1, 2, 3])
    monkeypatch.setattr(post_photos, "_attach", lambda *a: [])
    posts = [{"id": "a", "post": "A"}, {"id": "b", "post": "B"}]
    _staged, notes = asyncio.run(attach_create_photos(
        {"_user_id": "u", "posts": posts}, posts, {"photos": [1, 2], "photos_one_each": True}))
    assert any("so photo 3 got no post of its own — ask for a post for it too." in n for n in notes), notes
    _staged, notes = asyncio.run(attach_create_photos(
        {"_user_id": "u", "posts": posts}, posts, {"photos": [1, 2, 3], "photos_one_each": False}))
    assert not any("no post of" in n for n in notes), notes


def test_an_edited_images_alt_is_what_it_shows_never_the_edit_instruction(db, user, r2):
    """An edit's prompt ("Keep the scene, but show snow…") is an instruction, not a
    description. The planner's alt wins; with none, an edit gets no alt and a fresh draw its prompt."""
    from app.agents.shared.constants import IMAGE_ALTS_KEY
    from app.models.image_generation import ImageGeneration
    from app.services.chat_attachments.attach import photo_alt

    def made(prompt, references):
        [photo] = _photos(db, user, 1)
        row = ImageGeneration(user_id=user.id, prompt=prompt, model="google/gemini-nano-banana-3", aspect="1:1",
                              status="succeeded", price_credits=6, idempotency_key=uuid.uuid4(),
                              references=references, chat_attachment_id=photo.id)
        db.add(row)
        db.flush()
        return photo, row

    edit, edit_row = made("Keep the scene, but show snow falling outside", [{"kind": "chat_photo", "id": "p4"}])
    fresh, _ = made("A mountain cabin in winter", [])
    assert photo_alt({}, edit, "x", db) is None
    assert photo_alt({}, fresh, "x", db) == "A mountain cabin in winter"
    state = {IMAGE_ALTS_KEY: {str(edit_row.id): "A cozy cafe with snow falling outside the windows"}}
    assert photo_alt(state, edit, "x", db) == "A cozy cafe with snow falling outside the windows"


def test_a_photo_put_on_a_post_is_marked_so_its_card_reads_no_longer_on_a_post_once_off():
    """Photo 3, left in the chat by its turn, put on post 1 and removed, kept reading
    "Not attached — no post was chosen". Every attach marks it; the agent's remove too."""
    from app.services.chat_attachments import registry

    state = {registry.REGISTRY_KEY: [{"n": 3, "id": "p3"}, {"n": 4, "id": "p4"}]}
    marked = registry.marked_put_on_post(state, ["p3"])
    assert [e.get(registry.PUT_ON_POST) for e in marked] == [True, None]
    assert registry.marked_put_on_post({registry.REGISTRY_KEY: marked}, ["p3"]) is None
