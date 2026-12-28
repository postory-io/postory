"""The chat's ``backdrop`` action through the database and the moto fake of R2: a photo on a background
is the next Photo N and a Media file; on a post it takes the picture's own place, and "undo" gives the old one back."""

from __future__ import annotations

import io
import uuid
from types import SimpleNamespace

import pytest
from PIL import Image

from app.agents.graph.agent_v2 import backdrop_adapters as backdrop
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.adapters import batch_inputs
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.agent_v2.elements_index import ELEMENTS_KEY
from app.agents.graph.agent_v2.executor import answered_by_code, depends_on
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.pipeline import media_undo
from app.agents.graph.schedule_cards import ACTION_CARDS_LOG_KEY
from app.agents.shared.constants import TURN_RECORD_KEY
from app.models.element import Element
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services.backdrops import service
from app.services.chat_attachments import registry
from app.services.chat_attachments.binding import bind, turn_photos_delta
from app.services.chat_attachments.library import from_library
from app.services.media_library_uploads import save_file
from tests.factories import make_post
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration
CHAT = "chat-1"


def _png(color, size=(640, 400)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def _file(db, user, color, name="shot.png") -> MediaAsset:
    db.commit()
    asset, _ = save_file(db, user, _png(color), file_name=name, mime_type="image/png", source="upload")
    return asset


def _state(db, user, *assets, posts=()) -> dict:
    """A chat whose Photos 1..n are ``assets``."""
    state = {"_user_id": str(user.id), "_session_id": CHAT, TURN_RECORD_KEY: {"task_id": "t1"}, "posts": list(posts)}
    rows = [bind(db, user.id, CHAT, [from_library(db, user, a.id).id])[0] for a in assets]
    state.update(turn_photos_delta(state, rows, None))
    return state


def _on_board(db, user, asset=None) -> tuple[dict, PostMedia | None]:
    from app.services.media_library_attach import attach_from_library

    draft = make_post(db, user, content="Look", status="draft")
    db.commit()
    media = attach_from_library(db, user, draft.id, asset.id, alt_text="A chart") if asset else None
    return {"id": "p1", "post": "Look", "saved_draft_id": str(draft.id)}, media


def _one(**fields):
    return Batch.model_validate({"actions": [{"kind": "backdrop", **fields}]}).actions[0]


async def _run(state, **fields):
    ctx = SimpleNamespace(state=state, invocation_id="i1")
    return [r async for r in backdrop.run_backdrop(ctx, _one(**fields), {})][-1]


def _asset_of(db, state, n) -> MediaAsset:
    entry = next(e for e in registry.registry(state) if e["n"] == n)
    db.expire_all()
    return db.get(MediaAsset, uuid.UUID(entry["source_asset_id"]))


async def test_a_photo_on_a_background_is_the_next_photo_and_is_changed_and_taken_off(db, user, r2):  # noqa: F811
    state = _state(db, user, _file(db, user, "white"))
    done = await _run(state, photos=[1], background="preset:dusk")
    assert (done.ok, done.noop, done.photos) == (True, True, [2])
    assert done.text == "Added a background behind Photo 1: it is Photo 2 now, in Media too."
    card = state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]
    assert card["kind"] == "media_saved" and card["saved_files"][0]["photo_n"] == 2
    assert service.recipe_of(_asset_of(db, state, 2))["padding"] == 8

    done = await _run(state, photos=[2], padding=3)
    recipe = service.recipe_of(_asset_of(db, state, 3))
    assert done.photos == [3] and (recipe["padding"], recipe["background"]) == (3, {"preset": "dusk"})
    assert "Changed the background of Photo 2" in done.text

    done = await _run(state, photos=[3], background="none")
    assert done.ok and done.photos == [1] and done.text == "Took the background off Photo 3: the original is Photo 1."
    # Asked again: the same file, the same number.
    assert (await _run(state, photos=[1], background="preset:dusk")).photos == [2]


async def test_the_posts_picture_changes_in_its_place_and_undo_gives_it_back(db, user, r2):  # noqa: F811
    shot = _file(db, user, "white")
    post, media = _on_board(db, user, shot)
    state, media_id = _state(db, user, posts=[post]), media.id
    done = await _run(state, target="1", background="preset:mint")
    assert done.ok and "Post 1 shows it now." in done.text and state["posts"][0]["media_rev"] == 1
    db.expire_all()
    row = db.query(PostMedia).filter(PostMedia.post_id == uuid.UUID(post["saved_draft_id"])).one()
    assert (row.id, row.alt_text) == (media_id, "A chart") and row.asset_id == _asset_of(db, state, 1).id != shot.id

    notes = await media_undo.restore_media(state, state[media_undo.TURN_MEDIA_UNDO_KEY])
    db.expire_all()
    assert notes == (["p1"], []) and db.get(PostMedia, media_id).asset_id == shot.id


async def test_a_chat_photo_joins_the_post_or_takes_the_place_it_has_there(db, user, r2):  # noqa: F811
    shot = _file(db, user, "white")
    post, _ = _on_board(db, user)
    state = _state(db, user, shot, posts=[post])
    assert (await _run(state, photos=[1], target="1", background="preset:paper")).ok
    done = await _run(state, photos=[2], target="1", corners=20)
    db.expire_all()
    rows = db.query(PostMedia).filter(PostMedia.post_id == uuid.UUID(post["saved_draft_id"])).all()
    assert done.photos == [3] and [r.asset_id for r in rows] == [_asset_of(db, state, 3).id]


async def test_a_post_that_went_out_keeps_its_picture(db, user, r2):  # noqa: F811
    shot = _file(db, user, "white")
    post, media = _on_board(db, user, shot)
    from app.models.post import Post

    db.query(Post).filter(Post.id == uuid.UUID(post["saved_draft_id"])).update({"status": "published"})
    db.commit()
    state, media_id = _state(db, user, posts=[post]), media.id
    done = await _run(state, target="1", background="preset:mint")
    db.expire_all()
    assert not done.ok and db.get(PostMedia, media_id).asset_id == shot.id


async def test_their_brand_background_a_chat_photo_and_what_is_refused(db, user, second_user, r2):  # noqa: F811
    shot, brand, logo = (_file(db, user, c, f"{c}.png") for c in ("white", "navy", "red"))
    one = Element(user_id=user.id, name="Acme", slug="acme", category="brand", text="", asset_ids=[str(brand.id)])
    two = Element(user_id=user.id, name="Both", slug="both", category="brand", text="", asset_ids=[str(logo.id), str(brand.id)])
    db.add_all([one, two])
    db.commit()
    state = _state(db, user, shot, brand)
    done = await _run(state, photos=[1], background="@acme")
    assert service.recipe_of(_asset_of(db, state, done.photos[0]))["background"] == {"asset": str(brand.id)}
    assert (await _run(state, photos=[1], background_photo=2)).photos == done.photos  # the same background file
    assert (await _run(state, photos=[1], background="both")).code == "background_which"
    assert (await _run(state, photos=[1])).code == "background_required"
    theirs = _file(db, second_user, "green")
    assert (await _run(state, photos=[1], background=str(theirs.id))).code == "background_not_found"

    state[ELEMENTS_KEY] = [{"slug": "acme", "images": 1}, {"slug": "both", "images": 2}]
    codes = lambda **f: [e["code"] for e in check_batch(state, [_one(**f)], [])]  # noqa: E731
    assert codes(photos=[1], background="@acme") == [] == codes(photos=[1], padding=3)
    assert codes(photos=[1], background="both") == ["backdrop_which_image"]
    assert codes(photos=[1], background="navy") == codes(photos=[1], background="preset:navy") == ["no_such_background"]
    assert codes(background="@acme") == ["backdrop_nothing"] and codes(photos=[9]) == ["no_such_photo"]
    assert codes(photos=[1], background="@acme", background_photo=2) == ["backdrop_one_background"]
    assert codes(photos=[1], background_image=1) == ["no_such_image"]


def test_the_batch_waits_for_what_it_is_made_from_and_a_save_waits_for_it():
    image = {"kind": "image", "prompt": "an empty dark blue scene", "chat_only": True}
    frame = {"kind": "backdrop", "photos": [1], "target": "1", "background_image": 1}
    assert depends_on(frame, [image]) == [1]
    assert depends_on({"kind": "manage", "op": "save_draft", "targets": ["1"]}, [image, frame]) == [2]
    assert answered_by_code(_one(photos=[1]))
    # A new post beside it does not also take the bare photo.
    assert batch_inputs({BATCH_KEY: {"actions": [frame]}}, [1]) == {1}
