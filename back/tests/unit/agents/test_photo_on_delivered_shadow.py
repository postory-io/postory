"""A card linked only by its shadow (``db_post_id``) that went out takes a photo
on a new draft copying it — never on (or off) the published source.

"Publish it now" in chat sends a shadow; a settlement archives a delivered shadow. So the card's Add
to post, an image turn's placement and the chat's add / replace each read "went out" off the post
itself and make a new draft, never writing to or taking media off the post that went out.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.agents.graph.pipeline.post_photos import edit_attach_photos
from app.models.post import Post
from tests.factories import make_post, make_scheduled_post, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.agents.test_chat_photos_on_posts import SID, _edit_plan, _media, _photos, _registry

pytestmark = pytest.mark.db


def _delivered_shadow(db, user, *, with_photo=None) -> Post:
    """A chat shadow that went out on X and was archived by its settlement."""
    from app.services.chat_attachments.attach import attach_photos

    shadow = make_post(db, user, content="went out", status="session_shadow")
    db.commit()
    if with_photo is not None:
        attach_photos(db, user, {}, make_session_post(db_post_id=str(shadow.id)), [(1, with_photo)], platform="x")
    x = make_x_connection(db, user)
    make_scheduled_post(db, user, shadow, x, status="published")
    shadow.status = "archived"
    db.commit()
    return shadow


def test_add_to_post_on_a_delivered_shadow_goes_on_a_new_draft(db, user, r2):
    from app.services.chat_attachments.post_attach import _attach

    rows = _photos(db, user, 1)
    shadow = _delivered_shadow(db, user)
    card = make_session_post(id="a", db_post_id=str(shadow.id), content_platform="x")
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [card]}

    _card_id, _created, added, made, why = _attach(db, user, state, SID, card, rows[0].id, 1)

    assert made is not None and added and why == "published"
    assert _media(db, shadow.id) == []  # the post that went out is untouched


def test_a_chat_add_and_replace_leave_a_delivered_shadow_whole(db, user, r2):
    rows = _photos(db, user, 2)
    shadow = _delivered_shadow(db, user, with_photo=rows[0])
    held = [m.id for m in _media(db, shadow.id)]
    assert len(held) == 1
    card = make_session_post(id="a", db_post_id=str(shadow.id), content_platform="x")
    state = {**_registry(rows, this_turn=[rows[1]]), "_user_id": str(user.id), "posts": [card]}

    lines = asyncio.run(edit_attach_photos(state, _edit_plan(photos_replace=True)))

    assert [m.id for m in _media(db, shadow.id)] == held  # nothing taken off, nothing added
    assert len(state["posts"]) == 2 and "made post 2" in " ".join(lines)
    copy = state["posts"][1]
    assert copy["id"] != "a" and copy.get("db_post_id") != str(shadow.id)


def test_a_generated_image_for_a_delivered_shadow_is_placed_on_a_copy(db, user, r2):
    from app.services.images.chat_turn import _place

    rows = _photos(db, user, 1)
    shadow = _delivered_shadow(db, user)
    card = make_session_post(id="a", db_post_id=str(shadow.id), content_platform="x")
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [card]}

    [placed], [board], missed = _place(db, user, state, {"target": {"kind": "post", "post_id": "a"}}, rows[0], 1)

    assert missed == [] and board is not None and placed["closed"] == "published"
    assert _media(db, shadow.id) == []
    assert board.get("db_post_id") != str(shadow.id)
    target = board.get("saved_draft_id") or board.get("db_post_id")
    assert len(_media(db, uuid.UUID(str(target)))) == 1


def test_use_this_photo_instead_on_a_delivered_shadow_leaves_only_the_new_photo_on_the_copy(db, user, r2):
    """The copy fallback keeps ``replace`` — the new draft had the old photo and the new."""
    from app.services.chat_attachments.attach import file_photo_key, photo_key

    rows = _photos(db, user, 2)
    shadow = _delivered_shadow(db, user, with_photo=rows[0])
    card = make_session_post(id="a", db_post_id=str(shadow.id), content_platform="x")
    state = {**_registry(rows, this_turn=[rows[1]]), "_user_id": str(user.id), "posts": [card]}

    asyncio.run(edit_attach_photos(state, _edit_plan(photos_replace=True)))

    copy = state["posts"][1]
    target = copy.get("saved_draft_id") or copy.get("db_post_id")
    assert [file_photo_key(m.file_name) for m in _media(db, uuid.UUID(str(target)))] == [photo_key(rows[1].id)]
    assert len(_media(db, shadow.id)) == 1  # the post that went out keeps its photo
