"""Images the user asked for, drawn in the turn (chat-image-generation-execution.md →):
the IMAGE branch draws every planned image (at most 4) with the user's
image settings unless the words name others; a create's and an edit's image is queued and drawn
by their draw step after the posts are written, on the post just written too; the balance is
checked per image — a short one is an ``image`` card with ``credit_limit``, nothing charged; a
stopped turn's draws get their cards from the rescue.

The planner's output is given; ``generate.call_provider`` is patched and R2 is a dict: no
network, no model."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.agents.graph.pipeline.image_draw import DRAW_SLOT, draw_node, queue
from app.agents.graph.pipeline.image_offer_card import build_card
from app.agents.graph.pipeline.image_planner import image_offers_node
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from app.agents.tools.post_order import place_pending_posts
from app.agents.shared.constants import (
    ACTION_CARDS_LOG_KEY, TURN_DRAW_QUEUE_KEY, TURN_DRAWS_KEY, TURN_IMAGE_DEFAULTS_KEY,
)
from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.schemas.session import ActionCard
from app.services.chat_attachments import registry
from app.services.images.models import DEFAULT_MODEL, IMAGE_MODELS
from tests.factories import make_credit_purchase, make_user
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.unit.agents.test_image_run import provider  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

SID = "chat-draw-1"
GROK = IMAGE_MODELS["x-ai/grok-imagine-image-2.0"]
GPT = IMAGE_MODELS["openai/gpt-image-2.6-flare"]


@pytest.fixture(autouse=True)
def _one_at_a_time(monkeypatch):
    """The test DB is one connection: the draws that run at once on worker threads take turns here."""
    import threading

    from app.services.images import chat_turn

    lock, run = threading.Lock(), chat_turn.run

    def serial(*args, **kwargs):
        with lock:
            return run(*args, **kwargs)

    monkeypatch.setattr(chat_turn, "run", serial)


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    # As the real one for English: the slots filled, any keyword taken (model_written). A module
    # first imported while this is patched keeps it (``from … import localize_reply``) for later test files.
    async def same(state, text, verbatim=None, **_):
        for key, value in (verbatim or {}).items():
            text = text.replace(key, value)
        return text

    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", same)


def _state(user, posts=(), *, defaults=None, **extra) -> dict:
    return {"_user_id": str(user.id), "_session_id": SID, "posts": list(posts), "_turn_message": "x",
            "_turn_tail": "", TURN_IMAGE_DEFAULTS_KEY: defaults, **extra}


def _image_turn(state, plan) -> list:
    async def go():
        return [event async for event in image_offers_node(FakeCtx(state=state), plan)]

    return asyncio.run(go())


def _draw_step(state, summary) -> list:
    async def go():
        return [event async for event in draw_node(FakeCtx(state=state), summary)]

    return asyncio.run(go())


def _text(event) -> str:
    message = event.message
    return message if isinstance(message, str) else message.parts[0].text


def _rows(db, user) -> list[ImageGeneration]:
    db.expire_all()
    return db.query(ImageGeneration).filter(ImageGeneration.user_id == user.id).order_by(ImageGeneration.created_at).all()


def _user(db, credits=500):
    user = make_user(db)
    if credits:
        make_credit_purchase(db, user, credits=credits)
    return user


def _cards(state) -> list[dict]:
    return [card for entry in state.get(ACTION_CARDS_LOG_KEY) or [] for card in entry["cards"]]


def test_the_image_branch_draws_each_image_with_the_users_settings(db, provider, store):
    user = _user(db)
    state = _state(user, [make_session_post(id="p1")], defaults={"model": GROK.id, "aspect": "16:9", "target": None})

    events = _image_turn(state, {"images": [{"prompt": "A lighthouse at dawn"}, {"prompt": "A harbour at dusk"}]})

    rows = _rows(db, user)
    assert [(r.model, r.aspect, r.status) for r in rows] == [(GROK.id, "16:9", "succeeded")] * 2
    assert _text(events[0]) == "[progress:draw_image_16x9]"  # its shape, for the placeholder
    cards = _cards(state)
    for card in cards:
        ActionCard.model_validate(card)
    assert [c["kind"] for c in cards] == ["image", "image"]
    assert all(c["placed"]["session_post_id"] == "p1" for c in cards)  # the only post: the usual rule
    assert _text(events[-1]) == "Here are your images — photos 1 and 2, added to post 1."
    assert sorted(d["generation_id"] for d in state[TURN_DRAWS_KEY]) == sorted(str(r.id) for r in rows)  # one created_at
    assert state["_noop"] is True  # the image ledger charges the images


def test_the_words_win_over_the_settings(db, provider, store):
    user = _user(db)
    state = _state(user, [make_session_post(id="p1"), make_session_post(id="p2")],
                   defaults={"model": GROK.id, "aspect": "16:9", "target": {"kind": "chat", "post_id": None}})

    _image_turn(state, {"images": [
        {"prompt": "A lighthouse", "target": "post", "target_post": 2, "place_named": True,
         "model": "gpt_image", "aspect": "4:5"},
        {"prompt": "A harbour", "target": "post", "target_post": 2},  # no place named: the settings' chat
    ]})

    # By prompt, not created_at: both rows are made in one transaction, where now() is one instant (open CI 12-19).
    by_prompt = {row.prompt: row for row in _rows(db, user)}
    assert len(by_prompt) == 2
    first = next(row for p, row in by_prompt.items() if "lighthouse" in p)
    second = next(row for p, row in by_prompt.items() if "harbour" in p)
    assert (first.model, first.aspect) == (GPT.id, "4:5")
    assert (second.model, second.aspect) == (GROK.id, "16:9")
    named, chat = _cards(state)
    assert named["placed"]["session_post_id"] == "p2"
    assert chat["placed"] is None and chat["reason_code"] == "no_target"


def test_the_photo_sent_with_the_message_is_the_base(db, provider, store, monkeypatch):
    user = _user(db)
    photo_id = uuid.uuid4()
    db.add(ChatAttachment(
        id=photo_id, user_id=user.id, r2_key=f"{user.id}/chat/{photo_id}.jpg", incoming_key="i",
        public_url="http://media/p.jpg", mime_type="image/jpeg", file_size=10, width=40, height=30,
        status="uploaded", session_id=SID,
    ))
    db.commit()
    base = encoded("JPEG", (40, 30))
    store["objects"][f"{user.id}/chat/{photo_id}.jpg"] = len(base)
    monkeypatch.setattr("app.services.r2_storage.read_range", lambda key, start, length, bucket=None: base[start:start + length])
    state = _state(user, **{
        registry.REGISTRY_KEY: [{"n": 1, "id": str(photo_id), "url": "http://media/p.jpg", "w": 40, "h": 30}],
        registry.TURN_META_KEY: {"photos": [str(photo_id)]},
    })

    _image_turn(state, {"images": [{"prompt": "Make it warmer"}]})

    [row] = _rows(db, user)
    assert row.references == [{"kind": "chat_photo", "id": str(photo_id)}]
    assert row.aspect == "4:3" and row.price_credits == IMAGE_MODELS[DEFAULT_MODEL].price_credits_for(1)


@pytest.mark.parametrize("plan, line", [
    ({"images": [], "error_code": "no_subject"}, "Tell me what the picture should show, and I'll make it."),
    ({"images": [{"prompt": "Make it brighter", "photos": [7], "needs_base": True}]},
     "There is no photo 7 in this chat (deleted, or never sent), so it isn't used. So there's nothing to start "
     "from: send the photo again, or describe the whole picture."),
])
def test_nothing_to_draw_says_what_is_missing(db, provider, store, plan, line):
    user = _user(db)
    state = _state(user)

    [event] = _image_turn(state, plan)

    assert _text(event) == line
    assert _rows(db, user) == [] and provider["calls"] == 0 and ACTION_CARDS_LOG_KEY not in state


def test_a_create_draws_its_image_on_the_post_it_just_wrote(db, provider, store):
    user = _user(db)
    written = make_session_post(id="new1", post="Tea at dawn")
    state = _state(user, defaults={"model": GROK.id, "aspect": "4:5", "target": {"kind": "chat", "post_id": None}},
                   **{"_pending_post:new1": written, PENDING_CREATED_KEY: {"post_ids": ["new1"], "count": 1}})
    queue(state, [build_card("A teapot at dawn", written, state=state)])

    events = _draw_step(state, {"created": 1, "notes": ["Kept it short."]})

    [row] = _rows(db, user)
    assert (row.model, row.aspect, row.status) == (GROK.id, "4:5", "succeeded")
    [card] = _cards(state)
    assert card["placed"]["session_post_id"] == "new1" and card["placed"]["number"] == 1
    assert state["_pending_post:new1"]["db_post_id"]  # the shadow the image went on, kept for the merge
    assert state["_pending_post:new1"]["media_rev"] == 1
    assert events[-1].output["notes"] == ["Kept it short.", "Here's your image — photo 1. Added it to post 1."]
    assert state[TURN_DRAW_QUEUE_KEY] is None


def test_a_create_with_an_image_lists_its_post_once(db, provider, store):
    """The image's placement appended the post it went on to the board while it
    was still staged, and the runner's merge added the staged one too — "Posts 02", one id twice."""
    user = _user(db)
    kept = make_session_post(id="old1", post="An older post")
    written = make_session_post(id="new1", post="Tea at dawn")
    state = _state(user, [kept], defaults={"model": GROK.id, "aspect": "4:5", "target": {"kind": "chat", "post_id": None}},
                   **{"_pending_post:new1": written, PENDING_CREATED_KEY: {"post_ids": ["new1"], "count": 1}})
    queue(state, [build_card("A teapot at dawn", written, state=state)])

    _draw_step(state, {"created": 1})

    assert [p["id"] for p in state["posts"]] == ["old1"]  # staged, merged after the run
    merged = place_pending_posts(state["posts"], [state["_pending_post:new1"]])
    assert [p["id"] for p in merged] == ["old1", "new1"]
    assert merged[1]["db_post_id"] and merged[1]["media_rev"] == 1


def test_the_merge_never_lists_one_id_twice():
    """A pending post whose id is on the board already takes that place."""
    board = [{"id": "a", "post": "A"}, {"id": "b", "post": "stale"}]
    merged = place_pending_posts(board, [{"id": "b", "post": "fresh"}, {"id": "c", "post": "C"}])
    assert [(p["id"], p["post"]) for p in merged] == [("a", "A"), ("b", "fresh"), ("c", "C")]


def test_an_image_only_edit_puts_what_came_of_it_in_its_answer(db, provider, store):
    user = _user(db)
    post = make_session_post(id="p1")
    state = _state(user, [post])
    queue(state, [build_card("A sunset", post, state=state)])

    events = _draw_step(state, {"updated": 0, "created": 0, "failed": 0, "error": f"{DRAW_SLOT} Nothing else to do."})

    assert events[-1].output["error"] == "Here's your image — photo 1. Added it to post 1. Nothing else to do."


def test_nothing_queued_passes_the_summary_on(db):
    state = {"posts": []}
    [event] = _draw_step(state, {"created": 1})
    assert event.output == {"created": 1}


def test_a_drawn_card_asks_for_the_users_tier(db, provider, store):
    from app.agents.graph.pipeline.image_draw import request

    user = _user(db)
    state = _state(user, [make_session_post(id="p1")], defaults={"model": DEFAULT_MODEL, "resolution": "2K"})
    card = build_card("A lighthouse", state["posts"][0], state=state)
    asked, refused = asyncio.run(request(state, [card]))
    assert len(asked) == 1 and refused == []
    [row] = _rows(db, user)
    assert (row.resolution, row.price_credits) == ("2K", IMAGE_MODELS[DEFAULT_MODEL].price_credits_for(0, "2K"))


def test_a_stopped_turns_draws_get_their_cards(db, provider, store):
    from app.agents.graph.pipeline.image_draw import request
    from app.services.agent_run_rescue import _rescue_draws

    user = _user(db)
    state = _state(user, [make_session_post(id="p1")])
    asked, _refused = asyncio.run(request(state, [build_card("A lighthouse", state["posts"][0], state=state)]))
    assert len(asked) == 1 and _cards(state) == []

    delta: dict = {}
    closing = {"reason": "cancelled", "failure": None, "language": "en", "counts": {}}
    message = asyncio.run(_rescue_draws(user.id, state, delta, closing))

    [row] = _rows(db, user)
    assert (row.status, row.error_code) == ("failed", "cancelled")  # never drawn: closed, nothing charged
    [card] = [c for entry in delta[ACTION_CARDS_LOG_KEY] for c in entry["cards"]]
    assert card["generation"]["id"] == str(row.id) and card["closing"] == closing  # the GET words it anew
    assert message == "Stopped. The image couldn't be made: it was stopped."
    # Logged once: a second rescue owes none.
    assert asyncio.run(_rescue_draws(user.id, {**state, **delta}, {}, closing)) is None


def test_several_images_still_drawing_at_a_stop_are_said_once():
    from app.agents.graph.pipeline.image_draw import rescue_lines

    drawing = {"generation": {"status": "running"}}
    stopped = {"generation": {"status": "failed", "error_code": "cancelled"}}
    assert rescue_lines([dict(drawing), stopped, dict(drawing), {"generation": {"status": "queued"}}]) == [
        "The image couldn't be made: it was stopped.",
        "3 images already drawing will finish and are charged when they land — they will show up in this chat and your media library."]
    lost = {"generation": {"status": "failed", "error_code": "timeout"}}
    assert rescue_lines([lost, dict(lost), dict(lost)]) == [
        "3 images couldn't be made: it took too long."]
    assert rescue_lines([drawing]) == [
        "The image already drawing will finish and is charged when it lands — it will show up in this chat and your media library."]


def test_images_to_one_place_are_said_once():
    from app.agents.graph.pipeline.image_draw import grouped_lines

    def made(n, number=None, **placed):
        return {"generation": {"status": "succeeded"}, "photo_n": n, "reason_code": None if number else "no_target",
                "placed": {"number": number, **placed} if number else None}

    drawn = [(made(3, 1), "a"), (made(4, 1), "b"), (made(5, 2), "c"), (made(6, 1), "d"),
             (made(7), "e"), (made(8), "f"), (made(9, 1, replaced_media_id="m"), "g"), (None, "refused")]
    assert grouped_lines(drawn) == [
        "Here are your images — photos 3, 4 and 6, added to post 1.", "c",
        "Here are your images — photos 7 and 8, in this chat and your media library.", "g", "refused",
    ]
    refused = {"generation": None, "reason_code": "credit_limit", "photo_n": None}
    assert grouped_lines([(made(3, 1), "a"), (refused, "x"), (dict(refused), "x")]) == [
        "a", "Couldn't draw 2 of the images — see below."]


def test_images_for_different_posts_go_on_their_own_lines():
    from app.agents.graph.pipeline.image_draw import DRAW_SLOT, _with_lines

    lines = ["Here's your image — photo 1. Added it to post 1.", "Here's your image — photo 2. Added it to post 2."]
    assert _with_lines({"notes": ["Wrote it.", f"{DRAW_SLOT}  More."]}, lines)["notes"] == [
        "Wrote it.", f"{lines[0]}\n\n{lines[1]} More."]
    assert _with_lines({"notes": ["Wrote it."]}, lines)["notes"] == ["Wrote it.", *lines]
    assert _with_lines({"error": DRAW_SLOT}, lines)["error"] == "\n\n".join(lines)


def _element(db, user, slug, *, text="", category="brand"):
    from app.models.element import Element
    from tests.unit.mcp._media_support import make_asset

    asset = make_asset(db, user, width=100, height=100)
    db.add(Element(user_id=user.id, name="Postory logo", slug=slug, text=text, category=category,
                   asset_ids=[str(asset.id)]))
    db.commit()
    return asset


@pytest.fixture()
def element_photo(db, monkeypatch):
    """An element's library file becomes a chat photo with no storage read."""
    from app.services.chat_attachments import library

    def copy(session, user, asset_id, audio=False):
        row = ChatAttachment(
            id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/chat/{asset_id}.jpg", incoming_key="i",
            public_url="http://media/logo.jpg", mime_type="image/jpeg", file_size=10, width=100, height=100,
            status="uploaded", source_asset_id=asset_id)
        session.add(row)
        session.commit()
        return row

    monkeypatch.setattr(library, "from_library", copy)
    monkeypatch.setattr("app.services.r2_storage.read_range", lambda key, start, length, bucket=None: encoded(
        "JPEG", (100, 100))[start:start + length])


def test_an_element_the_agent_names_in_its_prompt_is_drawn_from_its_file(db, provider, store, element_photo):
    """Its @slug went to the image model as text, which lettered "@postory" on the picture."""
    user = _user(db)
    asset = _element(db, user, "postory-logo")
    state = _state(user)

    _image_turn(state, {"images": [{"prompt": "The @postory-logo beside the TikTok logo"}]})

    [row] = _rows(db, user)
    photo = db.query(ChatAttachment).filter(ChatAttachment.source_asset_id == asset.id).one()
    assert row.references == [{"kind": "chat_photo", "id": str(photo.id)}]
    assert "@postory-logo" not in row.prompt and "Postory logo (reference image 1" in row.prompt
    assert str(photo.id) in {str(e["id"]) for e in state[registry.REGISTRY_KEY]}


def test_a_long_saved_text_never_stops_the_picture(db, provider, store, element_photo):
    user = _user(db)
    _element(db, user, "anna", text="a" * 1990, category="character")

    _image_turn(_state(user), {"images": [{"prompt": "@anna drinks coffee by the window"}]})

    [row] = _rows(db, user)
    assert len(row.references) == 1 and row.prompt.endswith("drinks coffee by the window") and "aaa" not in row.prompt


def test_more_element_images_than_a_picture_takes_is_told_to_the_agent():
    from app.agents.graph.agent_v2.actions import ImageAction
    from app.agents.graph.agent_v2.elements_index import ELEMENTS_KEY
    from app.agents.graph.agent_v2.validate import check_image

    state = {ELEMENTS_KEY: [{"slug": "a", "category": "prop", "images": 2, "photos": [1]},
                            {"slug": "b", "category": "prop", "images": 2, "photos": []}],
             registry.REGISTRY_KEY: [{"n": 1, "id": str(uuid.uuid4()), "url": "u"}]}

    def codes(prompt, photos=()):
        return [e["code"] for e in check_image(state, 1, ImageAction(kind="image", prompt=prompt, from_photos=list(photos)), [])]

    assert codes("@a with @b") == ["too_many_images"]
    assert codes("@a on a desk", [1]) == []
