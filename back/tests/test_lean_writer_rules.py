"""The writer's lean instructions and lengths (the only writer side).

No model call.
"""

import json
from types import SimpleNamespace as NS

import pytest

from app.agents.graph.consultant import create_consultant_agent
from app.agents.graph.format_turn import format_new_post
from app.agents.graph.pipeline import carousel, lean_length, thread_fit, versions
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.edit_briefs import _build_shrink_brief, _limit_section, edit_rules
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.kept_words import _hard_thread
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS
from app.agents.graph.pipeline.schemas import EditOperation, PostPlan
from app.agents.graph.pipeline.thread_edits import create_thread_planner
from app.agents.graph.pipeline.writers import CHAR_LIMIT_FAILURE
from app.agents.shared import post_guidelines as pg
from app.mcp import writing_brief_ops
from app.schemas.assistant import AssistantEditRequest
from app.services import assistant_parts
from app.services.networks.registry import PROVIDERS, get_provider
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_thread_fit import WRITER_SLUG, _pending, _pinned_model_config, _thread  # noqa: F401

PAID = get_provider("x").text.premium_limit


def _state(platform=None, message="Write a post", **extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "_turn_message": message, **extra}
    if platform:
        state["social_connection_platform"] = platform
    return state


def _paid_x(**extra):
    return _state("x", _social_connection_data={"verified_type": "blue"}, **extra)


def _norm(state, **plan):
    return normalize_plan(state, PostPlan(**{"brief": "pricing", **plan}))


def _brief(state, norm):
    return build_brief(state, norm, 0, 1, "English", "", "", "", "")


def _limit(n):
    return {"length_counts": "post_characters", "user_char_limit": n, "char_limit_quote": f"{n} characters",
            }


def _typed(n):
    return f"Write a post, {n} characters"


def _single(text):
    return json.dumps({"text": text, "parts": None})


# ── the fixed instructions ──────────────────────────────────────────────────────

def test_no_fixed_text_says_how_a_post_opens_or_how_long_it_runs():
    lean = "\n".join(pg.WRITER_RULES.values())
    thread = _brief(_state("threads"), _norm(_state("threads"), is_thread=True))
    slides = "".join(
        carousel.brief_section(NS(slide_mode=mode, plan=NS(slides=4), content_platform="instagram", slides_asked=None))
        for mode in ("draw", "photos"))
    planner = create_thread_planner().instruction
    consultant = create_consultant_agent().static_instruction
    for text in (lean, thread, slides, planner, consultant):
        for word in ("hook", "THE HOOKS", "50-150", "150-300", "Length, in your instructions", "lands a conclusion",
                     "opens it (its title"):
            assert word not in text.replace("no hook, opening", "").replace("webhook", "")
    assert "a headline that makes people" not in slides and "slide 1 is the cover, and" in slides
    assert "Part 1 keeps the original opening;" in planner
    assert "Advise on writing posts that work: structure, length" in consultant


@pytest.mark.parametrize("kind", ["full", "faithful", "rewrite", "polish"])
def test_what_may_be_claimed_stays_word_for_word(kind):
    assert pg.TRUTHFULNESS in pg.WRITER_RULES[kind]


def test_the_facts_rules_of_the_hook_and_the_shapes_stay():
    full = pg.WRITER_RULES["full"]
    assert f"{pg.TRUTHFULNESS}\n\n{pg.MATERIAL_RULES}" in full
    consultant = " ".join(create_consultant_agent().static_instruction.split())
    for text in (full, consultant):
        for kept in ("Use the material's numbers exactly", "ualifier the source attaches to one stays, briefly.",
                     "A number the material lacks never appears."):
            assert text.count(kept) == 1
    for kept in ("never invent a personal biography or a fact about the creator's own business",
                 "never as what caused the creator's own result", "never told as how the creator got their own result"):
        assert kept in full
    conventions = writing_brief_ops.CONVENTIONS
    at = next(i for i, c in enumerate(conventions) if c.startswith("No invented personal stories"))
    assert conventions[at + 1] == "The material's numbers stay exact, and none is invented."
    assert "comes from the given material; no invented biography." in writing_brief_ops.variants(3)["ideas"]
    for text in (pg.MATERIAL_RULES, conventions[at + 1], writing_brief_ops.VARIANT_IDEA_FACT):
        assert not any(w in text.lower() for w in ("hook", "first line", "open", "shape"))


def test_a_thread_keeps_its_list_whole_and_promises_nothing():
    state = _state("threads", "3 parts")
    text = _brief(state, _norm(state, is_thread=True))
    assert ("EVERY item is spread across the parts in order, each item once, none dropped to fit fewer items per part."
            in text)
    assert "never a promise by the creator they did not make." in text


def test_one_list_of_cliches_for_new_wording_only():
    rules = pg.WRITER_RULES
    for kind in ("full", "rewrite"):
        assert rules[kind].count(pg.ANTI_SLOP) == 1 and rules[kind].count("—") == 1
    for kind in ("faithful", "format", "edit", "polish"):
        assert pg.ANTI_SLOP not in rules[kind] and "never an em dash" in rules[kind]
    # A polish bans them in the words it adds alone; its one dash rule is BASE_FORMATTING's.
    assert rules["polish"].count(pg.ADDED_WORDS_SLOP) == 1 and rules["polish"].count("—") == 1
    assert "Stock frames" not in "".join(rules[kind] for kind in ("faithful", "format", "edit"))
    # Ad words are the user's to use (people ask for "super" and "game-changer" on purpose).
    assert "game-changer" not in pg.ANTI_SLOP + pg.WRITING_STYLE_INSTRUCTIONS
    assert pg.POST_RULE in rules["full"]
    # The writing profile's emoji and hashtags count as asked for.
    for kind in ("full", "format", "rewrite"):
        assert pg.EMOJI_RULE in rules[kind] and "unless the user asked." not in rules[kind]


def test_each_kinds_text_is_one_constant():
    state = _state("linkedin")
    assert _brief(state, _norm(state)).rules == _brief(_paid_x(), _norm(_paid_x())).rules == (
        pg.WRITER_RULES["full"])


@pytest.mark.parametrize("op", ["polish", "rewrite", "translate"])
def test_an_edit_states_no_new_facts(op):
    rules = edit_rules(EditOperation(post_id="p", op=op, instruction="x"))
    assert (pg.TRUTHFULNESS in rules) is (op != "translate")


def test_a_top_posts_shape_is_copied_without_its_hook():
    from app.agents.graph.agent_v2.prompt import DATA_RULES as AGENT_RULES
    from app.agents.graph.pipeline.history import DATA_RULES
    from app.agents.shared.consultant_blocks import DATA_TOOLS_RULES

    for rules in (DATA_RULES, AGENT_RULES):
        assert "(length, format)" in rules and "hook" not in rules
    assert "copy their shape (length,\n  format)" in DATA_TOOLS_RULES


def test_the_assistants_thread_button():
    req = AssistantEditRequest.model_construct(action="thread", parts=["x"], target_char_limit=None)
    on = assistant_parts.parts_extra_blocks(req, assistant_parts.AccountContext(label="X"))[0]
    assert "reads well on its own. Keep the author's words" in on and "hook" not in on


def test_the_parked_mcp_brief_follows():
    text = " ".join([*writing_brief_ops.CONVENTIONS, *writing_brief_ops.TASK_FACTS["thread"]])
    assert "payoff" not in text and "hook" not in text and "150-300" not in text
    for kept in ("No invented personal stories", "No stance, self-label", "never a promise by the creator",
                 "No hashtags or emoji unless the user asked for them or their style counters show them."):
        assert kept in text
    assert writing_brief_ops.variants(3)["ideas"] == writing_brief_ops.VARIANT_IDEA_FACT


# ── the length ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("platform", ["linkedin", "facebook", "threads", "bluesky"])
def test_a_networks_maximum_is_no_target(monkeypatch, platform):
    from app.services.networks import registry

    monkeypatch.setattr("app.agents.shared.networks._open", lambda provider: provider)
    state = _state(platform)
    norm, cap = _norm(state), registry.get_provider(platform).text.limit
    assert (norm.char_limit, norm.delivery_limit, norm.char_limit_is_network, norm.char_limit_is_default) == (
        cap, cap, True, False)
    brief = _brief(state, norm)
    assert "a maximum, never a target" in brief
    assert (f"Aim for under {cap - 20}" in brief) is (cap <= 500)


def test_the_users_number_is_a_hard_limit():
    state = _state("linkedin", _typed(900))
    norm = _norm(state, **_limit(900))
    assert norm.char_limit == 900 and not norm.char_limit_is_network and norm.delivery_limit == 3000
    brief = str(_brief(state, norm))
    section = brief[brief.index("## Character limit: ABSOLUTE RULE"):].split("\n\n")[0]
    assert "at most 900 characters" in section and "Aim for under 880" in section


def test_a_preview_network_only_written_for_keeps_its_maximum(meta_preview):
    """Instagram put back in preview: no network is writing-only since Meta's approval."""
    from app.services.networks import catalog

    name, cap = next(iter(catalog.WRITING_ONLY_LIMITS.items()))
    norm = _norm(_state(name))
    assert (norm.char_limit, norm.char_limit_is_network, norm.char_limit_is_default) == (cap, True, False)


def test_the_ceiling_is_only_for_no_network_or_an_unknown_x_tier():
    for state in (_state(), _state(posts=[])):
        norm = _norm(state)
        assert (norm.char_limit, norm.char_limit_is_default, norm.delivery_limit) == (500, True, None)
        assert "HARD CEILING" in _brief(state, norm) and "in your instructions" not in _brief(state, norm)
    state = _state(message="for X: a post")
    norm = _norm(state, destination_platform="x", destination_quote="for X")
    assert norm.content_platform == "x" and (norm.char_limit, norm.char_limit_is_default) == (500, True)


@pytest.mark.parametrize("thread", [True, False])
def test_paid_x_has_no_ceiling_no_target_and_x_s_own_delivery_limit(thread):
    state = _paid_x()
    norm = _norm(state, is_thread=thread)
    assert (norm.char_limit, norm.char_limit_is_default, norm.delivery_limit) == (None, False, PAID)
    assert not _hard_thread(norm)
    brief = _brief(state, norm)
    assert "## Length" in brief and "25" not in brief[brief.index("## Length"):] and "500" not in brief
    # A number of theirs X cannot deliver sets none; one it can, holds.
    assert _norm(_paid_x(_turn_message=_typed(30000)), **_limit(30000)).char_limit is None
    assert _norm(_paid_x(_turn_message=_typed(400)), **_limit(400)).char_limit == 400


async def test_paid_x_keeps_a_long_post():
    state, ctx = _paid_x(), None
    ctx = FakeCtx(state, responses=[_single("word " * 400)])
    result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state), 0)
    assert result["success"] is True and "note" not in result and len(ctx.run_calls) == 1


async def test_over_25000_the_writer_is_told_and_nothing_is_saved():
    state = _paid_x()
    ctx = FakeCtx(state, responses=[_single("w" * (PAID + 100))] * MAX_ATTEMPTS)
    result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state), 0)
    assert result == {"success": False, "reason": CHAR_LIMIT_FAILURE} and not _pending(state)
    retry = ctx.run_calls[1]["node_input"]
    assert f"X platform limit ({PAID} chars)" in retry and "Aim for under" not in retry


@pytest.mark.parametrize("case", ["thread_count", "link_in_post"])
async def test_no_fallback_saves_what_the_network_will_not_deliver(case):
    state, long = _paid_x(), "w" * (PAID + 100)
    if case == "thread_count":
        norm, out = _norm(state, is_thread=True, thread_parts=3), _thread([long, "b"])
    else:
        norm = _norm(state)
        norm.link_reply, norm.source_url = True, None
        out = json.dumps({"text": long + " https://a.example/x", "parts": None, "link_purpose": "promotional",
                          "link_reply": "See\nhttps://a.example/x"})
    ctx = FakeCtx(state, responses=[out] * MAX_ATTEMPTS)
    result = await run_one_post(ctx, WRITER_SLUG, "BASE", norm, 0)
    assert result == {"success": False, "reason": CHAR_LIMIT_FAILURE} and not _pending(state)


async def test_a_wrong_part_count_that_fits_is_still_saved():
    state = _paid_x()
    ctx = FakeCtx(state, responses=[_thread(["a" * 900, "b"])] * MAX_ATTEMPTS)
    result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state, is_thread=True, thread_parts=3), 0)
    assert result["success"] is True and len(_pending(state)[0]["parts"]) == 2


async def test_the_users_own_text_past_x_s_25000_is_not_saved_and_not_split():
    text = "word " * 5100
    state = _paid_x(_preformatted=None)
    from app.agents.graph import format_turn

    state[format_turn.PREFORMATTED_KEY] = {"source": text.strip(), "text": text.strip()}
    norm = _norm(state, sub_mode="FORMAT", source_text=text)
    assert await format_new_post(FakeCtx(state), WRITER_SLUG, norm, 0) == {"success": False, "reason": CHAR_LIMIT_FAILURE}
    assert not _pending(state)


def test_a_retry_over_a_tight_cap_keeps_its_room_and_a_wide_one_drops_it():
    from app.agents.graph.pipeline.post_runs import _validate
    from app.agents.graph.pipeline.schemas import WriterOutput

    for platform, room in (("threads", True), ("linkedin", False)):
        norm = _norm(_state(platform))
        rejection, category = _validate(norm, WriterOutput(text="w" * (norm.char_limit + 5)), 1)
        assert category == "char_limit" and ("Aim for under" in rejection) is room
    norm = _norm(_state("linkedin", _typed(900)), **_limit(900))
    assert "Aim for under 880" in _validate(norm, WriterOutput(text="w" * 950), 1)[0]


def test_an_edits_limit_section():
    was = _limit_section(3000, "LinkedIn platform limit (3000 chars)", "linkedin", 10)
    assert "Aim for under 2980." in was and "never a target" not in was
    on = _limit_section(3000, "LinkedIn platform limit (3000 chars)", "linkedin", 10, True)
    assert "a maximum, never a target" in on and "Aim for" not in on
    assert "Aim for under 480." in _limit_section(500, "d", "threads", 10, True)
    assert "Aim for" not in _build_shrink_brief("a", None, 3000, "d", "linkedin", network=True)


async def test_an_edit_for_linkedin_reads_the_networks_limit():
    post = {"id": "p1", "post": "One line about tea.", "model": WRITER_SLUG}
    state = _state("linkedin", posts=[post], all_posts={})
    ctx = FakeCtx(state, responses=[_single("One warm line about tea.")])
    await _run_edit_op(ctx, EditOperation(post_id="p1", op="rewrite", instruction="warmer"), 0)
    assert "never a target" in ctx.run_calls[0]["node_input"]


def test_a_long_part_on_paid_x_is_no_default_overrun():
    parts = ["a" * 700, "b"]
    state = _paid_x(posts=[{"id": "p", "post": parts[0], "parts": parts, "is_thread": True}])
    over = thread_fit.over_default_entries(state, "p", parts, set(parts))
    assert not over
    nowhere = {**state, "social_connection_platform": None, "_social_connection_data": None}
    assert thread_fit.over_default_entries(nowhere, "p", parts, set(parts))


def test_linkedins_note_loses_its_number_and_a_short_post_stays_short():
    note = "\n".join(PROVIDERS["linkedin"].writing_notes)
    assert "fuller post" in note and "600" not in note
    profile = versions.account_profile("linkedin", {})

    def target(text):
        return versions.Target(profile=profile, account_ids=["1"], handle=None, context={}, thread_ok=False,
                               base_parts=[text])

    assert versions._short_cap(target("x" * 103)) == 253
    assert note in versions.version_brief(target("x" * 600), "x", "")
    assert "a maximum, never a target" in versions.version_brief(target("x" * 600), "x", "")


def test_is_network_limit_is_never_the_users_number():
    assert lean_length.is_network_limit(3000, 4000, None) and not lean_length.is_network_limit(3000, 3000)
    assert not lean_length.is_network_limit(None, 4000)
