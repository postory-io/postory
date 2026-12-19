"""An image prompt in the language of its post, the user's own prompt sent as is, and the
text the image model got kept.

Prod: a Ukrainian message for an English account's post drew Ukrainian words
into its image, as the planner wrote the prompt "in the user's language". The language is
now picked from structured facts (``image_language``), a prompt whose post came out in
another language is rewritten at the draw (one model call, never for a verbatim prompt),
a verbatim prompt is a span of the user's message kept character for character, and the
row keeps the whole text sent (``sent_prompt``). No model is called: ``call_provider`` and
the LLM client are patched."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.agents.graph.pipeline import image_language
from app.agents.graph.pipeline.image_draw import draw_node, queue
from app.agents.graph.pipeline.image_offer_card import build_card
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from app.agents.graph.reply_language import TURN_LANGUAGE_KEY
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.agents.shared.turn_quotes import exact_span_this_turn
from app.agents.shared.turn_skills import ACTIVE_SKILLS_KEY, SKILLS_USED_LOG_KEY
from app.agents.tools.post_language import language_stamp
from app.models.image_generation import ImageGeneration
from app.services.images import generate
from app.services.images.models import PROMPT_MAX
from tests.factories import make_credit_purchase, make_user
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture import)

SID = "chat-t176"
PROMPT = "Generate an image with exactly this prompt, don't change it: A red fox  in fresh snow.\nCinematic light, 35mm."
OWN = "A red fox  in fresh snow.\nCinematic light, 35mm."


def _post(pid: str, text: str, language: str | None) -> dict:
    post = make_session_post(id=pid, post=text)
    post.update(language_stamp(text, language) if language else {})
    return post


# ─── the language a prompt is written in ───────────────────────────────────────
def test_the_posts_own_language_wins_then_the_sessions_then_the_chats_then_the_account_then_uk_ru():
    account = {"social_connection_id": "c1", "_social_connection_data": {"posting_language": "English"}}
    german = _post("p1", "Guten Morgen", "German")
    assert image_language.image_language({**account, "language": [{"name": "Spanish"}]}, german) == "German"
    assert image_language.image_language({**account, "language": [{"name": "Spanish"}]}) == "Spanish"
    assert image_language.image_language({**account, "_chat_output_language": "French"}) == "French"
    # The shape: a Ukrainian command, an English account → English.
    assert image_language.image_language({**account, TURN_LANGUAGE_KEY: "Ukrainian"}) == "English"
    assert image_language.image_language({TURN_LANGUAGE_KEY: "uk"}) == "Ukrainian"
    assert image_language.image_language({}) == "English"
    # A post whose text changed since it was stamped has no known language: the next fact decides.
    edited = {**german, "post": "Guten Abend"}
    assert image_language.image_language({}, edited) == "English"


def test_the_planners_line_is_kept_for_the_cards():
    state: dict = {}
    assert image_language.prompt_language_line(state, _post("p1", "Hola", "Spanish")) == "Image prompt language: Spanish.\n\n"
    assert image_language.planned_language(state) == "Spanish"


# ─── the user's own prompt ─────────────────────────────────────────────────────
def test_a_verbatim_copy_is_taken_as_the_users_own_span():
    state = {"_turn_sent_message": PROMPT, "_turn_message": PROMPT}
    # The model joined the line break and dropped the double space: the span is the user's, as sent.
    assert exact_span_this_turn(state, "A red fox in fresh snow. Cinematic light, 35mm.") == OWN
    assert exact_span_this_turn(state, f"“{OWN}”") == OWN
    assert exact_span_this_turn(state, "A red fox in fresh snow at night.") is None  # not their words
    assert exact_span_this_turn(state, "") is None
    assert exact_span_this_turn({"_turn_message": "draw a cat"}, "A red fox") is None


def test_a_verbatim_card_keeps_every_character_and_the_rest_are_tidied():
    card = build_card(OWN, None, verbatim=True, prompt_language="English")
    assert card["prompt"] == OWN and card["verbatim"] is True and card["prompt_language"] is None
    long = "word " * 600
    assert len(build_card(long, None, verbatim=True)["prompt"]) == PROMPT_MAX
    planned = build_card("A red fox \n in snow", None, prompt_language="English")
    assert planned["prompt"] == "A red fox in snow" and planned["verbatim"] is False
    assert planned["prompt_language"] == "English"


# ─── the draw-time rewrite ─────────────────────────────────────────────────────
def _boom():
    raise AssertionError("no model call when the languages match")


def test_a_prompt_is_rewritten_only_when_its_post_came_out_in_another_language(monkeypatch):
    state = {"posts": [], "_pending_post:p1": _post("p1", "Black Friday: no discount", "English")}
    planned = build_card("Котик з цінником -0%", state["_pending_post:p1"], prompt_language="Ukrainian")
    same = build_card("A cat with a -0% tag", state["_pending_post:p1"], prompt_language="english")
    own = build_card("Котик з цінником", state["_pending_post:p1"], verbatim=True)
    unknown = build_card("Котик", make_session_post(id="p2", post="x"), prompt_language="Ukrainian")
    assert image_language.rewrite_language(state, planned) == "English"
    assert image_language.rewrite_language(state, same) is None
    assert image_language.rewrite_language(state, own) is None
    assert image_language.rewrite_language(state, unknown) is None
    # This turn rewrote the post: its stamp is for the old text.
    assert image_language.rewrite_language({**state, "_pending_update:p1": {"content": "y"}}, planned) is None

    monkeypatch.setattr("app.services.llm.get_llm_client", _boom)
    assert asyncio.run(image_language.rewrite_cards(state, [same, own])) == [same, own]

    class Client:
        calls = 0

        async def complete(self, prompt, **kw):
            Client.calls += 1
            assert "English" in prompt and "-0%" in prompt
            return {"prompt": "A cat holding a  -0% price tag", "alt": ""}

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Client())
    out = asyncio.run(image_language.rewrite_cards(state, [planned, same]))
    assert Client.calls == 1
    assert out[0]["prompt"] == "A cat holding a -0% price tag" and out[0]["prompt_language"] == "English"
    assert out[1] is same


def test_a_failed_rewrite_draws_the_planned_prompt(monkeypatch):
    state = {"posts": [], "_pending_post:p1": _post("p1", "Hello", "English")}
    planned = build_card("Котик", state["_pending_post:p1"], prompt_language="Ukrainian")

    class Down:
        async def complete(self, prompt, **kw):
            raise RuntimeError("provider down")

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Down())
    assert asyncio.run(image_language.rewrite_cards(state, [planned])) == [planned]


# ─── what the image model got ──────────────────────────────────────────────────
@pytest.fixture()
def provider(monkeypatch):
    seen: list[str] = []

    def fake(prompt, model, aspect, **kw):
        seen.append(prompt)
        return generate.ProviderImage(data=encoded("PNG", (64, 80)), cost_usd=Decimal("0.0391"))

    monkeypatch.setattr(generate, "call_provider", fake)
    return seen


@pytest.fixture()
def _serial(monkeypatch):
    import threading

    from app.services.images import chat_turn

    lock, run = threading.Lock(), chat_turn.run

    def serial(*args, **kwargs):
        with lock:
            return run(*args, **kwargs)

    monkeypatch.setattr(chat_turn, "run", serial)


SKILL = {"id": "00000000-0000-0000-0000-0000000000a1", "slug": "quote-card", "name": "Quote card", "kind": "image",
         "instructions": "Put the post's key line on the picture as a quote.", "auto": False}


def _draw(db, card_of):
    user = make_user(db)
    make_credit_purchase(db, user, credits=500)
    written = _post("new1", "Tea at dawn", "English")
    state = {"_user_id": str(user.id), "_session_id": SID, "posts": [], "_turn_message": PROMPT,
             "_turn_sent_message": PROMPT, "_turn_tail": "", ACTIVE_SKILLS_KEY: [SKILL],
             "_pending_post:new1": written, PENDING_CREATED_KEY: {"post_ids": ["new1"], "count": 1}}
    queue(state, [card_of(written, state)])

    async def go():
        return [event async for event in draw_node(FakeCtx(state=state), {"created": 1})]

    asyncio.run(go())
    db.expire_all()
    [row] = db.query(ImageGeneration).filter(ImageGeneration.user_id == user.id).all()
    [card] = [c for entry in state.get(ACTION_CARDS_LOG_KEY) or [] for c in entry["cards"]]
    return state, row, card


@pytest.mark.db
def test_a_verbatim_prompt_goes_out_alone_and_no_skill_is_named(db, provider, store, _serial):
    state, row, card = _draw(db, lambda post, st: build_card(OWN, post, state=st, verbatim=True))
    assert row.prompt == OWN and row.sent_prompt is None
    assert provider == [OWN]  # the text before the fixed template: the user's prompt alone
    assert card["sent_prompt"] == OWN and card["verbatim"] is True
    assert not state.get(SKILLS_USED_LOG_KEY)


@pytest.mark.db
def test_a_planned_prompt_keeps_the_skills_and_post_words_it_was_sent_with(db, provider, store, _serial):
    state, row, card = _draw(db, lambda post, st: build_card("A teapot at dawn", post, state=st,
                                                             prompt_language="English"))
    assert row.prompt == "A teapot at dawn"
    assert row.sent_prompt.startswith("A teapot at dawn\n\nFollow these style instructions")
    assert "Quote card" in row.sent_prompt and "Tea at dawn" in row.sent_prompt
    assert card["sent_prompt"] == row.sent_prompt and card["verbatim"] is False
    assert any(s["slug"] == "quote-card" for e in state[SKILLS_USED_LOG_KEY] for s in e["skills"])
