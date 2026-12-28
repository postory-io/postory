"""The model, post type and image settings a message's words name hold for the action that asks for
them, over the buttons, and for nothing else."""

from __future__ import annotations

import json

import pytest

from app.agents import model_config
from app.agents.action_settings import ACTION_SETTINGS_KEY, action_image, action_model_slug, set_action_settings
from app.agents.graph.agent_v2 import executor
from app.agents.graph.agent_v2.actions import Batch, CreateAction, EditAction, ImageAction, ThreadAction
from app.agents.graph.agent_v2.adapters import post_plan, prepare_create, run_create
from app.agents.graph.agent_v2.named_settings import (
    set_for_create, set_for_edit, set_for_image, set_for_thread, settings_block,
)
from app.agents.graph.agent_v2.prompt import creator_block
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.pipeline.create_place import image_cards
from app.agents.graph.pipeline.dispatch import _resolve_writer_slug, _session_model_slug
from app.agents.graph.pipeline.edits import _named_writer_slugs
from app.agents.graph.pipeline.image_offer_card import chosen_defaults, undrawn_tier_line
from app.agents.graph.pipeline.image_planner import ImagePlan, offer_cards
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY, TURN_RECORD_KEY
from app.agents.slug_compat import picked_model_slug, session_model_slug
from app.services.images import models as image_models
from app.services.post_formats import chat_format, resolve_format, stored_format
from app.services.sessions.turn_skills import ACTIVE_SKILLS_KEY
from app.services.studio_placement import MCP_RUN_KEY
from tests.support.fakes.graph import FakeCtx
from app.edition_text import sold

pytestmark = pytest.mark.unit

ROWS = {
    "sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5-6", "name": "Claude Sonnet 5.6"},
    "grok": {"provider": "openrouter", "api_name": "x-ai/grok-4.7", "name": "Grok 4.7"},
    "opus": {"provider": "anthropic", "api_name": "claude-opus-5-6", "name": "Claude Opus 5.6"},
}
NANO, GPT, SEEDREAM = (image_models.IMAGE_MODELS[i] for i in (
    next(k for k, m in image_models.IMAGE_MODELS.items() if m.label.startswith(name))
    for name in ("Nano", "GPT", "Seedream")))


@pytest.fixture(autouse=True)
def rows(monkeypatch):
    monkeypatch.setattr(model_config, "_model_configs", {k: dict(v) for k, v in ROWS.items()})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _errors(message: str, *actions: dict, **state) -> list[dict]:
    batch = Batch.model_validate({"actions": list(actions)})
    return check_batch({"posts": [], "_turn_message": message, **state}, batch.actions, [])


def _codes(message: str, *actions: dict, **state) -> list[tuple]:
    return [(e["action"], e["field"], e["code"]) for e in _errors(message, *actions, **state)]


def _create(**fields) -> dict:
    return {"kind": "create", "brief": "a post about coffee", **fields}


def _draw(**fields) -> dict:
    return {"kind": "image", "prompt": "A cat.", "quote": "draw a cat", **fields}


# ─── the writer's model ──────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("named, slug", [("grok", "grok"), ("Grok 4.7", "grok"), ("claude  opus 5.6", "opus")])
def test_a_named_model_is_its_enabled_row(named, slug):
    batch = Batch.model_validate({"actions": [_create(model=named, model_quote="Using Grok")]})
    state = {"posts": [], "_turn_message": "using grok, write a post about coffee"}
    assert check_batch(state, batch.actions, []) == []
    assert batch.actions[0].model == slug


@pytest.mark.parametrize("named", ["Grok 3", "grok-4-5", "kimi-k", "Gemini", "Claude"])
@pytest.mark.parametrize("kind", ["create", "edit"])
def test_another_version_or_a_disabled_model_is_refused_with_the_list(named, kind):
    action = _create(model=named, model_quote="with it") if kind == "create" else {
        "kind": "edit", "targets": ["1"], "instruction": "shorter", "model": named, "model_quote": "with it"}
    [error] = _errors("write it with it", action, posts=[{"id": "a", "post": "Hi."}])
    assert (error["field"], error["code"]) == ("model", "unknown_model")
    assert error["available"] == ["Claude Sonnet 5.6", "Grok 4.7", "Claude Opus 5.6"]


def test_rows_that_could_not_be_read_name_no_model(monkeypatch):
    monkeypatch.setattr(model_config, "model_configs_snapshot", lambda: None)
    assert _codes("using grok write", _create(model="grok", model_quote="using grok")) == [(1, "model", "unknown_model")]


def test_a_choice_needs_no_proof_of_its_words():
    """("a Seedance 2.0 prompt, 10 seconds", then "now generate the video") and 12-13."""
    pill = {"_turn_video_defaults": {"model": "bytedance/seedance-2.6", "duration_s": 5}}
    video = {"kind": "video", "prompt": "He runs.", "model": "seedance-2.0-fast", "seconds": 10, "start_now": True}
    assert _codes("now generate the video", video, **pill) == []
    assert _codes("yes", _create(model="grok")) == []


def test_a_videos_length_quoted_from_the_end_of_a_long_earlier_message_passes():
    """Two parts of a video prompt (7,150 characters) closing with "…",
    then "…": the length quote stood past the
    2,000th character, was refused, and the user was asked to confirm 10 seconds instead of getting the card."""
    from app.agents.shared.turn_quotes import remember_chat_messages

    paste = "[GOAL]\nCreate a 10-second cinematic scene. " + "Maria sits on the sofa. " * 300 + \
        "\n\nствори першу частину відео, там буде 2 відео по 10 сек юзай ту модель яка вибрана"
    earlier: dict = {}
    remember_chat_messages(earlier, [paste])
    video = {"kind": "video", "prompt": "She presses Add.", "quote": "роби другу частину", "seconds": 10,
             "seconds_quote": "2 відео по 10 сек"}
    assert _codes("роби другу частину", video, **earlier) == []


def test_the_key_comes_first_for_the_writer_and_the_chats_own_stays():
    state = {"models": {"slug": "sonnet", "picked": True}, "_turn_message": "using grok, coffee"}
    action = CreateAction.model_validate(_create(model="grok", model_quote="using grok"))
    prepare_create(state, action)
    assert _session_model_slug(state) == picked_model_slug(state) == _resolve_writer_slug(state) == "grok"
    assert session_model_slug(state) == "sonnet" and state["models"] == {"slug": "sonnet", "picked": True}
    set_for_edit(state, EditAction.model_validate({"kind": "edit", "targets": ["1"], "instruction": "x", "model": "opus"}))
    assert _named_writer_slugs(state, {"model": "sonnet"})[0] == "opus"
    executor.start_action(state, 2, {})
    assert _session_model_slug(state) == "sonnet"
    set_action_settings(state, model="grok")
    executor.end_switches(state)
    assert action_model_slug(state) is None


def test_no_model_is_set_where_no_writer_writes():
    state: dict = {"_turn_message": "fix my text using grok"}
    set_for_create(state, CreateAction.model_validate(_create(source="format", my_text="x", model="grok")))
    assert action_model_slug(state) is None
    for fields in ({"mode": "format"}, {"mode": "replace", "instruction": "New."}, {"instruction": ""}):
        set_for_edit(state, EditAction.model_validate({"kind": "edit", "targets": ["1"], "model": "grok", **fields}))
        assert action_model_slug(state) is None


def test_a_threads_parts_take_a_model_only_when_the_writer_rewords_them():
    posts = [{"id": "a", "post": "One.\n\nTwo.", "parts": ["One.", "Two."], "is_thread": True}]
    reword = {"kind": "thread", "target": "1", "rewrite": True, "model": "grok", "model_quote": "with grok",
              "ops": [{"op": "edit", "part": 2}]}
    assert _codes("reword part 2 with grok", reword, posts=posts) == []
    state: dict = {"_turn_message": "reword part 2 with grok"}
    set_for_thread(state, ThreadAction.model_validate(reword))
    assert action_model_slug(state) == "grok"
    own = {**reword, "ops": [{"op": "edit", "part": 2, "text": "Two, again."}]}
    assert (1, "model", "parts_by_agent") in _codes("reword part 2 with grok", own, posts=posts)
    set_for_thread(state, ThreadAction.model_validate(own))
    assert action_model_slug(state) is None


async def test_a_model_switched_off_since_the_check_writes_nothing(monkeypatch):
    async def same(_state, text, *a, **k):
        return text

    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", same)
    monkeypatch.delitem(model_config._model_configs, "grok")
    state = {"posts": [], "_turn_message": "using grok"}
    [result] = [r async for r in run_create(FakeCtx(state), CreateAction.model_validate(_create(model="grok")))]
    assert not result.ok and result.noop and "Available: Claude Sonnet 5.6, Claude Opus 5.6." in result.text


async def test_two_creates_with_two_models_are_each_stamped_right(monkeypatch):
    from tests.support.fakes.graph import stub_batch_guard_embeddings
    from tests.unit.agents.test_agent_v2_apply import _batch_state

    async def no_line(_state):
        return ""

    stub_batch_guard_embeddings(monkeypatch)
    monkeypatch.setattr("app.agents.graph.pipeline.blocker_line.create_line", no_line)
    state = _batch_state(
        [_create(model="grok", model_quote="one with Grok"), _create(brief="a post about tea"),
         _create(brief="a post about juice", model="opus", model_quote="one with Opus")],
        mode={"name": "Auto", "slug": "auto"}, post_type=None, models={"slug": "sonnet", "picked": True},
        _turn_message="coffee, one with Grok; tea; juice, one with Opus")
    texts = iter(("Coffee first, then everything else.", "Green tea before noon keeps me sharp.",
                  "Oranges are the only honest breakfast."))
    ctx = FakeCtx(state, invocation_id="i1", run_node=lambda *a, **k: json.dumps({"text": next(texts), "parts": None}))
    [_ async for _ in executor.executor_node(ctx, None)]
    assert [p["model"] for p in sorted(state["posts"], key=lambda p: p["post"])] == ["grok", "sonnet", "opus"]
    assert len(ctx.run_calls) == 3
    assert state["models"] == {"slug": "sonnet", "picked": True} and not state.get(ACTION_SETTINGS_KEY)


def test_a_stop_mid_batch_leaves_the_chats_model_and_type():
    state = {"models": {"slug": "sonnet", "picked": True}, "post_type": {"slug": "thread"}, "posts": [],
             "_turn_message": "using grok, a one-liner"}
    prepare_create(state, CreateAction.model_validate(_create(model="grok", post_type="one_liner")))
    assert state["models"]["slug"] == "sonnet" and state["post_type"] == {"slug": "thread"}
    assert chat_format(state).slug == "one_liner" and stored_format(state).slug == "thread"


def test_the_requests_model_names_every_writer_that_wrote():
    from app.services.agent_runner import v2_answered_model

    writers = {"writer_grok": "openrouter/x-ai/grok-4.7", "writer_sonnet": "anthropic/claude-sonnet-5-6"}
    assert v2_answered_model(writers, None, "sonnet") == "grok, sonnet"


# ─── the post type ───────────────────────────────────────────────────────────────────────────────────
def test_a_post_type_is_one_of_the_cards_or_none():
    batch = Batch.model_validate({"actions": [_create(post_type="One-liner", post_type_quote="as a one-liner")]})
    assert check_batch({"posts": [], "_turn_message": "coffee as a one-liner"}, batch.actions, []) == []
    assert batch.actions[0].post_type == "one_liner"
    [error] = _errors("coffee as a haiku", _create(post_type="haiku", post_type_quote="as a haiku"))
    assert (error["code"], error["available"][-1]) == ("unknown_post_type", "none")


def _governing(message: str, card=None, **fields):
    """``(the card the writer follows, the card the chat reads)`` of a create."""
    state = {"posts": [], "archived_posts": [], "post_type": resolve_format(card).option() if card else None,
             "size": {"slug": "thread"}, "_turn_message": message}
    action = CreateAction.model_validate(_create(**fields))
    prepare_create(state, action)
    norm = normalize_plan(state, PostPlan.model_validate(post_plan(state, action)))
    return norm.post_format, getattr(chat_format(state), "slug", None)


def test_the_named_post_type_beats_the_chats_for_that_create():
    assert _governing("coffee as a one-liner", "thread", post_type="one_liner") == ("one_liner", "one_liner")
    assert _governing("coffee as a thread", "listicle", post_type="thread") == ("thread", "thread")
    # "no format" clears it for the action, never uncovering the older state key.
    assert _governing("coffee, no format", None, post_type="none") == ("", None)
    assert _governing("coffee", None) == ("thread", "thread")


def test_a_number_one_post_kept_words_and_a_carousel_still_decide_over_it():
    state = {"posts": [], "archived_posts": [], "post_type": None, "_turn_message": "a one-liner under 300 characters"}
    action = CreateAction.model_validate(_create(post_type="one_liner", char_limit=300,
                                                 char_limit_quote="under 300 characters"))
    prepare_create(state, action)
    norm = normalize_plan(state, PostPlan.model_validate(post_plan(state, action)))
    assert (norm.post_format, norm.char_limit) == ("one_liner", 300)
    assert _governing("coffee as a thread, one post", None, post_type="thread", single_post=True,
                      single_post_quote="one post")[0] == ""
    for fields in ({"source": "format", "my_text": "coffee"}, {"keep_wording": True, "keep_wording_quote": "coffee"},
                   {"slides": 3, "slides_quote": "coffee"}):
        state = {"_turn_message": "coffee", "posts": []}
        set_for_create(state, CreateAction.model_validate(_create(post_type="one_liner", **fields)))
        assert chat_format(state) is None


def test_the_creator_block_never_contradicts_a_named_type():
    state = {"post_type": resolve_format("thread").option()}
    assert "the creator's pick" in creator_block(state) and "their message names wins" in creator_block(state)


# ─── images ──────────────────────────────────────────────────────────────────────────────────────────
def _defaults(**fields) -> dict:
    return {TURN_IMAGE_DEFAULTS_KEY: {"model": None, "aspect": None, **fields}}


SQUARE = {"aspect": "1:1", "aspect_picked": True}


@pytest.mark.parametrize("message, by_skill, shape", [
    ("draw a cat, make it 4:5", False, "4:5"),   # their shape wins over the picked square
    ("draw a cat", True, "1:1"),                 # a skill's yields to it
])
def test_a_shape_in_words_beats_the_pick_a_skills_does_not(message, by_skill, shape):
    from app.agents.graph.agent_v2.calendar_adapters import image_plan

    state = {"posts": [], "_turn_message": message, **_defaults(**SQUARE)}
    action = ImageAction.model_validate(_draw(aspect="4:5", aspect_from_skill=by_skill))
    assert _codes(message, _draw(aspect="4:5", aspect_from_skill=by_skill)) == []
    set_for_image(state, action)
    [card], _ = offer_cards(state, ImagePlan.model_validate(image_plan(state, action, "")))
    assert card["aspect"] == shape
    # The same on a create's image.
    state = {"posts": [{"id": "a", "post": "Hi."}], "_turn_message": message, **_defaults(**SQUARE)}
    create = CreateAction.model_validate(_create(image={"prompts": ["A cat."], "aspect": "4:5", "aspect_from_skill": by_skill}))
    prepare_create(state, create)
    [card], _ = image_cards([{"id": "a", "post": "Hi."}], {"image_aspect": "4:5", "image_prompt": "A cat."}, state=state)
    assert card["aspect"] == shape


def test_an_unpicked_default_still_takes_a_skills_shape():
    state = {"posts": [], "_turn_message": "draw a cat", **_defaults(aspect="1:1", aspect_picked=False)}
    create = CreateAction.model_validate(_create(image={"prompts": ["A cat."], "aspect": "4:5", "quote": "draw a cat"}))
    prepare_create(state, create)
    [card], _ = image_cards([{"id": "a", "post": "Hi."}], {"image_aspect": "4:5", "image_prompt": "A cat."}, state=state)
    assert card["aspect"] == "4:5"


def test_a_tier_its_model_does_not_draw_is_said_never_swapped():
    state = {"posts": [], "_turn_message": "draw a cat in 4K by GPT Image", **_defaults()}
    set_for_image(state, ImageAction.model_validate(_draw(model="gpt_image", resolution="4K")))
    line = undrawn_tier_line(state)
    assert line == (f"I didn't make the image: {GPT.label} draws 1K only. {NANO.label} or FLUX 3.1 Image draw 4K: say "
                    "which one, or another size.")
    # The user's own pick is held to as well; with neither, the model that draws it is taken.
    state = {"_turn_message": "draw a cat in 4K", **_defaults(model=GPT.id)}
    set_for_image(state, ImageAction.model_validate(_draw(resolution="4K")))
    assert undrawn_tier_line(state)
    state = {"_turn_message": "draw a cat in 4K", **_defaults()}
    set_for_image(state, ImageAction.model_validate(_draw(resolution="4K")))
    assert undrawn_tier_line(state) == "" and chosen_defaults(state)["model"] == NANO.id


def test_a_carousel_takes_the_model_and_says_the_tier_it_keeps(monkeypatch):
    from app.agents.graph.pipeline import carousel, carousel_draw

    monkeypatch.setattr(carousel, "staged", lambda state, post_id: {"mode": "draw"})
    state = {"_turn_message": "a 3-slide carousel by GPT Image in 2K", **_defaults()}
    image = {"prompts": [], "model": "gpt_image", "resolution": "2K", "quote": "by GPT Image"}
    set_for_create(state, CreateAction.model_validate(_create(slides=3, image=image)))
    own = GPT.resolution_or_default(None).id
    assert carousel_draw._model(state) == GPT.id
    assert carousel_draw._card(state, {"id": "a", "post": "Hi."}, "A slide.", [], "4:5", GPT.id)["resolution"] == own
    assert carousel_draw.slide_tier_line(state, {"id": "a"}) == (
        f"Carousel slides are drawn at {GPT.label}'s own size ({own}), so 2K isn't used." if own != "2K" else "")
    # A tier alone moves no model.
    set_for_create(state, CreateAction.model_validate(_create(slides=3, image={"prompts": [], "resolution": "4K"})))
    assert "model" not in action_image(state)
    assert carousel_draw.slide_tier_line(state, {"id": "a"})


def test_an_image_models_choice_is_checked_and_apart_from_the_writers():
    [error] = _errors("draw a cat with Midjourney", _draw(model="Midjourney", model_quote="with Midjourney"))
    assert error["code"] == "unknown_image_model" and GPT.label in error["available"]
    state = {"posts": [], "_turn_message": "draw a cat with grok", "models": {"slug": "sonnet"}, **_defaults()}
    create = CreateAction.model_validate(_create(image={"prompts": ["A cat."], "quote": "draw a cat", "model": "grok"}))
    prepare_create(state, create)
    assert "grok" in action_image(state)["model"].casefold() and _session_model_slug(state) == "sonnet"


# ─── what the agent is told ──────────────────────────────────────────────────────────────────────────
def test_the_turns_list_holds_the_enabled_rows_and_an_ai_apps_turn_has_none():
    block = settings_block({"models": {"slug": "sonnet"}})
    assert "grok = Grok 4.7" in block and "this chat writes with sonnet" in block and "one_liner" in block
    assert f"gpt_image = {GPT.label} (1K)" in block
    mcp = {TURN_RECORD_KEY: {MCP_RUN_KEY: True}}
    assert settings_block(mcp) == ""
    # …and its words choose nothing: no check, no key.
    assert _codes("x", _create(model="Grok 3"), **mcp) == []
    state = {"_turn_message": "x", **mcp}
    prepare_create(state, CreateAction.model_validate(_create(model="grok", post_type="thread")))
    assert action_model_slug(state) is None and chat_format(state) is None


def test_a_held_subscription_image_whose_provider_is_off_is_said_never_a_bare_failure():
    """S1: a picked subscription image model whose provider is switched off made the chat answer "One step
    didn't work this time" with no reason; the turn now says why, draws nothing and charges nothing."""
    from app.services.llm.local_ai_contracts import SUBSCRIPTION_IMAGE_MODELS

    held = next(iter(SUBSCRIPTION_IMAGE_MODELS))
    state = {"posts": [], "_turn_message": "draw a cat", **_defaults(model=held)}
    set_for_image(state, ImageAction.model_validate(_draw()))
    line = undrawn_tier_line(state)
    assert line.startswith("I didn't make the image: Enable your Codex subscription in Settings > General")
    assert line.endswith(sold(""))  # nothing to say where nothing is sold


@pytest.mark.parametrize("words, drawn", [
    ("with Grok Imagine", "grok-subscription-image"),
    ("by Grok Imagine Image 2.0", "x-ai/grok-imagine-image-2.0"),
])
def test_a_familys_short_name_draws_on_the_users_own_plan_while_it_is_on(monkeypatch, words, drawn):
    """"with Grok Imagine" on a chat whose Grok subscription was on drew the paid Grok Imagine Image 2.0 and
    charged 6 credits; its own plan draws it free, the paid one only when named in full. Off: the paid one."""
    from app.agents.graph.agent_v2.named_settings import _own_plan
    from app.services.images.models import API_IMAGE_MODELS, SUBSCRIPTION_IMAGE_MODELS

    paid = "x-ai/grok-imagine-image-2.0"
    monkeypatch.setattr(image_models, "IMAGE_MODELS", {**API_IMAGE_MODELS})
    assert _own_plan(paid, words) == paid
    monkeypatch.setattr(image_models, "IMAGE_MODELS", {
        **API_IMAGE_MODELS, "grok-subscription-image": SUBSCRIPTION_IMAGE_MODELS["grok-subscription-image"]})
    assert _own_plan(paid, words) == drawn
    assert _own_plan(SEEDREAM.id, "with Seedream") == SEEDREAM.id


@pytest.mark.parametrize("quote, made", [("with Grok Imagine", "grok-subscription-video"),
                                         ("with Grok Imagine Lite", "x-ai/grok-imagine-video-1.5-lite"),
                                         ("a satellite video with Grok Imagine", "grok-subscription-video"),
                                         # The agent mostly leaves model_words empty: its key then stands.
                                         ("", "x-ai/grok-imagine-video-1.5-lite")])
def test_a_videos_short_name_makes_it_on_the_users_own_grok_plan(monkeypatch, quote, made):
    from app.agents.graph.agent_v2.named_settings import _own_video_plan
    from app.services.videos import models as video_models

    paid = "x-ai/grok-imagine-video-1.5-lite"
    monkeypatch.setattr(video_models, "VIDEO_MODELS", {paid: object()})
    assert _own_video_plan(paid, quote) == paid
    monkeypatch.setattr(video_models, "VIDEO_MODELS", {paid: object(), "grok-subscription-video": object()})
    assert _own_video_plan(paid, quote) == made


def test_the_agent_is_told_which_name_is_the_plans_video_model_only_while_the_plan_is_on(monkeypatch):
    from app.agents.graph.agent_v2.named_settings import _own_plan_videos
    from app.services.videos import models as video_models
    from app.services.videos.models import GENERATORS, SUBSCRIPTION_MODELS

    monkeypatch.setattr(video_models, "VIDEO_MODELS", {**GENERATORS})
    assert _own_plan_videos() == ""
    monkeypatch.setattr(video_models, "VIDEO_MODELS", {**GENERATORS, **SUBSCRIPTION_MODELS})
    line = _own_plan_videos()
    assert '"Grok Imagine" with no more said is this one' in line
    assert "grok-imagine-lite = Grok Imagine Lite, paid, only when they name that one" in line


def test_the_agent_is_told_what_the_ai_video_pill_picked():
    """The agent said no video model was picked while the AI Video pill held
    Seedance 2.6 480p — the turn's list now says what the pill sends, or that it holds none."""
    from app.agents.graph.agent_v2.named_settings import _video_pill

    pill = {"_turn_video_defaults": {"model": "bytedance/seedance-2.6", "sound": True, "aspect": "9:16",
                                     "duration_s": 15, "resolution": "480p"}}
    assert "picked on the AI Video pill: Seedance 2.6, 15 s, 9:16, 480p, sound on" in _video_pill(pill)
    assert _video_pill({}) == " (no model picked on the AI Video pill)"
