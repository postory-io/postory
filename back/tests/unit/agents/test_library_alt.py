"""(agent-card-actions): a Media-library file onto a board post, and alt
text for a post's images, from an edit turn.

``post_library`` and ``post_alt_text`` run on their own ``SessionLocal``; ``db.expire_all()``
makes this session see it. Storage is the moto R2 fake; no model is called (the vision
reader is replaced where a test needs one).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline import post_alt_text, post_library
from app.agents.graph.pipeline.post_photos import edit_attach_photos
from app.agents.graph.pipeline.schemas import EditPlan
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _assets(db, user, count: int) -> list[MediaAsset]:
    now = datetime.now(timezone.utc)
    rows = []
    for i in range(count):
        rows.append(MediaAsset(
            user_id=user.id, r2_key=f"{user.id}/library/{uuid.uuid4().hex}.jpg",
            public_url=f"http://media/library/{i}.jpg", media_type="image", mime_type="image/jpeg",
            file_size=1000, file_name=f"photo-{i}.jpg", created_at=now - timedelta(minutes=i),
        ))
    db.add_all(rows)
    db.commit()
    return rows


def _media(db, post_id) -> list[PostMedia]:
    db.expire_all()
    return db.query(PostMedia).filter(PostMedia.post_id == uuid.UUID(str(post_id)),
                                      PostMedia.status == "uploaded").order_by(PostMedia.position).all()


def _state(user, posts) -> dict:
    return {"_session_id": "chat-1", "_user_id": str(user.id), "posts": posts}


def test_the_block_lists_the_newest_files_by_number_and_code_takes_only_those(db, user, r2):
    rows = _assets(db, user, 3)
    state = _state(user, [make_session_post(id="a")])
    asyncio.run(post_library.load(state))

    block = post_library.library_block(state)
    assert 'L1: image' in block and '"photo-0.jpg"' in block and "L3:" in block
    chosen, missing = post_library.chosen_items(state, [2, 9, 0])
    assert chosen == [(2, str(rows[1].id))] and missing == [9, 0]


def test_a_library_file_goes_on_the_post_it_names(db, user, r2):
    rows = _assets(db, user, 2)
    state = _state(user, [make_session_post(id="a"), make_session_post(id="b")])
    asyncio.run(post_library.load(state))

    lines = asyncio.run(edit_attach_photos(state, EditPlan(library_add=2, referenced_position=2)))

    assert lines == ['Added "photo-1.jpg" from your media library to post 2.']
    board = {p["id"]: p for p in state["posts"]}
    assert board["b"]["media_rev"] == 1 and board["b"]["db_post_id"] and not board["a"].get("media_rev")
    media = _media(db, board["b"]["db_post_id"])
    assert [m.asset_id for m in media] == [rows[1].id]
    # Asked again: it is already there, nothing is copied twice.
    again = asyncio.run(edit_attach_photos(state, EditPlan(library_add=2, referenced_position=2)))
    assert again == ['"photo-1.jpg" is already on post 2.'] and len(_media(db, board["b"]["db_post_id"])) == 1


def test_a_number_outside_the_block_is_refused_and_nothing_is_attached(db, user, r2):
    _assets(db, user, 1)
    state = _state(user, [make_session_post(id="a")])
    asyncio.run(post_library.load(state))

    lines = asyncio.run(edit_attach_photos(state, EditPlan(library_add=5)))

    assert lines and "isn't among your newest library files" in lines[0]
    assert not state["posts"][0].get("db_post_id") and not state["posts"][0].get("media_rev")


def test_a_full_post_is_refused_from_the_networks_code(db, user, r2):
    rows = _assets(db, user, 5)
    state = _state(user, [make_session_post(id="a", content_platform="bluesky")])
    asyncio.run(post_library.load(state))

    for n in range(1, 5):
        asyncio.run(edit_attach_photos(state, EditPlan(library_add=n)))
    lines = asyncio.run(edit_attach_photos(state, EditPlan(library_add=5)))

    assert lines == ['"photo-4.jpg" wasn\'t added: Bluesky takes 4 per post, and post 1 already has 4.']
    assert len(_media(db, state["posts"][0]["db_post_id"])) == 4 and rows


def test_one_edit_puts_twenty_named_files_on_an_x_post_in_order_however_old(db, user, r2):
    """One action a file stopped a 20-photo X post at 7, and a file past the newest 12 was "not found"."""
    from app.agents.graph.agent_v2.actions import EditAction
    from app.agents.graph.agent_v2.edit_adapters import library_ids, media_fields

    rows = _assets(db, user, 22)
    wanted = [str(r.id) for r in reversed(rows[2:])]  # the oldest first
    action = EditAction(kind="edit", targets=["1"], library_file=wanted[0], library_files=wanted)
    assert library_ids(action) == wanted
    state = _state(user, [make_session_post(id="a", content_platform="x")])
    asyncio.run(post_library.load(state, library_ids(action)))
    state[post_library.LIBRARY_MORE_KEY] = library_ids(action)[1:]
    fields = media_fields(state, action, "a")

    lines = asyncio.run(edit_attach_photos(state, EditPlan(**fields)))

    assert lines == ["Added 20 files from your media library to post 1."]
    assert [str(m.asset_id) for m in _media(db, state["posts"][0]["db_post_id"])] == wanted


def _post_with_images(db, user, count: int) -> tuple[dict, list[PostMedia]]:
    _assets(db, user, count)
    state = _state(user, [make_session_post(id="a")])
    asyncio.run(post_library.load(state))
    for n in range(1, count + 1):
        asyncio.run(edit_attach_photos(state, EditPlan(library_add=n)))
    return state, _media(db, state["posts"][0]["db_post_id"])


def test_alt_text_is_written_for_each_image_by_one_vision_call_when_none_is_known(db, user, r2, monkeypatch):
    state, media = _post_with_images(db, user, 2)
    calls = []

    async def fake_vision(r2_key, mime, language):
        calls.append(r2_key)
        return f"described {len(calls)}"

    monkeypatch.setattr(post_alt_text, "_vision_alt", fake_vision)
    rev = state["posts"][0]["media_rev"]
    lines = asyncio.run(edit_attach_photos(state, EditPlan(alt_text_for=-1)))

    assert lines == ["Wrote alt text for images 1 and 2 on post 1."] and len(calls) == 2
    assert sorted(m.alt_text for m in _media(db, state["posts"][0]["db_post_id"])) == ["described 1", "described 2"]
    assert state["posts"][0]["media_rev"] == rev + 1
    # Asked again with no image named: both have alt, none is rewritten, no call.
    again = asyncio.run(edit_attach_photos(state, EditPlan(alt_text_for=-1)))
    assert again == ["Every image on post 1 already has alt text. Name an image to write it again."]
    assert len(calls) == 2 and media


def test_an_ai_images_prompt_is_its_alt_with_no_vision_call(db, user, r2, monkeypatch):
    from app.models.image_generation import ImageGeneration

    state, media = _post_with_images(db, user, 1)
    db.add(ImageGeneration(user_id=user.id, prompt="A red bicycle by the sea", model="nano_banana",
                           aspect="1:1", price_credits=0, idempotency_key=uuid.uuid4(),
                           media_id=media[0].id, status="succeeded"))
    db.commit()

    async def no_vision(*_a):
        raise AssertionError("no vision call for a described image")

    monkeypatch.setattr(post_alt_text, "_vision_alt", no_vision)
    lines = asyncio.run(edit_attach_photos(state, EditPlan(alt_text_for=-1)))

    assert lines == ["Wrote alt text for image 1 on post 1."]
    assert _media(db, state["posts"][0]["db_post_id"])[0].alt_text == "A red bicycle by the sea"


def test_a_dictated_alt_is_stored_verbatim_only_when_the_user_wrote_it(db, user, r2):
    state, _media_rows = _post_with_images(db, user, 1)
    state["_turn_message"] = "Set the alt of image 1 to: Two cats on a windowsill, at dusk"

    refused = asyncio.run(edit_attach_photos(state, EditPlan(
        alt_text_for=1, alt_text_value="A cat on a window")))
    assert refused == [post_alt_text.UNQUOTED_NOTE]
    assert _media(db, state["posts"][0]["db_post_id"])[0].alt_text is None

    saved = asyncio.run(edit_attach_photos(state, EditPlan(
        alt_text_for=1, alt_text_value="two cats on a windowsill, at dusk")))
    assert saved == ["Saved your alt text on image 1 of post 1."]
    # The user's own span is stored, in their case — never the model's copy.
    assert _media(db, state["posts"][0]["db_post_id"])[0].alt_text == "Two cats on a windowsill, at dusk"


def test_a_post_with_no_images_says_so(db, user, r2):
    state = _state(user, [make_session_post(id="a")])
    lines = asyncio.run(edit_attach_photos(state, EditPlan(alt_text_for=-1)))
    assert lines == ["Post 1 has no images, so there is no alt text to write."]


def test_the_plan_fields_take_numbers_only():
    plan = EditPlan(library_add="3", alt_text_for="-1", alt_text_value="null")
    assert (plan.library_add, plan.alt_text_for, plan.alt_text_value) == (3, -1, "")
    assert EditPlan(library_add="x", alt_text_for=-5).model_dump(include={"library_add", "alt_text_for"}) == {
        "library_add": 0, "alt_text_for": 0}
