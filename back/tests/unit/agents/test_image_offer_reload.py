"""A Studio image card after a reload, and the create planner's image prompt.

QA's live walk found two defects:

* after a reload a finished image card offered "Generate image" again (the press was
  free — the card's ``offer_id`` keys it — but invited a second one). The session GET
  now reads what each card's click made (``sessions/image_offers.read_image_offers``,
  by the generation's idempotency key) and puts it on the card as ``generation``;
* a create turn's card prompt was the post's opening words: ``image_prompt`` was a
  mixin field, so it came first in the planner's schema, before ``media_request``,
  and the planner left it empty. It now follows ``media_request``, and a plan with
  none gets one from its own subject (``create_place.fallback_image_prompt``).

No model runs: the plan is the one a model would return.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.agents.graph.pipeline.create_place import (
    PLAN_ACTIONS_KEY,
    create_place_node,
    fallback_image_prompt,
    remember_plan_actions,
)
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, TURN_DRAW_QUEUE_KEY
from app.models.image_generation import ImageGeneration
from app.schemas.session import ActionCard, ChatMessage, MessageType
from app.services.sessions.image_offers import apply_image_offers, read_image_offers
from tests.factories import make_post, make_post_media, make_user
from tests.support.fakes.graph import FakeCtx


def _generation(db, user, post, key, status, *, media=None, charged="0", error=None) -> ImageGeneration:
    row = ImageGeneration(
        user_id=user.id, post_id=post.id, prompt="A teapot at dawn", model="m", aspect="1:1",
        status=status, error_code=error, price_credits=Decimal("4"), credits_charged=Decimal(charged),
        media_id=media.id if media else None, idempotency_key=key,
    )
    db.add(row)
    db.commit()
    return row


def _card(offer_id: str, post_id: str = "p1") -> dict:
    return {"kind": "image_offer", "session_post_id": post_id, "prompt": "A teapot", "offer_id": offer_id,
            "model": "m", "price_credits": 4}


def _state(user, *cards) -> dict:
    return {"_user_id": str(user.id), ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": list(cards)}]}


# --------------------------------------------------------------------------- #
# The card after a reload
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_the_get_reads_what_each_cards_click_made_by_its_offer_id(db):
    user, other = make_user(db), make_user(db)
    post = make_post(db, user)
    media = make_post_media(db, post, public_url="https://cdn.test.postory/teapot.jpg")
    done_key, running_key, failed_key, unpressed_key = (uuid.uuid4() for _ in range(4))
    done = _generation(db, user, post, done_key, "succeeded", media=media, charged="3.00")
    running = _generation(db, user, post, running_key, "running")
    _generation(db, user, post, failed_key, "failed", error="provider_error")
    # Another user's generation under the same key is never this card's.
    _generation(db, other, make_post(db, other), unpressed_key, "succeeded", charged="4")

    state = _state(user, *(_card(str(k)) for k in (done_key, running_key, failed_key, unpressed_key)),
                   {"kind": "receipt", "action": "queued"}, _card("not-a-uuid"))
    offers = read_image_offers(state)

    assert set(offers) == {str(done_key), str(running_key), str(failed_key)}
    assert offers[str(done_key)] == {"id": str(done.id), "status": "succeeded", "error_code": None,
                                     "credits_charged": 3.0, "image_url": "https://cdn.test.postory/teapot.jpg"}
    assert (offers[str(running_key)]["id"], offers[str(running_key)]["status"]) == (str(running.id), "running")
    assert offers[str(running_key)]["image_url"] is None
    assert offers[str(failed_key)]["error_code"] == "provider_error"


@pytest.mark.db
def test_an_offer_clicked_as_an_image_turn_reads_its_turns_generation(db):
    """S3: the click sends the image turn with the card's offer_id and a fresh key; the
    turn's ``image`` card carries that offer_id, so the offer reads that generation (the
    newer click's when pressed twice)."""
    user = make_user(db)
    post = make_post(db, user)
    offer = str(uuid.uuid4())
    first = _generation(db, user, post, uuid.uuid4(), "failed", error="provider_error")
    second = _generation(db, user, post, uuid.uuid4(), "running")

    def image_card(row):
        return {"kind": "image", "offer_id": offer, "generation": {"id": str(row.id), "status": "queued"}}

    offers = read_image_offers(_state(user, _card(offer), image_card(first), image_card(second)))
    assert (offers[offer]["id"], offers[offer]["status"]) == (str(second.id), "running")


@pytest.mark.db
def test_no_card_or_no_user_reads_nothing(db):
    user = make_user(db)
    assert read_image_offers({"_user_id": str(user.id)}) == {}
    assert read_image_offers({ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": [_card(str(uuid.uuid4()))]}]}) == {}
    assert read_image_offers(None) == {}


def test_the_read_goes_on_its_own_card_only():
    pressed, unpressed = str(uuid.uuid4()), str(uuid.uuid4())
    gen_id = str(uuid.uuid4())
    message = ChatMessage(
        type=MessageType.agent, content="Here", timestamp=datetime.now(timezone.utc),
        cards=[ActionCard.model_validate(_card(pressed)), ActionCard.model_validate(_card(unpressed, "p2")),
               ActionCard.model_validate({"kind": "receipt", "action": "queued"})],
    )
    offers = {pressed: {"id": gen_id, "status": "succeeded", "error_code": None, "credits_charged": 3.0,
                        "image_url": "https://cdn.test.postory/t.jpg"}}

    [out] = apply_image_offers([message], offers)

    first, second, third = out.cards
    assert (str(first.generation.id), first.generation.status, first.generation.credits_charged) == (gen_id, "succeeded", 3.0)
    assert first.generation.image_url == "https://cdn.test.postory/t.jpg"
    assert second.generation is None and third.generation is None
    assert message.cards[0].generation is None  # a copy: the cached message is untouched
    assert apply_image_offers([message], {}) == [message]


@pytest.mark.db
def test_a_stopped_turns_message_names_its_drawn_images_as_they_come(db):
    """A create stopped while its images drew said "3 images are still being
    drawn" forever; the GET now words it from the cards as they stand."""
    from app.models.chat_attachment import ChatAttachment
    from app.services.chat_attachments import registry

    user = make_user(db)
    rows = [ImageGeneration(user_id=user.id, prompt="An evening walk", model="m", aspect="1:1", status="running",
                            price_credits=Decimal("6"), credits_charged=Decimal("0"), idempotency_key=uuid.uuid4())
            for _ in range(3)]
    db.add_all(rows)
    db.commit()
    closing = {"reason": "cancelled", "failure": None, "language": "en", "counts": {"posts_kept": 3}}
    cards = [{"kind": "image", "generation": {"id": str(r.id), "status": "running", "error_code": None,
                                              "credits_charged": 0, "image_url": None},
              "chat_photo_id": None, "photo_n": None, "prompt": "An evening walk", "model": "m", "aspect": "1:1",
              "references": [], "price_credits": 6, "placed": None, "reason_code": "stopped", "closing": closing}
             for r in rows]
    state = {"_user_id": str(user.id), ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": cards}],
             registry.REGISTRY_KEY: []}
    kept = "Stopped. The 3 posts that were already finished have been kept — you'll find them on your board."

    def shown() -> str:
        message = ChatMessage(type=MessageType.agent, content="stale", timestamp=datetime.now(timezone.utc),
                              cards=[ActionCard.model_validate(c) for c in cards])
        [out] = apply_image_offers([message], read_image_offers(state))
        return out.content

    def land(row, n):
        photo = ChatAttachment(user_id=user.id, r2_key=f"{user.id}/chat/{n}.jpg", incoming_key=f"in/{n}",
                               public_url=f"http://media/{n}.jpg", mime_type="image/jpeg", file_size=10,
                               width=4, height=3, status="uploaded")
        db.add(photo)
        db.flush()
        row.status, row.chat_attachment_id, row.credits_charged = "succeeded", photo.id, Decimal("6")
        db.commit()
        state[registry.REGISTRY_KEY] = [*state[registry.REGISTRY_KEY], {"n": n, "id": str(photo.id), "url": "u"}]

    drawing = "images already drawing will finish and are charged when they land — they will show up in this chat and your media library."
    assert shown() == f"{kept} 3 {drawing}"
    land(rows[0], 13)
    assert shown() == (f"{kept} Here's your image — photo 13. The turn stopped before it went on a post — it's in this "
                       f"chat and your media library. 2 {drawing}")
    land(rows[1], 14)
    land(rows[2], 15)
    assert shown() == f"{kept} Here are your images — photos 13, 14 and 15, in this chat and your media library."

    # One image, no post kept (the IMAGE branch): said as the image turn says it.
    one = {**cards[0], "closing": {**closing, "counts": {}}}
    state[ACTION_CARDS_LOG_KEY] = [{"ts": 1.0, "cards": [one]}]
    cards[:] = [one]
    assert shown() == ("Stopped. Here's your image — photo 13. The turn stopped before it went on a post — it's in this "
                       "chat and your media library.")


@pytest.mark.db
def test_a_photo_left_in_the_chat_then_put_on_a_post_and_taken_off_reads_no_longer_on_a_post(db):
    """Photo 3 (its turn: no post chosen), put on post 1 and removed, kept reading
    "Not attached — no post was chosen"; photo 6, placed by its turn, read "No longer on a post".
    Marked as put on a post (``registry.PUT_ON_POST``), it reads the same."""
    from app.models.chat_attachment import ChatAttachment
    from app.services.chat_attachments import registry

    user = make_user(db)
    photo = ChatAttachment(user_id=user.id, r2_key=f"{user.id}/chat/3.jpg", incoming_key="in/3",
                           public_url="http://media/3.jpg", mime_type="image/jpeg", file_size=10,
                           width=4, height=3, status="uploaded")
    db.add(photo)
    db.flush()
    row = ImageGeneration(user_id=user.id, prompt="A cafe", model="m", aspect="1:1", status="succeeded",
                          price_credits=Decimal("6"), credits_charged=Decimal("6"), idempotency_key=uuid.uuid4(),
                          chat_attachment_id=photo.id)
    db.add(row)
    db.commit()
    card = {"kind": "image", "generation": {"id": str(row.id), "status": "succeeded", "error_code": None,
                                            "credits_charged": 6, "image_url": None},
            "chat_photo_id": str(photo.id), "photo_n": 3, "prompt": "A cafe", "model": "m", "aspect": "1:1",
            "references": [], "price_credits": 6, "placed": None, "reason_code": "no_target"}
    entry = {"n": 3, "id": str(photo.id), "url": "u"}
    state = {"_user_id": str(user.id), ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": [card]}],
             registry.REGISTRY_KEY: [entry]}

    def reason():
        message = ChatMessage(type=MessageType.agent, content="x", timestamp=datetime.now(timezone.utc),
                              cards=[ActionCard.model_validate(card)])
        [out] = apply_image_offers([message], read_image_offers(state))
        return out.cards[0].reason_code

    assert reason() == "no_target"  # never on a post: "Not attached — no post was chosen"
    state[registry.REGISTRY_KEY] = [{**entry, registry.PUT_ON_POST: True}]
    assert reason() is None  # "No longer on a post"


# --------------------------------------------------------------------------- #
# The create planner's image prompt
# --------------------------------------------------------------------------- #
def test_the_planner_writes_image_prompt_after_it_decides_on_an_image():
    fields = list(PostPlan.model_json_schema()["properties"])
    # The words that asked for it (image_quote) sit between the decision and the prompt.
    assert fields.index("media_request") + 1 == fields.index("image_quote") == fields.index("image_prompt") - 1
    assert PostPlan.model_validate({"brief": "b", "image_prompt": " null "}).image_prompt == ""


def _plan(**over) -> PostPlan:
    return PostPlan.model_validate({"brief": "Write a post on why mornings matter for founders",
                                    "media_request": "generate", **over})


def test_an_image_ask_without_a_prompt_gets_one_from_the_plans_subject_not_the_posts_words():
    state: dict = {}
    remember_plan_actions(state, _plan(angles=["  the quiet hour  before email ", "evening rituals"]))
    assert state[PLAN_ACTIONS_KEY]["image_prompt"] == (
        "An image for a social media post on this subject: the quiet hour before email"
    )
    remember_plan_actions(state, _plan())
    assert state[PLAN_ACTIONS_KEY]["image_prompt"].endswith("why mornings matter for founders")
    remember_plan_actions(state, _plan(image_prompt="A sunrise over a desk with coffee"))
    assert state[PLAN_ACTIONS_KEY]["image_prompt"] == "A sunrise over a desk with coffee"
    remember_plan_actions(state, _plan(media_request="none"))
    assert state[PLAN_ACTIONS_KEY]["image_prompt"] == ""
    assert fallback_image_prompt(type("P", (), {"brief": " ", "angles": []})()) == ""


def test_a_create_turns_card_prompt_is_the_plans_not_the_posts_opening(monkeypatch):
    state = {"_pending_post:a": {"id": "a", "post": "Mornings are a founder's best asset. Here is why."},
             PENDING_CREATED_KEY: {"request": "x", "post_ids": ["a"], "count": 1}}
    monkeypatch.setattr("app.services.studio_placement.resolve", lambda state, fields: None)
    remember_plan_actions(state, _plan())

    asyncio.run(create_place_node(FakeCtx(state=state), {"created": True}))

    [card] = state[TURN_DRAW_QUEUE_KEY]  # drawn by create_draw
    assert not card["prompt"].startswith("Mornings are")
    assert "why mornings matter for founders" in card["prompt"]


@pytest.mark.parametrize('models', [
    ('codex-subscription-image', 'codex-subscription-image'),
    ('paid-model', 'paid-model'),
    ('codex-subscription-image', 'paid-model'),
])
def test_pending_image_projection_keeps_models_payment_copy_and_structured_refusal(models):
    from app.agents.graph.pipeline.image_draw import closing_message
    from app.services.sessions.image_offers import IMAGE_KEY

    closing = {'reason': 'failed', 'failure': 'subscription_logged_out', 'language': 'en', 'counts': {},
               'subscription_failure': {'provider': 'codex', 'code': 'logged_out',
                                        'resets_at': None}}
    cards, offers = [], {}
    for model in models:
        generation = {'id': str(uuid.uuid4()), 'status': 'running', 'error_code': None,
                      'credits_charged': 0, 'image_url': None}
        card = {'kind': 'image', 'model': model, 'prompt': 'a lime', 'aspect': '1:1',
                'generation': generation, 'references': [], 'photo_n': None, 'placed': None}
        cards.append(card)
        offers[IMAGE_KEY + generation['id']] = {'generation': generation, 'photo_n': None,
            'chat_photo_id': None, 'reason_code': None, 'closing': closing}
    initial = closing_message(closing, cards)
    message = ChatMessage(type=MessageType.agent, content=initial, timestamp=datetime.now(timezone.utc),
                          cards=[ActionCard.model_validate(card) for card in cards])
    [reloaded] = apply_image_offers([message], offers)
    [polled] = apply_image_offers([reloaded], offers)
    assert reloaded.content == polled.content == initial
    assert "Your Codex subscription isn't logged in." in polled.content and 'in the model menu' in polled.content
    if all(model == 'codex-subscription-image' for model in models):
        assert 'on your subscription' in polled.content and 'charged when' not in polled.content
    elif any(model == 'codex-subscription-image' for model in models):
        assert 'on your subscription' in polled.content and 'charged when' in polled.content
    else:
        assert 'charged when they land' in polled.content
