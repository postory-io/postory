""""undo" after a chat media change takes that change back, never an archive offer.

A user's chat: "attach photo 3 to post 2", then "undo" — the undo had no record of the attach
and offered post 2 (the change before it) to the archive. Each chat media step now records its posts'
media before and after (``media_undo``); the runner folds it into ``_last_change`` (``post_undo.change_delta``,
its ``media`` half); ``manage_undo`` takes off what it added and puts back what it took off, from the
library copy, and records its own change, so a second undo redoes.
"""

from __future__ import annotations

import asyncio
import uuid
from copy import deepcopy

import pytest

from app.agents.graph.pipeline import media_undo
from app.agents.graph.pipeline.manage_undo import run_undo
from app.agents.graph.pipeline.media_undo import TURN_MEDIA_UNDO_KEY, recorded
from app.agents.tools.post_undo import LAST_CHANGE_KEY, change_delta, undo_targets
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services.media import delete_media
from app.services.media_library_attach import attach_from_library
from tests.factories import make_post
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture)


# -- the record (no DB) ---------------------------------------------------------------------------------------

def _snap(*ids, card="c1", alt=None) -> dict:
    return {"card": card, "media": [{"id": i, "asset_id": f"a-{i}", "alt": alt} for i in ids]}


def test_a_changed_post_is_recorded_once_with_its_earliest_before():
    state = {"posts": [{"id": "p1"}, {"id": "p2"}]}
    media_undo.record(state, {"p1": _snap(), "p2": _snap("m9")}, {"p1": _snap(), "p2": _snap("m9", "m1")})
    media_undo.record(state, {"p2": _snap("m9", "m1")}, {"p2": _snap("m1")})
    [entry] = state[TURN_MEDIA_UNDO_KEY]
    assert entry["post_id"] == "p2" and [m["id"] for m in entry["before"]] == ["m9"]
    assert [m["id"] for m in entry["after"]] == ["m1"]
    # a post new to the board (a draft copy a photo went onto) is its archive offer's, not recorded
    media_undo.record(state, {}, {"p3": _snap("m5")})
    assert [e["post_id"] for e in state[TURN_MEDIA_UNDO_KEY]] == ["p2"]


def test_the_media_half_folds_into_the_last_change_and_a_stale_one_is_dropped():
    posts = [{"id": "p1"}, {"id": "p2"}]
    entry = {"post_id": "p2", "card": "c2", "before": [], "after": [{"id": "m1", "asset_id": "a1", "alt": None}]}
    delta = change_delta({"posts": posts}, posts, [], media=[entry])
    assert delta[LAST_CHANGE_KEY] == {"added": [], "edited": [], "removed": [], "media": [entry]}
    assert change_delta({"posts": posts, TURN_MEDIA_UNDO_KEY: [entry]}, posts, [], media=[entry]) == {}
    state = {"posts": posts, LAST_CHANGE_KEY: delta[LAST_CHANGE_KEY]}
    assert undo_targets(state)["media"] == [entry] and not undo_targets(state)["archive"]
    assert undo_targets(state, "p2")["media"] == [entry]
    assert "media" not in undo_targets(state, "p1")


def test_a_step_with_no_user_records_nothing():
    @recorded
    async def step(state, plan):
        return ["done"]

    state = {"posts": [{"id": "p1"}]}
    assert asyncio.run(step(state, None)) == ["done"] and TURN_MEDIA_UNDO_KEY not in state


# -- the undo on the post's real media ------------------------------------------------------------------------

def _asset(db, user, name: str, alt=None) -> MediaAsset:
    asset_id = uuid.uuid4()
    key = f"{user.id}/library/{asset_id}.jpg"
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="image",
                       mime_type="image/jpeg", file_size=10, file_name=name, status="uploaded", alt_text=alt)
    db.add(asset)
    db.commit()
    return asset


def _on_post(db, draft) -> list[tuple[uuid.UUID, str]]:
    db.expire_all()
    rows = db.query(PostMedia).filter(PostMedia.post_id == draft.id).order_by(PostMedia.position).all()
    return [(r.asset_id, r.alt_text) for r in rows]


def _turn(user, state, change) -> None:
    """One chat turn as the runner ends it: the media step, then its record folded into ``_last_change``."""
    start = deepcopy(state)
    state["_user_id"] = str(user.id)

    @recorded
    async def step(state, plan):
        change()
        return []

    asyncio.run(step(state, None))
    state.update(change_delta(start, state["posts"], [], media=state.pop(TURN_MEDIA_UNDO_KEY, [])))


def _undo(state) -> dict:
    start = deepcopy(state)
    result = asyncio.run(run_undo(state))
    state.update(change_delta(start, state["posts"], [], media=state.pop(TURN_MEDIA_UNDO_KEY, [])))
    return result


@pytest.mark.db
def test_undo_takes_an_attached_photo_off_and_a_second_undo_puts_it_back(db, user, r2):
    draft = make_post(db, user, content="hello")
    first, photo = _asset(db, user, "old.jpg"), _asset(db, user, "photo3.jpg")
    attach_from_library(db, user, draft.id, first.id)
    state = {"posts": [{"id": "p1", "post": "one"}, {"id": "p2", "post": "two", "db_post_id": str(draft.id)}]}

    _turn(user, state, lambda: attach_from_library(db, user, draft.id, photo.id))
    assert [a for a, _ in _on_post(db, draft)] == [first.id, photo.id]

    result = _undo(state)
    assert result["success"] and not result.get("to_archive"), result
    assert result["line"] == "Undone: the media on post 2 is back as before."
    assert [a for a, _ in _on_post(db, draft)] == [first.id]
    assert state["posts"][1]["media_rev"] == 1

    assert _undo(state)["success"]                                   # undo is a change: a second one redoes
    assert [a for a, _ in _on_post(db, draft)] == [first.id, photo.id]


@pytest.mark.db
def test_undo_of_media_taken_off_puts_it_back_in_its_place_with_its_alt(db, user, r2):
    draft = make_post(db, user, content="hello")
    a, b = _asset(db, user, "a.jpg"), _asset(db, user, "b.jpg")
    one = attach_from_library(db, user, draft.id, a.id, alt_text="a red bike")
    attach_from_library(db, user, draft.id, b.id)
    state = {"posts": [{"id": "p1", "post": "one", "db_post_id": str(draft.id)}]}

    _turn(user, state, lambda: delete_media(db, user.id, one.id))
    assert [x for x, _ in _on_post(db, draft)] == [b.id]

    assert _undo(state)["success"]
    assert _on_post(db, draft) == [(a.id, "a red bike"), (b.id, None)]


@pytest.mark.db
def test_undo_of_an_alt_puts_the_old_one_back_and_keeps_a_photo_added_by_hand_since(db, user, r2):
    draft = make_post(db, user, content="hello")
    a, hand = _asset(db, user, "a.jpg"), _asset(db, user, "hand.jpg")
    one = attach_from_library(db, user, draft.id, a.id, alt_text="old words")
    state = {"posts": [{"id": "p1", "post": "one", "db_post_id": str(draft.id)}]}

    def write_alt():
        db.get(PostMedia, one.id).alt_text = "new words"
        db.commit()

    _turn(user, state, write_alt)
    attach_from_library(db, user, draft.id, hand.id)                # the card's own upload, after the turn

    assert _undo(state)["success"]
    assert _on_post(db, draft) == [(a.id, "old words"), (hand.id, None)]


@pytest.mark.db
def test_a_chat_photo_put_back_is_still_that_chat_photo(db, user, r2):
    """qa round 3: the photo came back under the library's name, so "replace with photo 1" then
    added beside it and a second attach copied it twice — the restore keeps the copy's own name."""
    from app.services.chat_attachments.attach import file_photo_key, remove_chat_photos

    draft = make_post(db, user, content="hello")
    photo = _asset(db, user, "Chat photo 2026-11-28.jpg")
    name = "chat-photo-1-0123456789ab.jpg"
    copy = attach_from_library(db, user, draft.id, photo.id, file_name=name)
    state = {"posts": [{"id": "p1", "post": "one", "db_post_id": str(draft.id)}]}

    _turn(user, state, lambda: delete_media(db, user.id, copy.id))
    assert _undo(state)["success"]
    db.expire_all()
    [row] = db.query(PostMedia).filter(PostMedia.post_id == draft.id).all()
    assert row.file_name == name and file_photo_key(row.file_name) == "0123456789ab"
    assert remove_chat_photos(db, user, draft.id, set()) == ["image"]               # a replace sees it again


@pytest.mark.db
def test_a_replace_takes_off_the_posts_image_whatever_its_source(db, user, r2):
    """qa round 3: "replace the photo with photo 1" on a post whose image came from the library added beside it."""
    from app.services.chat_attachments.attach import remove_chat_photos

    draft = make_post(db, user, content="hello")
    library = attach_from_library(db, user, draft.id, _asset(db, user, "beach.jpg").id)
    kept = attach_from_library(db, user, draft.id, _asset(db, user, "c.jpg").id, file_name="chat-photo-1-aaaaaaaaaaaa.jpg")
    assert remove_chat_photos(db, user, draft.id, {"aaaaaaaaaaaa"}) == []             # chat photos alone, as before
    assert remove_chat_photos(db, user, draft.id, {"aaaaaaaaaaaa"}, any_image=True) == ["image"]
    db.expire_all()
    left = [r.id for r in db.query(PostMedia).filter(PostMedia.post_id == draft.id, PostMedia.status == "uploaded")]
    assert left == [kept.id] and library.id not in left


@pytest.mark.db
def test_a_post_that_went_out_keeps_its_media_and_says_so(db, user, r2):
    draft = make_post(db, user, content="hello")
    photo = _asset(db, user, "photo.jpg")
    state = {"posts": [{"id": "p1", "post": "one", "db_post_id": str(draft.id)}]}
    _turn(user, state, lambda: attach_from_library(db, user, draft.id, photo.id))
    draft.status = "published"
    db.commit()

    result = asyncio.run(run_undo(state))
    assert not result["success"] and "Post 1 has gone out" in result["error"], result
    assert [x for x, _ in _on_post(db, draft)] == [photo.id]
