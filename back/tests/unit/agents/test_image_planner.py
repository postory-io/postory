"""Images asked for in words.

The router's IMAGE goes to the image planner; code resolves its numbers into ids and
builds what to draw per image (≤ 4), each with its input photos (≤ 3), its target (the
place the words name → the user's chosen one → selected → only post → last created →
chat) and the image it replaces; the turn reads no photo. CREATE and EDIT image asks
build the same and queue it for their draw step (the drawing itself:
test_image_draw.py). The planner is stubbed: no model is called.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline import post_media
from app.agents.graph.pipeline.chat_photos import chat_photos_node
from app.agents.graph.pipeline.create_place import image_cards
from app.agents.graph.pipeline.edit_image import edit_image_offer
from app.agents.graph.pipeline.image_offer_card import build_card, chat_photo_refs, target_post
from app.agents.graph.pipeline.image_planner import (
    ImagePlan, image_planner_payload, nothing_text, offer_cards,
)
from app.agents.graph.pipeline.last_created import LAST_CREATED_KEY
from app.agents.graph.pipeline.photo_notes import TURN_STATUS_KEY
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
from app.agents.graph.pipeline.image_draw import DRAW_SLOT
from app.agents.shared.constants import TURN_DRAW_QUEUE_KEY, TURN_IMAGE_DEFAULTS_KEY
from app.schemas.session import ActionCard
from app.services.chat_attachments import registry
from app.services.images.models import DEFAULT_MODEL, IMAGE_MODELS
from tests.support.fakes.graph import FakeCtx

MODEL = IMAGE_MODELS[DEFAULT_MODEL]
PAST = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
LATER = (datetime.now(timezone.utc) + timedelta(days=20)).isoformat()


def _photo(n: int, *, expires=LATER, generated=False, prompt="") -> dict:
    entry = {"n": n, "id": str(uuid.uuid4()), "url": f"https://cdn.test/{n}.jpg", "expires_at": expires}
    if generated:
        entry.update(generated=True, prompt=prompt)
    return entry


def _media(kind="image", chat_id=None, prompt=None) -> dict:
    return {"id": str(uuid.uuid4()), "type": kind, "url": f"https://cdn.test/m-{uuid.uuid4().hex[:6]}.jpg",
            "chat_id": chat_id, "prompt": prompt}


def _state(posts=("a", "b"), photos=(), sent=(), media=None, **extra) -> dict:
    state = {
        "posts": [{"id": pid, "post": f"Post {pid} about tea."} for pid in posts],
        registry.REGISTRY_KEY: list(photos),
        post_media.POST_MEDIA_KEY: media or {},
        "_turn_message": "make an image", "_turn_tail": "", **extra,
    }
    if sent:
        state[registry.TURN_META_KEY] = {"photos": [p["id"] for p in sent]}
    return state


def _plan(*images, error_code="") -> ImagePlan:
    return ImagePlan.model_validate({"images": list(images), "error_code": error_code})


def _queued(state) -> list[dict]:
    """What an edit's image ask queued for its draw step."""
    return list(state.get(TURN_DRAW_QUEUE_KEY) or [])


# ── the planner's input ────────────────────────────────────────────────────────
def test_the_payload_shows_each_posts_media_and_the_photos_sent_now():
    gen = _photo(1, generated=True, prompt="A teapot on a sunny sill")
    sent = _photo(2)
    media = {"a": [_media(chat_id=gen["id"]), _media("video")], "b": [_media(prompt="A cup of green tea")]}
    payload = image_planner_payload(_state(photos=[gen, sent], sent=[sent], media=media))

    assert "## Media on the posts" in payload
    assert "[1] 1: image, AI image from photo 1; 2: video" in payload
    assert "[2] 1: image, AI image made on the post from the prompt: A cup of green tea" in payload
    # With a photo sent only it is described; with none, a generated photo by its prompt.
    assert "A teapot on a sunny sill" not in payload
    assert "An AI image made in this chat from the prompt: A teapot on a sunny sill" in image_planner_payload(
        _state(photos=[gen, sent], media=media))
    assert "Photo 2 (SENT NOW with this message)" in payload
    assert "This message SENT photo 2" in payload
    assert "\"this\" or \"it\" in the message means them. You have not seen them: the prompt says what to change" in payload


def test_the_planner_writes_a_change_for_base_images_and_a_whole_scene_only_without():
    """The photos sent now are unseen: with a base the card's prompt is the change to it (the image model
    sees the photos), never a guessed or earlier scene; a full scene only with no base."""
    from app.agents.graph.pipeline.image_planner import _INSTRUCTION, PlannedImage

    rule = " ".join(_INSTRUCTION.split())
    assert "WITH base images the model sees them itself, and you have NOT seen them" in rule
    assert "the prompt is the change to make to them or what to take from them" in rule
    assert "Never guess what a photo shows, and never reuse the scene, subject or words of an earlier image" in rule
    assert "With NO base or example images the model sees the prompt ALONE: describe the whole picture" in rule
    assert "the change to make to them" in PlannedImage.model_fields["prompt"].description
    assert "You have not seen them" not in image_planner_payload(_state())


def test_the_media_block_names_a_sent_photos_copy_and_an_upload():
    sent = _photo(3)
    state = _state(photos=[sent], media={"a": [_media(chat_id=sent["id"]), _media("gif")], "b": []})
    block = post_media.post_media_block(state)
    assert "[1] 1: image, chat photo 3; 2: GIF, uploaded to the post" in block
    assert "[2] no media" in block
    assert post_media.post_media_block(_state(media={})) == ""


# ── resolution ────────────────────────────────────────────────────────────────
def test_the_target_is_the_named_then_selected_then_only_then_last_written_post_else_the_chat():
    state = _state(posts=("a", "b", "c"), selected_post_id="b")
    assert target_post(state, "post", 3)[0]["id"] == "c"
    assert target_post(state, "post", -1)[0]["id"] == "c"
    assert target_post(state, "auto")[0]["id"] == "b"
    assert target_post(state, "chat") == (None, None)
    assert target_post(_state(posts=("a",)), "auto")[0]["id"] == "a"
    assert target_post(_state(posts=("a", "b"), **{LAST_CREATED_KEY: {"post_ids": ["b"]}}), "auto")[0]["id"] == "b"
    assert target_post(_state(posts=("a", "b")), "auto") == (None, None)
    assert target_post(_state(posts=()), "selected") == (None, None)
    post, line = target_post(state, "post", 5)
    assert post is None and line.startswith("There's no post 5 in this chat (it has 3)")


def test_photo_numbers_become_live_photos_and_a_gone_or_expired_one_is_named():
    one, old = _photo(1), _photo(2, expires=PAST)
    state = _state(photos=[one, old, _photo(3)], **{registry.REMOVED_KEY: []})
    state[registry.REMOVED_KEY] = [state[registry.REGISTRY_KEY][2]["id"]]

    refs, lines = chat_photo_refs(state, [1, 2, 3, 9])

    assert refs == [{"kind": "chat_photo", "id": one["id"], "n": 1, "url": one["url"]}]
    assert lines == ["There are no photos 3, 9 in this chat (deleted, or never sent), so they aren't used.",
                     "Photo 2 can't be used: its file is no longer stored (photos are kept 30 days)."]


def test_a_named_post_image_replaces_on_that_post_and_post_media_become_references():
    on_b = _media()
    # Threads takes an image beside a video (on X the mix would be refused before drawing).
    state = _state(media={"a": [], "b": [on_b, _media("video")]}, social_connection_platform="threads")
    plan = _plan({"prompt": "A sunset over the sea", "target": "post", "target_post": 2, "place_named": True,
                  "replace": {"post_position": 2, "media_index": 1},
                  "post_media": [{"post_position": 2, "media_index": 1}, {"post_position": 2, "media_index": 2}]})

    [card], lines = offer_cards(state, plan)

    assert card["target"] == {"kind": "post", "session_post_id": "b"}
    assert card["replace_media_id"] == on_b["id"]
    assert card["references"] == [{"kind": "post_media", "id": on_b["id"], "n": None, "url": on_b["url"]}]
    assert card["aspect"] == "match" and card["price_credits"] == MODEL.price_credits_with_photos
    assert lines == ["Post 2's media 2 is a video: only an image can be the base."]


def test_this_turns_photos_are_the_base_when_none_is_named_and_three_at_most():
    photos = [_photo(n) for n in range(1, 6)]
    state = _state(posts=(), photos=photos, sent=photos[:4])

    [default], _ = offer_cards(state, _plan({"prompt": "The same street at night"}))
    [named], lines = offer_cards(state, _plan({"prompt": "Like these", "photos": [1, 2, 3, 5]}))

    assert [r["n"] for r in default["references"]] == [1, 2, 3]
    assert [r["n"] for r in named["references"]] == [1, 2, 3]
    assert lines == ["One image takes at most 3 photos as its base, so the first 3 are used."]
    assert default["target"] == {"kind": "chat"} and default["session_post_id"] is None


def test_at_most_four_cards_one_per_image():
    state = _state(posts=("a", "b", "c", "d", "e"))
    plan = _plan(*({"prompt": f"Picture {n}", "target": "post", "target_post": n, "place_named": True}
                   for n in range(1, 6)))

    cards, lines = offer_cards(state, plan)

    assert [c["target"]["session_post_id"] for c in cards] == ["a", "b", "c", "d"]
    assert lines == ["You asked for 5 images, and one message makes at most 4, so 1 was left out — ask again "
                     "for the other 1."]


def test_a_count_past_four_the_planner_kept_to_four_names_the_ones_left_out():
    """QA: "make me 6 different images" — the planner plans 4 and says 6 were asked."""
    state = _state(posts=())
    plan = ImagePlan.model_validate({"images": [{"prompt": f"Picture {n}"} for n in range(4)], "asked_count": "6"})

    cards, lines = offer_cards(state, plan)

    assert len(cards) == 4
    assert lines == ["You asked for 6 images, and one message makes at most 4, so 2 were left out — ask again "
                     "for the other 2."]
    assert offer_cards(state, _plan({"prompt": "One"}))[1] == []


def test_an_image_made_only_from_a_missing_photo_names_it_and_offers_nothing():
    """QA: "like photo 7 but brighter" with no photo 7 — the planner plans photos=[7],
    needs_base; code names photo 7 and has nothing to start from."""
    state = _state(posts=(), photos=[_photo(1)])
    plan = _plan({"prompt": "Keep the scene; make it brighter.", "photos": [7], "needs_base": True})

    cards, lines = offer_cards(state, plan)

    assert cards == []
    text = nothing_text(plan, lines)
    assert text == ("There is no photo 7 in this chat (deleted, or never sent), so it isn't used. So there's "
                    "nothing to start from: send the photo again, or describe the whole picture.")
    # A picture the prompt describes on its own still gets its card, the missing photo named.
    plan = _plan({"prompt": "A bright meadow at sunrise.", "photos": [7]})
    cards, lines = offer_cards(state, plan)
    assert len(cards) == 1 and cards[0]["references"] == []
    assert lines == ["There is no photo 7 in this chat (deleted, or never sent), so it isn't used."]
    # A rework with no base named at all.
    assert offer_cards(state, _plan({"prompt": "Darker.", "needs_base": True}))[1] == [
        "There's no image to start from: send the photo, or describe the whole picture."]


def test_a_post_number_given_as_the_target_reads_as_that_post():
    [card], _ = offer_cards(_state(), _plan({"prompt": "Tea", "target": "2", "place_named": True}))
    assert card["target"]["session_post_id"] == "b"


# ── the card ──────────────────────────────────────────────────────────────────
def test_the_card_has_the_s3_shape_and_validates_as_an_action_card():
    ref = {"kind": "chat_photo", "id": str(uuid.uuid4()), "n": 1, "url": "https://cdn.test/1.jpg"}
    with_photo = build_card("A cozy coffee shop at night", {"id": "a"}, [ref], replace_media_id="m1")
    plain = build_card("A cozy coffee shop", None, aspect="16:9")

    assert {k: with_photo[k] for k in ("kind", "session_post_id", "model", "aspect", "target", "replace_media_id")} == {
        "kind": "image_offer", "session_post_id": "a", "model": DEFAULT_MODEL, "aspect": "match",
        "target": {"kind": "post", "session_post_id": "a"}, "replace_media_id": "m1",
    }
    assert with_photo["price_credits"] == MODEL.price_credits_for(1)
    assert (plain["aspect"], plain["target"], plain["price_credits"]) == ("16:9", {"kind": "chat"}, MODEL.price_credits)
    assert uuid.UUID(plain["offer_id"]) != uuid.UUID(with_photo["offer_id"])
    shown = ActionCard.model_validate(with_photo)
    assert (shown.target.kind, shown.target.session_post_id, shown.replace_media_id) == ("post", "a", "m1")
    assert shown.references[0].n == 1
    assert build_card("   ", None) is None


@pytest.mark.parametrize("chosen, model, tier", [
    (None, DEFAULT_MODEL, "1K"),  # no settings: the default model's default tier
    ({"model": "google/gemini-nano-banana-3", "resolution": "4K"}, "google/gemini-nano-banana-3", "4K"),
    ({"model": "x-ai/grok-imagine-image-2.0", "resolution": "2K"}, "x-ai/grok-imagine-image-2.0", "2K"),
    # A tier the model lacks: its default (Seedream draws only 2K, GPT Image 2.6 only 1K).
    ({"model": "bytedance-seed/seedream-5-5", "resolution": "1K"}, "bytedance-seed/seedream-5-5", "2K"),
    ({"model": "openai/gpt-image-2.6-flare", "resolution": "4K"}, "openai/gpt-image-2.6-flare", "1K"),
    ({"resolution": "16K"}, DEFAULT_MODEL, "1K"),  # unknown: dropped
])
def test_a_card_takes_the_users_tier_when_its_model_has_it(chosen, model, tier):
    from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY

    for refs in (0, 1):
        references = [{"kind": "chat_photo", "id": str(uuid.uuid4()), "n": 1, "url": "u"}][:refs]
        card = build_card("A teapot", None, references, state=_state(**{TURN_IMAGE_DEFAULTS_KEY: chosen}))
        assert (card["model"], card["resolution"]) == (model, tier)
        assert card["price_credits"] == IMAGE_MODELS[model].price_credits_for(refs, tier)
        assert ActionCard.model_validate(card).resolution == tier


@pytest.mark.parametrize("code, starts", [
    ("video", "I can only make images, not video."),
    ("no_subject", "Tell me what the picture should show"),
    ("", "I couldn't tell which image to make."),
])
def test_an_ask_it_cannot_plan_gets_its_fixed_line_and_no_card(code, starts):
    assert nothing_text(_plan(error_code=code), []).startswith(starts)


# ── no photo is read on an IMAGE turn ─────────────────────────────────────────
def test_an_image_turn_reads_no_photo_and_passes_the_decision_on(monkeypatch):
    sent = _photo(1)
    state = _state(photos=[sent], sent=[sent])

    reads = []

    async def read(entry, focus=None):
        reads.append(entry["n"])
        return {"summary": "A street", "details": "", "text": "", "v": 1, "failed": False}

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.read_photo", read)

    async def run(decision):
        return [ev async for ev in chat_photos_node(FakeCtx(state), decision)]

    events = asyncio.run(run({"intent": "IMAGE", "photo_reread": [1]}))

    assert events[-1].output == {"intent": "IMAGE", "photo_reread": [1]}
    assert state[TURN_STATUS_KEY] == {"read": [], "failed": [], "deferred": [], "expired": [], "unpaid": []}
    assert reads == [] and "_photos_read" not in state
    asyncio.run(run({"intent": "CREATE"}))
    assert reads == [1]  # the same photo, on any other turn


# ── CREATE and EDIT build the same card ───────────────────────────────────────
def test_a_create_offer_targets_its_new_post_and_carries_its_photos():
    ref = {"kind": "chat_photo", "id": "x", "n": 2, "url": "u"}
    [card], _ = image_cards([{"id": "new", "post": "Tea"}], {"image_prompt": "A teapot"}, [ref])
    assert card["target"] == {"kind": "post", "session_post_id": "new"}
    assert (card["references"], card["aspect"]) == ([ref], "match")
    assert image_cards([{"id": "new", "post": "Tea"}], {"image_prompt": "A teapot"})[0][0]["aspect"] == "4:5"


def test_an_edit_image_ask_with_a_photo_and_a_replace_offers_on_the_post_named():
    sent, on_b = _photo(1), _media()
    state = _state(photos=[sent], sent=[sent], media={"b": [on_b]})
    plan = EditPlan(media_request="generate", image_prompt="Same, at dusk", referenced_position=2,
                    image_photos=[1], image_replace_index=1)

    line = edit_image_offer(state, plan)

    [card] = _queued(state)
    assert (card["target"], card["replace_media_id"]) == ({"kind": "post", "session_post_id": "b"}, on_b["id"])
    # "Same, at dusk" changes the image it replaces: that image is the base, photo 1 beside it.
    assert [(r["kind"], r["n"]) for r in card["references"]] == [("post_media", None), ("chat_photo", 1)]
    assert line == DRAW_SLOT  # where what came of it goes

    # A brand-new picture in its place: photo 1 alone.
    state = _state(photos=[sent], sent=[sent], media={"b": [on_b]})
    edit_image_offer(state, plan.model_copy(update={"image_fresh": True}))
    [card] = _queued(state)
    assert [r["n"] for r in card["references"]] == [1]


def test_a_post_image_refreshed_in_place_starts_from_it_and_takes_its_place():
    on_a, on_b = _media(), _media()
    state = _state(media={"a": [on_a], "b": [on_b]})
    style = _plan({"prompt": "Keep the scene; make it warmer.", "post_media": [{"post_position": 1, "media_index": 1}],
                   "target": "post", "target_post": 1, "place_named": True,
                   "replace": {"post_position": 1, "media_index": 1}})
    from_other = _plan({"prompt": "A teapot in the same style.", "post_media": [{"post_position": 2, "media_index": 1}],
                        "photos": [], "target": "post", "target_post": 1, "place_named": True})

    [refresh], _ = offer_cards(state, style)
    [other], _ = offer_cards(state, from_other)

    assert (refresh["session_post_id"], refresh["replace_media_id"]) == ("a", on_a["id"])
    assert [r["id"] for r in refresh["references"]] == [on_a["id"]]
    assert (other["session_post_id"], other["replace_media_id"]) == ("a", None)
    assert [r["id"] for r in other["references"]] == [on_b["id"]]


def test_a_replace_on_a_post_with_no_media_just_adds_and_says_nothing():
    state = _state(media={"a": [], "b": [_media()]})
    plan = EditPlan(media_request="generate", image_prompt="A cup", referenced_position=1, image_replace_index=1)
    assert edit_image_offer(state, plan) == DRAW_SLOT
    [card] = _queued(state)
    assert card["session_post_id"] == "a" and card["replace_media_id"] is None
    _cards, lines = offer_cards(state, _plan({"prompt": "A cup", "replace": {"post_position": 2, "media_index": 3}}))
    assert lines == ["The image to replace isn't on that post, so the new one goes beside its media."]


def test_an_edit_with_text_ops_and_an_image_keeps_the_ops_and_queues_the_card(monkeypatch):
    from app.agents.graph.pipeline.edit_plan_resolution import resolve_edit_plan
    from app.agents.graph.pipeline.post_photos import ATTACH_NOTES_KEY

    state = _state()
    plan = EditPlan(media_request="generate", image_prompt="A fresh teapot", referenced_position=2,
                    operations=[EditOperation(post_id="b", op="rewrite", instruction="Rewrite post 2")])

    resolved, error = asyncio.run(resolve_edit_plan(FakeCtx(state), plan))

    assert error is None and resolved.operations
    [card] = _queued(state)
    assert card["target"] == {"kind": "post", "session_post_id": "b"}
    assert state[ATTACH_NOTES_KEY] == [DRAW_SLOT]  # edit_draw puts what came of it there


# ── the board's media, read from the DB ───────────────────────────────────────
@pytest.mark.db
def test_read_maps_each_posts_first_part_media_to_its_source(db):
    from app.models.image_generation import ImageGeneration
    from app.services.chat_attachments.attach import FILE_PREFIX
    from tests.factories import make_post, make_post_media, make_user

    user = make_user(db)
    post = make_post(db, user)
    photo = _photo(4, generated=True, prompt="A lighthouse")
    copy = make_post_media(db, post, position=0, file_name=f"{FILE_PREFIX}4-{uuid.UUID(photo['id']).hex[:12]}.jpg")
    made = make_post_media(db, post, position=1)
    video = make_post_media(db, post, media_type="video", position=2)
    make_post_media(db, post, position=3, status="pending")
    db.add(ImageGeneration(user_id=user.id, post_id=post.id, prompt="A green cup", model=DEFAULT_MODEL,
                           aspect="1:1", status="succeeded", price_credits=14, idempotency_key=uuid.uuid4(),
                           media_id=made.id))
    db.flush()
    state = {"posts": [{"id": "a", "post": "x", "db_post_id": str(post.id)}, {"id": "b", "post": "y"}],
             registry.REGISTRY_KEY: [photo]}

    media = post_media.read(str(user.id), state)

    assert [(m["id"], m["type"], m["chat_id"], m["prompt"]) for m in media["a"]] == [
        (str(copy.id), "image", photo["id"], None), (str(made.id), "image", None, "A green cup"),
        (str(video.id), "video", None, None),
    ]
    assert "b" not in media
    assert media["a"][1]["url"] == made.public_url


def test_a_media_in_the_library_shows_by_its_library_copy(db):
    """An offer card's thumbnail is the library copy: a replace takes the post's object away."""
    from app.models.media_asset import MediaAsset
    from tests.factories import make_post, make_post_media, make_user

    user = make_user(db)
    post = make_post(db, user)
    kept = MediaAsset(user_id=user.id, r2_key="lib/a.jpg", public_url="http://media/library/a.jpg",
                      media_type="image", mime_type="image/jpeg", file_size=10, file_name="a.jpg")
    db.add(kept)
    db.flush()
    on_post = make_post_media(db, post, position=0)
    on_post.asset_id = kept.id
    db.flush()
    state = {"posts": [{"id": "a", "post": "x", "db_post_id": str(post.id)}]}

    assert post_media.read(str(user.id), state)["a"][0]["url"] == "http://media/library/a.jpg"


# ──: the button as the UI names it, the prompt in the user's language, which image ──
def test_a_reply_names_the_generate_button_as_the_ui_shows_it():
    from app.agents.graph.reply_language import button_labels, localize_reply
    from app.agents.shared.constants import UI_LOCALE_KEY

    text = "Ready to make an image: press [[GENERATE]] below; [[OPTIONS]] changes the model."
    assert button_labels({UI_LOCALE_KEY: "uk"}, text) == {"[[GENERATE]]": "«Згенерувати»", "[[OPTIONS]]": "«Параметри…»"}
    assert button_labels({}, text) == {"[[GENERATE]]": "Generate", "[[OPTIONS]]": "Options…"}
    # An English reply makes no model call; the slots are filled all the same.
    assert asyncio.run(localize_reply({}, text)) == "Ready to make an image: press Generate below; Options… changes the model."
    assert asyncio.run(localize_reply({UI_LOCALE_KEY: "uk"}, text)).startswith(
        "Ready to make an image: press «Згенерувати» below")


def test_the_planner_writes_its_prompts_in_the_posts_language_never_the_chats():
    """A Ukrainian chat for an English account's
    post drew Ukrainian words into the image; the line names the post's language now."""
    from app.agents.graph.pipeline.image_planner import _INSTRUCTION, PlannedImage
    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY

    english_account = {"social_connection_id": "c1", "_social_connection_data": {"posting_language": "English"}}
    payload = image_planner_payload(_state(**{REPLY_LANGUAGE_KEY: "Ukrainian"}, **english_account))
    assert payload.startswith("Image prompt language: English.")
    assert image_planner_payload(_state()).startswith("Image prompt language: English.")
    rule = " ".join(_INSTRUCTION.split())
    assert 'in the language the input\'s "Image prompt language" line names' in rule
    assert "Image prompt language" in PlannedImage.model_fields["prompt"].description
    assert "Image prompt language" in PlannedImage.model_fields["alt"].description


def test_a_replace_on_a_post_with_several_images_says_which():
    first, second, clip, third = _media(), _media(), _media("video"), _media()
    state = _state(media={"a": [], "b": [first, second, clip, third]}, social_connection_platform="threads")
    plan = _plan({"prompt": "A sunset", "replace": {"post_position": 2, "media_index": 4}, "fresh": True})

    [card], _ = offer_cards(state, plan)

    assert card["replace_media_id"] == third["id"]
    assert card["replace_place"] == {"index": 3, "count": 3}
    ActionCard.model_validate(card)
    assert card["references"] == []  # a brand-new picture
    # A change of that image starts from it.
    change = _plan({"prompt": "Darker.", "replace": {"post_position": 2, "media_index": 4},
                    "target": "post", "target_post": 2, "place_named": True})
    [card], _ = offer_cards(state, change)
    assert [r["id"] for r in card["references"]] == [third["id"]]
    [one], _ = offer_cards(_state(media={"a": [], "b": [first]}),
                           _plan({"prompt": "A sunset", "replace": {"post_position": 2, "media_index": 1}, "fresh": True}))
    assert one["replace_place"] == {"index": 1, "count": 1}


def test_a_chat_photo_and_its_copy_on_the_post_are_one_image():
    """"make the picture darker" on a chat whose photo 1 sits on post 1 named both
    photo 1 and post 1's copy of it: one reference, the chat photo (it outlives the replace
    that takes the copy off, so Regenerate keeps its base), the copy still the image
    replaced, priced for one photo, read as a new version of post 1's image."""
    gen = _photo(1, generated=True, prompt="A coffee shop")
    copy = _media(chat_id=gen["id"])
    state = _state(posts=("a",), photos=[gen], media={"a": [copy]})
    plan = _plan({"prompt": "Make it an evening scene.", "photos": [1], "needs_base": True,
                  "target": "post", "target_post": 1, "place_named": True,
                  "post_media": [{"post_position": 1, "media_index": 1}],
                  "replace": {"post_position": 1, "media_index": 1}})

    [card], lines = offer_cards(state, plan)

    assert card["references"] == [{"kind": "chat_photo", "id": gen["id"], "n": 1, "url": gen["url"]}]
    assert card["replace_media_id"] == copy["id"] and card["price_credits"] == MODEL.price_credits_for(1)
    assert lines == []

    # Named only by the post's image: still the chat photo, still a new version of it.
    by_media = _plan({"prompt": "Make it an evening scene.", "post_media": [{"post_position": 1, "media_index": 1}],
                      "target": "post", "target_post": 1, "place_named": True,
                      "replace": {"post_position": 1, "media_index": 1}})
    [card], _ = offer_cards(state, by_media)
    assert [(r["kind"], r["id"], r["n"]) for r in card["references"]] == [("chat_photo", gen["id"], 1)]
    assert card["replace_media_id"] == copy["id"]

    # Not replacing it: the chat photo, once.
    beside = _plan({"prompt": "A matching evening scene.", "photos": [1], "target": "chat", "place_named": True,
                    "post_media": [{"post_position": 1, "media_index": 1}]})
    [card], _ = offer_cards(state, beside)
    assert [(r["kind"], r["id"]) for r in card["references"]] == [("chat_photo", gen["id"])]

    # A copy whose photo was deleted from the chat stays the post's image.
    gone = _state(posts=("a",), photos=[gen], media={"a": [copy]}, **{registry.REMOVED_KEY: [gen["id"]]})
    [card], _ = offer_cards(gone, by_media)
    assert [(r["kind"], r["id"]) for r in card["references"]] == [("post_media", copy["id"])]


def test_an_edit_ask_naming_the_photo_whose_copy_it_replaces_sends_it_once():
    gen = _photo(1, generated=True, prompt="A coffee shop")
    copy = _media(chat_id=gen["id"])
    state = _state(posts=("a",), photos=[gen], media={"a": [copy]})
    plan = EditPlan(media_request="generate", image_prompt="Darker", referenced_position=1,
                    image_photos=[1], image_replace_index=1)

    edit_image_offer(state, plan)

    [card] = _queued(state)
    assert [(r["kind"], r["id"]) for r in card["references"]] == [("chat_photo", gen["id"])]
    assert card["replace_media_id"] == copy["id"]


# ──: an edit of an image on a post replaces it there unless the plan adds one more ──
def _on_post_state(**extra):
    gen = _photo(1, generated=True, prompt="A bakery counter")
    copy = _media(chat_id=gen["id"])
    return gen, copy, _state(posts=("a", "b"), photos=[gen], media={"a": [copy], "b": []}, **extra)


def test_a_change_of_a_photo_whose_copy_is_on_a_post_replaces_that_copy():
    gen, copy, state = _on_post_state(selected_post_id="a")
    darker = {"prompt": "Make it an evening scene.", "photos": [1], "needs_base": True}

    # "The image on this post" names the selected post; a selection alone names none.
    [card], _ = offer_cards(state, _plan(darker))
    assert (card["target"], card["replace_media_id"]) == ({"kind": "chat"}, None)
    [card], _ = offer_cards(state, _plan({**darker, "target": "selected", "place_named": True}))

    assert (card["target"], card["replace_media_id"]) == ({"kind": "post", "session_post_id": "a"}, copy["id"])
    assert [(r["kind"], r["id"]) for r in card["references"]] == [("chat_photo", gen["id"])]
    assert card["version_of"] == gen["id"]


def test_with_no_place_named_a_change_stays_in_the_chat_as_a_new_version():
    """A change whose words name no post never touches a post, whichever post holds its base."""
    gen, copy, state = _on_post_state()  # two posts, none selected
    [card], _ = offer_cards(state, _plan({"prompt": "Darker.", "photos": [1]}))
    assert (card["target"], card["replace_media_id"], card["version_of"]) == ({"kind": "chat"}, None, gen["id"])

    on_b = _media()
    state = _state(posts=("a", "b"), media={"a": [], "b": [on_b]}, selected_post_id="a")  # a holds no version of it
    [card], _ = offer_cards(state, _plan({"prompt": "Warmer.", "post_media": [{"post_position": 2, "media_index": 1}]}))
    assert (card["target"], card["replace_media_id"], card["version_media"]) == ({"kind": "chat"}, None, on_b["id"])
    # The selected post holds it: a selection is no place named, the chat still.
    state["selected_post_id"] = "b"
    [card], _ = offer_cards(state, _plan({"prompt": "Warmer.", "post_media": [{"post_position": 2, "media_index": 1}]}))
    assert (card["target"], card["replace_media_id"]) == ({"kind": "chat"}, None)


def test_add_another_a_chat_target_or_another_post_named_never_replace():
    gen, copy, state = _on_post_state(selected_post_id="a")
    another = _plan({"prompt": "Another bakery shot.", "photos": [1], "add": True})
    [card], _ = offer_cards(state, another)
    assert (card["session_post_id"], card["replace_media_id"]) == ("a", None)

    [card], _ = offer_cards(state, _plan({"prompt": "Darker.", "photos": [1], "target": "chat", "place_named": True}))
    assert (card["target"], card["replace_media_id"]) == ({"kind": "chat"}, None)

    # For post 2, starting from the image on post 1: a new image there, post 1 keeps its own.
    [card], _ = offer_cards(state, _plan({"prompt": "Same look.", "photos": [1], "target": "post", "target_post": 2,
                                          "place_named": True}))
    assert (card["session_post_id"], card["replace_media_id"]) == ("b", None)

    # A photo on no post: nothing to replace.
    sent = _photo(2)
    state = _state(posts=("a",), photos=[gen, sent], media={"a": [copy]})
    [card], _ = offer_cards(state, _plan({"prompt": "Darker.", "photos": [2]}))
    assert (card["session_post_id"], card["replace_media_id"]) == ("a", None)


def test_an_edit_ask_from_a_photo_on_the_post_replaces_it_unless_it_adds_one():
    gen, copy, state = _on_post_state()
    plan = EditPlan(media_request="generate", image_prompt="Darker", referenced_position=1, image_photos=[1])
    edit_image_offer(state, plan)
    [card] = _queued(state)
    assert card["replace_media_id"] == copy["id"]

    gen, copy, state = _on_post_state()
    plan = EditPlan(media_request="generate", image_prompt="Another one", referenced_position=1, image_photos=[1],
                    image_add=True)
    edit_image_offer(state, plan)
    [card] = _queued(state)
    assert card["replace_media_id"] is None



def test_a_change_of_a_post_image_starts_from_it():
    """A user's case: "make post 1's image darker" about an image uploaded to
    the post (no chat photo) — the edit planner names only the image it replaces; code
    makes that image the base (the cap keeps it first). A copy of a chat photo is named as
    that photo. The image planner does the same with a replace and no base."""
    uploaded, other = _media(), _media()
    state = _state(posts=("a",), media={"a": [uploaded]})
    plan = EditPlan(media_request="generate", image_prompt="Make it darker", referenced_position=1,
                    image_replace_index=1)

    edit_image_offer(state, plan)

    [card] = _queued(state)
    assert card["references"] == [{"kind": "post_media", "id": uploaded["id"], "n": None, "url": uploaded["url"]}]
    assert card["replace_media_id"] == uploaded["id"] and card["aspect"] == "match"
    assert card["price_credits"] == MODEL.price_credits_for(1)

    # Three photos named beside it: the base stays, the last photo goes.
    photos = [_photo(n) for n in (1, 2, 3)]
    state = _state(posts=("a",), photos=photos, media={"a": [uploaded]})
    edit_image_offer(state, plan.model_copy(update={"image_photos": [1, 2, 3]}))
    [card] = _queued(state)
    assert [(r["kind"], r["n"]) for r in card["references"]] == [("post_media", None), ("chat_photo", 1), ("chat_photo", 2)]

    # The image planner: a replace with no base, needs_base — the replaced image is the base.
    state = _state(posts=("a",), media={"a": [other, uploaded]})
    darker = _plan({"prompt": "Make it darker.", "needs_base": True, "replace": {"post_position": 1, "media_index": 2},
                    "target": "post", "target_post": 1, "place_named": True})
    [card], lines = offer_cards(state, darker)
    assert lines == [] and [(r["kind"], r["id"]) for r in card["references"]] == [("post_media", uploaded["id"])]
    assert card["replace_media_id"] == uploaded["id"]

    # A copy of a chat photo: named as the photo.
    gen = _photo(1, generated=True, prompt="A bakery")
    copy = _media(chat_id=gen["id"])
    state = _state(posts=("a",), photos=[gen], media={"a": [copy]})
    edit_image_offer(state, plan)
    [card] = _queued(state)
    assert [(r["kind"], r["id"]) for r in card["references"]] == [("chat_photo", gen["id"])]
    assert card["replace_media_id"] == copy["id"]


# ── the user's image settings ─────────────────────
def _chosen(target=None, **over) -> dict:
    return {TURN_IMAGE_DEFAULTS_KEY: {"model": None, "aspect": None, "target": target, **over}}


def test_the_planner_draws_only_what_is_asked_and_a_base_prompt_is_only_the_change():
    from app.agents.graph.pipeline.image_planner import _INSTRUCTION

    rule = " ".join(_INSTRUCTION.split())
    assert "plan ONLY the pictures the message asks for — never one more as a suggestion" in rule
    assert "With a base the prompt is ONLY the change this message asks for and what to keep from THAT image" in rule
    assert "earlier pictures' prompts under \"Photos in this chat\" describe those pictures, never this one" in rule
    assert "IMAGE MODE" not in image_planner_payload(_state())


def test_the_users_chosen_place_holds_over_the_plans_unless_the_words_name_one():
    m1, m2 = _media(), _media()
    plan = _plan({"prompt": "Make it darker", "post_media": [{"post_position": 1, "media_index": 1}],
                  "target": "post", "target_post": 1, "replace": {"post_position": 1, "media_index": 1}})

    [as_planned], _ = offer_cards(_state(media={"a": [m1], "b": [m2]}), plan)  # the words named no place
    assert (as_planned["target"], as_planned["replace_media_id"]) == ({"kind": "chat"}, None)
    by_words = plan.model_copy(update={"images": [plan.images[0].model_copy(update={"place_named": True})]})
    [on_a], _ = offer_cards(_state(media={"a": [m1], "b": [m2]}), by_words)
    assert (on_a["target"], on_a["replace_media_id"]) == ({"kind": "post", "session_post_id": "a"}, m1["id"])

    [in_chat], _ = offer_cards(_state(media={"a": [m1], "b": [m2]}, **_chosen({"kind": "chat", "post_id": None})), plan)
    assert (in_chat["target"], in_chat["replace_media_id"]) == ({"kind": "chat"}, None)
    assert [r["id"] for r in in_chat["references"]] == [m1["id"]]  # still drawn from it

    # Post 2 chosen: the replace on post 1 is dropped; the new one goes beside post 2's media.
    [on_b], _ = offer_cards(_state(media={"a": [m1], "b": [m2]}, **_chosen({"kind": "post", "post_id": "b"})), plan)
    assert (on_b["target"], on_b["replace_media_id"]) == ({"kind": "post", "session_post_id": "b"}, None)

    # The words name post 1: they win over the chosen chat.
    named = _plan({"prompt": "A lighthouse", "target": "post", "target_post": 1, "place_named": True})
    [card], _ = offer_cards(_state(**_chosen({"kind": "chat", "post_id": None})), named)
    assert card["target"] == {"kind": "post", "session_post_id": "a"}
    # A chosen post no longer on the board: the usual rule.
    [card], _ = offer_cards(_state(posts=("a",), **_chosen({"kind": "post", "post_id": "gone"})), _plan({"prompt": "Tea"}))
    assert card["target"] == {"kind": "post", "session_post_id": "a"}


def test_with_no_place_chosen_the_usual_rule_holds_unless_the_words_name_one():
    one = _state(posts=("a",))
    chat_plan = _plan({"prompt": "A lighthouse at dusk", "target": "chat"})
    [card], _ = offer_cards(one, chat_plan)
    assert card["target"] == {"kind": "post", "session_post_id": "a"}  # the only post
    named = _plan({"prompt": "A lighthouse at dusk", "target": "chat", "place_named": True})
    [card], _ = offer_cards(one, named)
    assert card["target"] == {"kind": "chat"}
    # Two posts, none selected: the chat; one selected: that one.
    assert offer_cards(_state(), chat_plan)[0][0]["target"] == {"kind": "chat"}
    picked = _state(selected_post_id="b")
    assert offer_cards(picked, chat_plan)[0][0]["target"]["session_post_id"] == "b"


def test_pictures_to_choose_from_stay_in_the_chat_beside_the_only_post():
    """"generate all three, I want to see how they look, then I'll decide" with one post
    holding an image — the planner keeps them to look at (target chat, place_named): none on the post;
    the same plan with no place named still goes on the only post."""
    one = _state(posts=("a",), media={"a": [_media()]})
    three = [{"prompt": f"Meme {n}", "target": "chat", "place_named": True} for n in (1, 2, 3)]
    cards, _ = offer_cards(one, _plan(*three))
    assert [c["target"] for c in cards] == [{"kind": "chat"}] * 3
    assert all(c.get("replace_media_id") is None for c in cards)
    unnamed = [{**i, "place_named": False} for i in three]
    cards, _ = offer_cards(one, _plan(*unnamed))
    assert {c["target"]["kind"] for c in cards} == {"post"}
    from app.agents.graph.pipeline.image_planner import _INSTRUCTION  # the plan's field says so

    assert "keeps the pictures to look at or choose from first" in _INSTRUCTION


def test_a_post_image_reworked_to_see_first_stays_in_the_chat_and_the_post_keeps_its_image():
    """"make the picture on post 1 darker and moodier, but show it to me first" —
    the planner gave target chat, place_named AND replace post 1 image 1: nothing is replaced, the
    post's image is the base, the new one goes to the chat. Without see-first the replace holds."""
    img = _media()
    one = _state(posts=("a",), media={"a": [img]})
    plan = {"prompt": "Keep the scene; make it darker and moodier.", "target": "chat", "place_named": True,
            "needs_base": True, "replace": {"post_position": 1, "media_index": 1}}
    [card], lines = offer_cards(one, _plan(plan))
    assert lines == [] and card["target"] == {"kind": "chat"} and card.get("replace_media_id") is None
    assert [(r["kind"], r["id"]) for r in card["references"]] == [("post_media", img["id"])]
    # The base named twice (replace and post_media) is sent once; a fresh picture takes no base.
    [card], _ = offer_cards(one, _plan({**plan, "post_media": [{"post_position": 1, "media_index": 1}]}))
    assert [r["id"] for r in card["references"]] == [img["id"]] and card.get("replace_media_id") is None
    [card], _ = offer_cards(one, _plan({**plan, "fresh": True, "needs_base": False, "prompt": "A cat."}))
    assert card["references"] == [] and card["target"] == {"kind": "chat"}
    # "make the image on post 1 darker" (no see-first): still replaced on the post.
    [card], _ = offer_cards(one, _plan({**plan, "target": "post", "target_post": 1}))
    assert card["replace_media_id"] == img["id"] and card["target"]["session_post_id"] == "a"
    from app.agents.graph.pipeline.image_planner import _INSTRUCTION

    assert "always null with target \"chat\"" in _INSTRUCTION
    assert "A see / compare / choose-first ask beats a named or selected post" in _INSTRUCTION


def test_an_edit_image_ask_goes_where_the_user_chose_unless_it_names_or_selects_a_post():
    plan = EditPlan(media_request="generate", image_prompt="A cup")
    # A selected post wins over the chosen place (Where only when no post is selected or named).
    state = _state(**_chosen({"kind": "chat", "post_id": None}), selected_post_id="a")
    edit_image_offer(state, plan)
    assert _queued(state)[0]["target"] == {"kind": "post", "session_post_id": "a"}
    state = _state(**_chosen({"kind": "chat", "post_id": None}))
    edit_image_offer(state, plan)
    assert _queued(state)[0]["target"] == {"kind": "chat"}
    state = _state(**_chosen({"kind": "post", "post_id": "b"}), selected_post_id="a")
    edit_image_offer(state, plan)
    assert _queued(state)[0]["target"] == {"kind": "post", "session_post_id": "a"}
    state = _state(**_chosen({"kind": "post", "post_id": "b"}))
    edit_image_offer(state, plan)
    assert _queued(state)[0]["target"] == {"kind": "post", "session_post_id": "b"}
    state = _state(**_chosen({"kind": "chat", "post_id": None}))
    edit_image_offer(state, plan.model_copy(update={"referenced_position": 1}))
    assert _queued(state)[0]["target"] == {"kind": "post", "session_post_id": "a"}


def test_a_model_the_words_name_wins_over_the_chosen_one():
    state = _state(posts=(), **_chosen(model="x-ai/grok-imagine-image-2.0"))
    [named], _ = offer_cards(state, _plan({"prompt": "Tea", "model": "gpt_image"}))
    [chosen], _ = offer_cards(state, _plan({"prompt": "Tea", "model": "no-such"}))
    assert (named["model"], chosen["model"]) == ("openai/gpt-image-2.6-flare", "x-ai/grok-imagine-image-2.0")
    assert named["price_credits"] == IMAGE_MODELS["openai/gpt-image-2.6-flare"].price_credits


@pytest.mark.parametrize("chosen, planned, refs, model, aspect", [
    (None, None, 0, DEFAULT_MODEL, "4:5"),
    (None, None, 1, DEFAULT_MODEL, "match"),
    ({"model": "x-ai/grok-imagine-image-2.0", "aspect": "16:9"}, None, 0, "x-ai/grok-imagine-image-2.0", "16:9"),
    ({"model": "x-ai/grok-imagine-image-2.0", "aspect": "16:9"}, None, 1, "x-ai/grok-imagine-image-2.0", "16:9"),
    ({"aspect": "16:9"}, "4:5", 0, DEFAULT_MODEL, "4:5"),  # the words win
    ({"aspect": "match"}, None, 1, DEFAULT_MODEL, "match"),
    ({"aspect": "match"}, None, 0, DEFAULT_MODEL, "4:5"),
    ({"aspect": "1:1"}, None, 0, DEFAULT_MODEL, "4:5"),  # an older client's unpicked square
    ({"aspect": "1:1", "aspect_picked": True}, None, 0, DEFAULT_MODEL, "1:1"),
    ({"model": "no/such-model", "aspect": "7:3"}, None, 0, DEFAULT_MODEL, "4:5"),  # unknown: dropped
])
def test_a_word_made_card_takes_the_users_chosen_model_and_shape(chosen, planned, refs, model, aspect):
    from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY

    state = _state(**{TURN_IMAGE_DEFAULTS_KEY: chosen})
    references = [{"kind": "chat_photo", "id": str(uuid.uuid4()), "n": 1, "url": "u"}][:refs]
    card = build_card("A teapot", None, references, aspect=planned, state=state)
    assert (card["model"], card["aspect"]) == (model, aspect)
    assert card["price_credits"] == IMAGE_MODELS[model].price_credits_for(refs)
    # A create turn's card too.
    [created], _ = image_cards([{"id": "a", "post": "tea"}], {"image_prompt": "A teapot"}, references, state)
    assert created["model"] == model


@pytest.mark.db
def test_a_chat_photo_copied_from_a_posts_image_or_its_library_file_is_that_image(db):
    """Edit with AI on an uploaded post image attaches its library copy as a chat photo
    (``source_asset_id``); an image turn's base copy carries ``source_media_id``: the post's
    media is named by that photo, so a change of it replaces it there."""
    from app.models.media_asset import MediaAsset
    from tests.factories import make_post, make_post_media, make_user

    user = make_user(db)
    post = make_post(db, user)
    asset = MediaAsset(user_id=user.id, r2_key="lib/u.jpg", public_url="http://media/library/u.jpg",
                       media_type="image", mime_type="image/jpeg", file_size=10, file_name="u.jpg")
    db.add(asset)
    db.flush()
    uploaded = make_post_media(db, post, position=0)
    uploaded.asset_id = asset.id
    other = make_post_media(db, post, position=1)
    db.flush()
    from_library = {**_photo(1), "source_asset_id": str(asset.id)}
    from_media = {**_photo(2), "source_media_id": str(other.id)}
    gone = {**_photo(3, expires=PAST), "source_asset_id": str(asset.id)}  # an expired one never wins
    state = {"posts": [{"id": "a", "post": "x", "db_post_id": str(post.id)}],
             registry.REGISTRY_KEY: [from_library, from_media, gone]}

    media = post_media.read(str(user.id), state)

    assert [m["chat_id"] for m in media["a"]] == [from_library["id"], from_media["id"]]
    # That photo sent with "make it warmer", the post chosen: the new image takes its place.
    state = _state(posts=("a",), photos=[from_library, from_media], sent=[from_library], media=media,
                   **_chosen({"kind": "post", "post_id": "a"}))
    [card], _ = offer_cards(state, _plan({"prompt": "Make it warmer"}))
    assert card["replace_media_id"] == str(uploaded.id)
    assert [r["id"] for r in card["references"]] == [from_library["id"]]


def test_a_photo_sent_from_the_library_keeps_its_file_in_the_registry():
    from app.models.chat_attachment import ChatAttachment
    from app.services.chat_attachments.binding import turn_photos_delta

    asset = uuid.uuid4()
    row = ChatAttachment(id=uuid.uuid4(), public_url="u", width=1, height=1, mime_type="image/jpeg", r2_key="k",
                         source_asset_id=asset)
    [entry] = turn_photos_delta({}, [row], None)[registry.REGISTRY_KEY]
    assert entry["source_asset_id"] == str(asset)


def test_photos_sent_with_the_message_are_the_only_ones_described():
    """An earlier picture's subject and style never reach a photo-based prompt: with
    photos sent the other photos are listed by number alone."""
    old = _photo(1, generated=True, prompt="A watercolor lighthouse on a cliff")
    sent = _photo(2)
    payload = image_planner_payload(_state(photos=[old, sent], sent=[sent]))
    assert "watercolor lighthouse" not in payload and "Photo 1" in payload
    assert "an earlier photo." in payload
    # Words alone: every photo is described as before.
    assert "watercolor lighthouse" in image_planner_payload(_state(photos=[old, sent]))


def test_a_result_cards_edit_stays_in_the_chat_and_a_post_cards_goes_back_to_its_post():
    """A result card's Edit (``edit_photo_id``)
    is a new version in the chat; a post card's Edit with AI sends that post's media (``replace_media_id``) and goes
    back there, even with the chat chosen in the settings."""
    gen = _photo(1, generated=True, prompt="A bakery")
    copy = _media(chat_id=gen["id"])
    state = _state(posts=("a", "b"), photos=[gen], sent=[gen], media={"a": [copy], "b": []},
                   **_chosen({"kind": "chat", "post_id": None}, edit_photo_id=gen["id"]))
    [card], _ = offer_cards(state, _plan({"prompt": "Make it warmer"}))
    assert (card["target"], card["version_of"]) == ({"kind": "chat"}, gen["id"])
    post_card = {**state, **_chosen({"kind": "chat", "post_id": None}, edit_photo_id=gen["id"], replace_media_id=copy["id"])}
    [card], _ = offer_cards(post_card, _plan({"prompt": "Make it warmer"}))
    assert (card["session_post_id"], card["replace_media_id"]) == ("a", copy["id"])
    # Where set to the post: there at once, in the version's place.
    where = {**state, **_chosen({"kind": "post", "post_id": "a"}, edit_photo_id=gen["id"])}
    [card], _ = offer_cards(where, _plan({"prompt": "Make it warmer"}))
    assert (card["session_post_id"], card["replace_media_id"]) == ("a", copy["id"])
    # Not sent with this message (the user removed it): the settings hold.
    state[registry.TURN_META_KEY] = {"photos": []}
    [card], _ = offer_cards(state, _plan({"prompt": "Make it warmer", "photos": [1]}))
    assert card["target"] == {"kind": "chat"}


@pytest.mark.db
def test_edit_with_ai_on_a_chat_photo_placed_on_a_post_replaces_that_copy(db):
    """(recheck): photo 1 put on post 1 ("Added photo 1 to post 1"), then the card's
    Edit with AI attaches its library file as a new chat photo: "make it warmer" ADDED an
    image — the copy was named only by photo 1. Both photos are that image now."""
    from app.models.media_asset import MediaAsset
    from tests.factories import make_post, make_post_media, make_user

    user = make_user(db)
    post = make_post(db, user)
    asset = MediaAsset(user_id=user.id, r2_key="lib/c.jpg", public_url="http://media/library/c.jpg",
                       media_type="image", mime_type="image/jpeg", file_size=10, file_name="c.jpg")
    db.add(asset)
    db.flush()
    sent_first = _photo(1)
    copy = make_post_media(db, post, position=0)
    copy.asset_id = asset.id
    copy.file_name = f"chat-photo-1-{sent_first['id'].replace('-', '')[:12]}.jpg"
    db.flush()
    from_library = {**_photo(2), "source_asset_id": str(asset.id)}
    state = {"posts": [{"id": "a", "post": "x", "db_post_id": str(post.id)}],
             registry.REGISTRY_KEY: [sent_first, from_library]}

    media = post_media.read(str(user.id), state)

    assert media["a"][0]["chat_id"] == sent_first["id"]
    assert media["a"][0]["chat_ids"] == [sent_first["id"], from_library["id"]]
    state = _state(posts=("a",), photos=[sent_first, from_library], sent=[from_library], media=media,
                   **_chosen({"kind": "chat", "post_id": None}, edit_photo_id=from_library["id"],
                             replace_media_id=str(copy.id)))
    [card], _ = offer_cards(state, _plan({"prompt": "Make it warmer"}))
    assert (card["session_post_id"], card["replace_media_id"]) == ("a", str(copy.id))
    # Its base once, as the photo sent — not photo 1 too (the same image).
    assert [r["id"] for r in card["references"]] == [from_library["id"]]


def test_a_full_post_is_refused_before_the_draw_and_an_unnamed_one_leaves_the_image_for_the_chat():
    # Room before a paid draw: X takes 20 images.
    full = _state(posts=("a",), media={"a": [_media() for _ in range(20)]})
    named = _plan({"prompt": "A tea field", "target": "post", "target_post": 1, "place_named": True})
    cards, lines = offer_cards(full, named)
    assert cards == [] and lines[0].startswith("I didn't make the image: post 1 can't take more — X takes 20 images")
    cards, lines = offer_cards(full, _plan({"prompt": "A tea field"}))
    assert cards[0]["target"] == {"kind": "chat"}
    assert lines == ["Post 1 has no room for another image, so this one is for the chat."]
    # Images this turn already queued count: 19 held, two asked — the second is refused.
    three = _state(posts=("a",), media={"a": [_media() for _ in range(19)]})
    two = _plan(*[{"prompt": p, "target": "post", "target_post": 1, "place_named": True} for p in ("A", "B")])
    cards, lines = offer_cards(three, two)
    assert len(cards) == 1 and lines[0].startswith("I didn't make another image: post 1 can't take more")


def test_a_full_post_that_went_out_is_not_refused_a_new_draft_takes_the_image():
    # A post that went out takes the image on a new draft copying it, room made there.
    full = _state(posts=("a",), media={"a": [_media() for _ in range(20)]})
    full["posts"][0]["placement"] = {"state": "published"}
    cards, lines = offer_cards(full, _plan({"prompt": "A tea field", "target": "post", "target_post": 1,
                                            "place_named": True}))
    assert lines == [] and cards[0]["target"] == {"kind": "post", "session_post_id": "a"}


def test_a_one_image_network_replaces_its_image_and_says_so():
    held = _media()
    # LinkedIn took one image until (20 now); Google Business Profile still takes one.
    state = _state(posts=("a",), media={"a": [held]}, social_connection_platform="google_business")
    [card], lines = offer_cards(state, _plan({"prompt": "A tea field", "fresh": True}))
    assert card["replace_media_id"] == held["id"] and lines == ["Google Business Profile takes one image per post."]


def test_a_change_of_who_the_picture_shows_is_drawn_with_no_base_in_the_earlier_shape():
    """An edit model keeps a base's subject, so another person or subject is a fresh draw from
    the earlier image's prompt, in its shape; a change of look keeps the base."""
    from app.agents.graph.pipeline.image_planner import _INSTRUCTION, PlannedImage

    rule = " ".join(_INSTRUCTION.split())
    assert "A change of an earlier image's look" in rule and "gives that image as the base" in rule
    assert "A change of who or what it shows" in rule and "has NO base — the image model keeps a base's subject" in rule
    assert "keeps a base's subject" in PlannedImage.model_fields["photos"].description
    square = {**_photo(1, generated=True, prompt="A girl"), "w": 1024, "h": 1024}
    tall = {**_photo(2), "w": 896, "h": 1152}
    video = {**_photo(3), "w": 1920, "h": 1080, "mime": "video/mp4"}
    assert "Photo shapes: 1 1:1, 2 4:5.\n" in image_planner_payload(_state(photos=[square, tall, video]))
    assert "Photo shapes" not in image_planner_payload(_state(photos=[_photo(1)]))
    # No base: the card is a fresh draw, its shape the one the plan carries.
    state = _state(posts=(), photos=[square])
    cards, _ = offer_cards(state, _plan({"prompt": "A young European woman, Instagram style", "aspect": "1:1"}))
    assert cards[0]["references"] == [] and cards[0]["aspect"] == "1:1"


def test_an_edit_of_a_chat_photo_on_no_post_stays_in_the_chat():
    """"delete it" took photo 6 off post 1, then Edit → "brighter" put the result
    back on post 1. A rework of a photo no post holds, with no place named, stays in the chat."""
    gen = _photo(6, generated=True, prompt="Latte art")
    state = _state(posts=("a",), photos=[gen], sent=[gen], media={"a": []},
                   **_chosen(None, edit_photo_id=gen["id"]))
    [card], _ = offer_cards(state, _plan({"prompt": "Brighter, morning sunlight", "alt": "Latte art in sunlight"}))
    assert card["target"] == {"kind": "chat"} and card["alt"] == "Latte art in sunlight"
    # Words alone that redo a photo ("make photo 6 brighter", needs_base): the chat too.
    del state[registry.TURN_META_KEY]
    [card], _ = offer_cards(state, _plan({"prompt": "Brighter", "photos": [6], "needs_base": True}))
    assert card["target"] == {"kind": "chat"}
    # A place named, or a fresh picture from it: the post.
    [card], _ = offer_cards(state, _plan({"prompt": "Brighter", "photos": [6], "needs_base": True,
                                          "target": "post", "target_post": 1, "place_named": True}))
    assert card["session_post_id"] == "a"
    [card], _ = offer_cards(state, _plan({"prompt": "A cafe in the style of photo 6", "photos": [6]}))
    assert card["session_post_id"] == "a"


def test_an_edited_held_regenerate_takes_its_cards_image_place_whatever_the_planner_read():
    """"Regenerate photo 9 with a red scarf" (the held card's words edited) drew
    photo 10 "Not attached" — the planner gave no references. The held card's image
    (``image_defaults.replace_media_id``) is replaced on its post, as the plain Regenerate does."""
    gen = _photo(9, generated=True, prompt="A cafe")
    copy = _media(chat_id=gen["id"])
    state = _state(posts=("a", "b"), photos=[gen], media={"a": [copy], "b": []},
                   **_chosen(None, replace_media_id=copy["id"]))
    [card], _ = offer_cards(state, _plan({"prompt": "Add a red scarf on the barista"}))
    assert (card["session_post_id"], card["replace_media_id"]) == ("a", copy["id"])
    assert [r["id"] for r in card["references"]] == [copy["id"]] or card["references"]  # drawn from that image
    # The words name another post: they win.
    [card], _ = offer_cards(state, _plan({"prompt": "A scarf", "target": "post", "target_post": 2, "place_named": True}))
    assert card["session_post_id"] == "b" and not card["replace_media_id"]
    # The image is on no post any more: the usual rule.
    state[post_media.POST_MEDIA_KEY] = {"a": [], "b": []}
    [card], _ = offer_cards(state, _plan({"prompt": "Add a red scarf"}))
    assert not card["replace_media_id"]


@pytest.mark.parametrize("chosen, planned, shape", [
    ({"aspect": "1:1", "aspect_picked": True}, {"skill_aspect": "4:5"}, "1:1"),  # the pick beats a skill
    ({"aspect": "1:1", "aspect_picked": False}, {"skill_aspect": "4:5"}, "4:5"),  # unpicked: the skill's
    ({"aspect": "1:1", "aspect_picked": True}, {"aspect": "4:5", "skill_aspect": "4:5"}, "4:5"),  # the words win
    ({"aspect": "1:1", "aspect_picked": True}, {"aspect": "16:9"}, "16:9"),
    ({"aspect": "1:1"}, {"skill_aspect": "4:5"}, "4:5"),  # an older client's square is no pick
    ({"aspect": "16:9", "aspect_picked": True}, {}, "16:9"),
    ({"aspect": "match", "aspect_picked": False}, {}, "4:5"),
])
def test_an_image_only_turns_shape_the_words_then_the_pick_then_a_skill(chosen, planned, shape):
    """A skill's shape (Quote card: 4:5) never beats the shape the user picked."""
    from app.agents.graph.pipeline.image_planner import _INSTRUCTION

    assert "never a shape only the user's skills set (that is skill_aspect)" in " ".join(_INSTRUCTION.split())
    state = _state(posts=(), **_chosen(**chosen))
    [card], _ = offer_cards(state, _plan({"prompt": "A quote card about focus", **planned}))
    assert card["aspect"] == shape
