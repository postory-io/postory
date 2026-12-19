"""A post whose user closed its facts is checked against them, its Recreates too (closed_facts.py);
the source URL a link post's writer added on its own is dropped in code, with no rerun (link_reply.py)."""

import json
from types import SimpleNamespace

import pytest

from app.agents.graph.finalize import _create_message
from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.pipeline import grounding
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.closed_facts import (
    CLOSED_FACTS_KEY, MAX_MATERIAL_CHARS, close_facts, keep_on_post, mark_unsure,
)
from app.agents.graph.pipeline.fit_facts import FIT_KEY, still_fits
from app.agents.graph.pipeline.link_reply import drop_source_url
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.post_runs import run_one_post
from app.agents.graph.pipeline.regeneration import REGENERATE_IDS_KEY
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.graph.pipeline.turn_notes import UNSURE_POST_NOTE, _unsure_note
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.tools.post_core import persist_new_post
from app.mcp.generation_ops import _fit_fields
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_dispatch_node import _offline_batch_guard, _pinned_model_config, _run, _state, _summary  # noqa: F401
from tests.unit.agents.test_link_grounding import _answer, _pending, client  # noqa: F401

pytestmark = pytest.mark.unit
ASK = "Write a post: on Saturday volunteers fixed 12 lamps in two hours. Invent nothing."
INVENTED = "Volunteers fixed 12 lamps. Visitors carried them in from the rain."
TRUE = "On Saturday volunteers fixed 12 lamps in two hours."


def _out(text):
    return json.dumps({"text": text, "parts": None})


def _plan(**kw):
    return PostPlan(**{"brief": "The repair cafe", "count": 1, "count_explicit": True, "count_quote": "a post", **kw})


async def _turn(state, plan, *texts):
    ctx = FakeCtx(state, responses=[_out(t) for t in texts])
    await _run(ctx, plan)
    return ctx


def _closed(post, material=ASK, **kw):
    return {"id": "p1", "post": post, CLOSED_FACTS_KEY: {"material": material, "text": post}, **kw}


async def test_closed_facts_create_is_checked_until_its_rewrite_holds_and_keeps_its_material(client):
    c = client(_answer(["Visitors carried them in from the rain"]), _answer())
    state = _state(_turn_message=ASK)
    ctx = await _turn(state, _plan(closed_facts=True), INVENTED, TRUE)

    assert len(ctx.run_calls) == 2 and len(c.calls) == 2  # the rewrite is checked too
    assert ASK in c.calls[0]["system"] and grounding.FACTS_ORIGIN in c.calls[0]["system"]
    assert "Visitors carried them in" in str(ctx.run_calls[1]["node_input"])
    saved = _pending(state)[0]
    assert saved["post"] == TRUE and ASK in saved[CLOSED_FACTS_KEY]["material"]
    assert saved[CLOSED_FACTS_KEY]["text"] == TRUE


DRAFTS = ["Two lamps lit the shelves.", "Lamps shone for visitors.", "Lamps lit the rainy yard."]


def _claims(*counts):
    """One check's answer per draft of DRAFTS: that many of its words told as claims."""
    return [_answer(d.rstrip(".").split()[:n]) for d, n in zip(DRAFTS, counts)]


@pytest.mark.parametrize("counts,saved,left", [
    ((2, 1, 3), 1, 1),  # The third draft invented anew, the second was the closest
    ((1, 2, 3), 0, 1),
    ((2, 1, 1), 2, 1),  # a tie: the latest
    ((2, 1, 0), 2, 0),
])
async def test_every_draft_is_checked_and_the_one_with_fewest_claims_is_saved(client, counts, saved, left):
    c = client(*_claims(*counts))
    state = _state(_turn_message=ASK)
    ctx = FakeCtx(state, responses=[_out(d) for d in DRAFTS])
    summary = _summary(await _run(ctx, _plan(closed_facts=True)))
    assert len(ctx.run_calls) == 3 and len(c.calls) == 3
    [post] = _pending(state)
    assert post["post"] == DRAFTS[saved] == post[CLOSED_FACTS_KEY]["text"]
    assert (post.get(FIT_KEY) or {}).get("claims", 0) == left
    reply, localize = _create_message(ctx, summary)
    assert localize
    if left:
        assert "\n\nPost 1 may say more than the facts you gave, so check it before you publish." in reply
        assert _fit_fields(post[FIT_KEY], SimpleNamespace(content=post["post"], segments=[], is_thread=False), []) == {
            "fit_note": UNSURE_POST_NOTE}  # an AI app's answer: MCP generate_post, API v1
        assert still_fits(post[FIT_KEY], [DRAFTS[saved]])["note"] == UNSURE_POST_NOTE
        assert still_fits(post[FIT_KEY], ["Edited."]) is None  # an edited text has no note
    else:
        assert "may say more" not in reply and FIT_KEY not in post


async def test_a_third_drafts_failed_check_is_no_claims(client):
    c = client(*_claims(2, 1), TimeoutError("late"))
    state = _state(_turn_message=ASK)
    await _turn(state, _plan(closed_facts=True), *DRAFTS)
    assert len(c.calls) == 3 and _pending(state)[0]["post"] == DRAFTS[2] and FIT_KEY not in _pending(state)[0]


async def test_a_checked_draft_is_kept_when_every_later_attempt_breaks(client):
    client(*_claims(1))
    state = _state(_turn_message=ASK)
    ctx = FakeCtx(state, responses=[_out(DRAFTS[0]), '{"text": "Cut off', RuntimeError("provider")])
    await _run(ctx, _plan(closed_facts=True))
    [post] = _pending(state)
    assert post["post"] == DRAFTS[0] and post[FIT_KEY]["claims"] == 1


async def test_a_checked_draft_is_kept_when_its_rewrite_comes_back_empty_for_facts(client):
    client(*_claims(1))
    state = _state(_turn_message=ASK)
    empty = json.dumps({"text": "", "parts": None, "missing_facts": True, "facts_question": "Which lamps?"})
    ctx = FakeCtx(state, responses=[_out(DRAFTS[0]), empty])
    await _run(ctx, _plan(closed_facts=True))
    assert len(ctx.run_calls) == 3 and _pending(state)[0]["post"] == DRAFTS[0]


async def test_a_closed_post_kept_past_another_check_is_checked_for_its_note(client):
    c = client(_answer(), _answer(["in the rain"]))
    state = _state(_turn_message="A 3-part thread. " + ASK)
    two = json.dumps({"text": "", "parts": ["Volunteers fixed 12 lamps.", "They worked in the rain."]})
    ctx = FakeCtx(state, responses=[two])  # never the three parts asked for
    await _run(ctx, _plan(closed_facts=True, is_thread=True, thread_parts=3))
    [post] = _pending(state)
    assert len(ctx.run_calls) == 5 and len(c.calls) == 2 and post[FIT_KEY]["claims"] == 1


async def test_a_duplicates_re_roll_is_checked_and_an_invented_one_loses_to_the_checked_draft(client):
    c = client(_answer(), _answer(["Visitors carried"]), _answer(["Visitors carried"]), _answer(["Visitors carried"]))
    state = _state(posts=[_closed(TRUE)], selected_post_id="p1", _turn_message="Recreate",
                   **{TURN_INTENT_KEY: RECREATE_INTENT})
    ctx = await _turn(state, _plan(), TRUE, INVENTED)  # a reprint of the post it replaces: re-rolled
    assert len(ctx.run_calls) == len(c.calls) == 4
    assert _pending(state)[0]["post"] == TRUE and FIT_KEY not in _pending(state)[0]


def test_the_note_names_each_post_by_its_board_number():
    facts = {"digest": "d", "claims": 2}
    rows = [{"id": f"n{i}", "post": "T", "planned_ordinal": i, **({FIT_KEY: facts} if i else {})} for i in range(3)]
    state = _state(posts=[{"id": "p0", "post": "Old."}], **{f"_pending_post:{r['id']}": r for r in rows})
    assert _unsure_note(state, rows) == (
        "Posts 3–4 may say more than the facts you gave, so check them before you publish.")
    assert _unsure_note(state, [rows[0], None]) == ""


def test_the_line_joins_what_code_did_to_fit_the_post():
    state = {"_pending_post:x": {"id": "x", "post": "T", FIT_KEY: {"digest": "d", "note": "Split."}}}
    mark_unsure(state, "x", 2)
    assert state["_pending_post:x"][FIT_KEY] == {"digest": "d", "note": f"Split. {UNSURE_POST_NOTE}", "claims": 2}


async def test_a_turned_time_goes_back_to_the_writer_and_the_check_is_told_to_list_it(client):
    ask = "Write a post: Mira opened a show on 18 November. Invent nothing."
    upcoming, past = "Mira is opening a show on 18 November.", "Mira opened a show on 18 November."
    c = client({"links": [], "other_unsupported": [{"quote": upcoming, "source_says": "opened, past",
                                                    "supported": False, "why": "told as past"}]}, _answer())
    state = _state(_turn_message=ask)
    ctx = await _turn(state, _plan(closed_facts=True), upcoming, past)

    step2 = c.calls[0]["system"].split("Step 2", 1)[1].split("Supported", 1)[0]
    assert "a fact's time" in step2 and "past, ongoing or upcoming" in step2
    assert "told as past" in str(ctx.run_calls[1]["node_input"]) and _pending(state)[0]["post"] == past


async def test_a_failed_check_is_no_claims(client):
    client(TimeoutError("late"))
    state = _state(_turn_message=ASK)
    ctx = await _turn(state, _plan(closed_facts=True), INVENTED)
    assert len(ctx.run_calls) == 1 and _pending(state)[0]["post"] == INVENTED


async def test_an_ordinary_create_and_its_recreate_make_no_call(client):
    c = client()
    state = _state(_turn_message="Write a post about lamps")
    await _turn(state, _plan(), INVENTED)
    assert c.calls == [] and CLOSED_FACTS_KEY not in _pending(state)[0]
    state = _state(posts=[{"id": "p1", "post": "Old lamps."}], selected_post_id="p1", _turn_message="Recreate",
                   **{TURN_INTENT_KEY: RECREATE_INTENT})
    # The planner's reading of the chat closes nothing on the button.
    await _turn(state, _plan(closed_facts=True), INVENTED)
    assert c.calls == [] and CLOSED_FACTS_KEY not in _pending(state)[0]


async def test_recreate_reads_the_limit_from_the_post_not_the_plan(client):
    c = client(_answer(["from the rain"]), _answer())
    state = _state(posts=[_closed("Twelve lamps, two hours.")], selected_post_id="p1", _turn_message="Recreate",
                   **{TURN_INTENT_KEY: RECREATE_INTENT})
    ctx = await _turn(state, _plan(brief="planner drift about cakes"), INVENTED, TRUE)

    assert len(c.calls) == 2 and ASK in c.calls[0]["system"]
    assert "cakes" not in c.calls[0]["system"] + c.calls[0]["prompt"]
    # The writer's brief stays the post's own: the limit never narrows or moves its topic.
    assert ASK not in str(ctx.run_calls[0]["node_input"])
    assert _pending(state)[0][CLOSED_FACTS_KEY] == {"material": ASK, "text": TRUE}


async def test_board_recreate_checks_the_closed_posts_alone_each_against_its_own(client):
    c = client(_answer())
    state = _state(posts=[{"id": "p0", "post": "Open one."}, _closed("Twelve lamps.")], _turn_message="Recreate",
                   **{TURN_INTENT_KEY: RECREATE_INTENT})
    await _turn(state, _plan(count=0, count_explicit=False), "A new open post.", TRUE)
    assert len(c.calls) == 1 and TRUE in c.calls[0]["prompt"]
    assert [CLOSED_FACTS_KEY in p for p in sorted(_pending(state), key=lambda p: p["planned_ordinal"])] == [False, True]


async def test_named_redo_pairs_each_post_with_its_own_material():
    state = _state(posts=[_closed("One.", "fact A"), {"id": "p2", "post": "Open."}, _closed("Two.", "fact B", id="p3")],
                   _turn_message="Recreate posts 3 and 1, shorter", **{REGENERATE_IDS_KEY: ["p3", "p1"]})
    norm = normalize_plan(state, _plan(count=2, count_quote="posts 3 and 1"))
    close_facts(state, norm)
    assert [i.facts_prior for i in norm.board_recreate] == ["fact B", "fact A"]
    facts = build_brief(state, norm.board_recreate[0], 0, 1, None, "", "", "", "").facts
    assert "fact B" in facts and "shorter" in facts and "fact A" not in facts


def test_the_users_later_changes_join_the_material_and_the_unchanged_text_does_not():
    post = {**_closed("Twelve lamps. Rain outside."), "post": "Twelve lamps. Rain outside. Entry was free."}
    state = _state(posts=[post], selected_post_id="p1", **{TURN_INTENT_KEY: RECREATE_INTENT})
    norm = normalize_plan(state, _plan())
    close_facts(state, norm)
    assert "Entry was free." in norm.facts_prior and "Rain outside" not in norm.facts_prior


def test_an_only_add_keeps_its_posts_words_supported():
    state = _state(posts=[_closed("Twelve lamps. Rain outside.")], selected_post_id="p1", _turn_message="add that entry was free")
    norm = normalize_plan(state, _plan(archive_first="selected", adds_details=True, brief="add that entry was free"))
    close_facts(state, norm)
    facts = build_brief(state, norm, 0, 1, None, "", "", "", "").facts
    assert norm.adds_to_post and "Rain outside." in facts and "entry was free" in facts and ASK in facts


def test_a_limit_first_said_on_a_redo_holds_the_posts_own_text():
    state = _state(posts=[{"id": "p1", "post": "Twelve lamps."}], selected_post_id="p1",
                   _turn_message="Recreate it, invent nothing", **{REGENERATE_IDS_KEY: ["p1"]})
    norm = normalize_plan(state, _plan(closed_facts=True))
    close_facts(state, norm)
    assert norm.facts_closed and norm.facts_prior == "Twelve lamps."


def test_material_past_the_cap_is_not_kept_and_a_translated_copy_keeps_the_limit():
    state = {"posts": [_closed("Twelve lamps.")], "_pending_post:x": {"id": "x", "post": "T"}}
    keep_on_post(state, "x", "y" * (MAX_MATERIAL_CHARS + 1))
    assert CLOSED_FACTS_KEY not in state["_pending_post:x"]
    copy = persist_new_post(state, "Doce lámparas.", None, "m", translated_from="p1", translation_language="Spanish")
    assert copy[CLOSED_FACTS_KEY] == {"material": ASK, "text": "Doce lámparas."}


def test_agent_v2_hands_its_field_to_the_plan():
    action = CreateAction(kind="create", brief="b", closed_facts=True)
    assert PostPlan.model_validate(post_plan({}, action)).closed_facts
    assert not PostPlan.model_validate(post_plan({}, CreateAction(kind="create", brief="b"))).closed_facts


# --- the source URL ---------------------------------------------------------------------------- #
URL = "https://www.nasa.gov/history/apollo-11/"


def _link_norm(**plan):
    state = _state(_turn_message=plan.pop("message", URL), _parsed_url=URL, _parsed_content="Apollo 11 landed.")
    return state, normalize_plan(state, _plan(sub_mode="FROM_LINK", **plan))


@pytest.mark.parametrize("text,kept", [
    (f"Which moment stays with you?\n\n{URL}", "Which moment stays with you?"),
    (f"Which moment stays with you?\n{URL}", "Which moment stays with you?"),
    (f"It landed. {URL}", "It landed."),
    (f"He said \"Go.\" {URL}\n", 'He said "Go."'),
    (f"{URL}\n\nIt landed.", "It landed."),
    (f"One.\n\n{URL}\n\nTwo.", "One.\n\nTwo."),
    *[(t, t) for t in (f"See {URL} for more.", f"Read more:\n{URL}", f"Read more here\n\n{URL}", f"It landed {URL}",
                       f"It landed. {URL} Then home.", f"It landed.\n{URL}page/2", URL)],
])
def test_a_source_url_standing_alone_is_dropped_and_one_in_a_sentence_stays(text, kept):
    _, norm = _link_norm()
    assert drop_source_url(norm, WriterOutput(text=text)).text == kept
    thread = drop_source_url(norm, WriterOutput(text="One.", parts=["One.", text]))
    assert thread.parts == ["One.", kept]


@pytest.mark.parametrize("plan,out", [
    (dict(message=f"{URL} cite the source", link_request="include", link_request_quote="cite the source"), {}),
    (dict(message=f"{URL} keep the link in the post", link_in_post=True,
          link_in_post_quote="keep the link in the post"), {}),
    ({}, dict(link_purpose="promotional")),
])
def test_a_link_that_was_asked_for_or_is_promoted_is_never_touched(plan, out):
    _, norm = _link_norm(**plan)
    output = WriterOutput(text=f"It landed.\n\n{URL}", **out)
    assert drop_source_url(norm, output) is output


async def test_a_thread_closed_with_the_source_url_needs_no_rerun(client):
    client(_answer(), _answer())
    state, norm = _link_norm(message=f"a 2-part thread from {URL}", is_thread=True, thread_parts=2)
    ctx = FakeCtx(state, responses=[json.dumps({"text": "One.", "parts": ["One.", f"Which moment?\n\n{URL}"]})])
    result = await run_one_post(ctx, "sonnet", "BRIEF", norm, 0)
    assert result["success"] and len(ctx.run_calls) == 1 and _pending(state)[0]["parts"] == ["One.", "Which moment?"]
