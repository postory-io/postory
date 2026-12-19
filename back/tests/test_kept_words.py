"""The user's words are kept against what they asked, on two paths.

Create: "keep my typos as is" with the user's own text came back with the typos fixed
under a note that said "shortened": the planner's default made three options (two
rewritten to differ), a single post's keep-every-word was never checked (only threads
under a hard cap were), and FORMAT's and FROM_TEXT's mode rules say "fix typos". Now
the ask is one post, the writer is told to keep the text as written, a single post or
uncapped thread that changes its words is sent back, and the note says "changed" when
words were replaced.

Thread edit: "make each part under 200 characters" on a thread whose every part fits
still fixed typos in them, since a per-part cap turned the kept-words check off. Now a
cap with no wording ask lets only the parts over it change; an edit rewording another
part is dropped, so a thread that fits is answered "already fits". "under 200" read as
199 is the user's cap too (it was dropped, and the reply said there was no thread).
"""

import asyncio
import json

from app.agents.graph.finalize import edit_finalize_node
from app.agents.graph.pipeline.briefs import KEEP_WORDING_RULES, build_brief
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS
from app.agents.graph.pipeline.kept_words import changed_words_feedback, kept_words_note
from app.agents.graph.pipeline.planner import char_limit_quoted, normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.thread_caps import drop_noop_edits
from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_kept_words import changed_words
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from tests.support.fakes.graph import FakeCtx

# The writer slug pinned to a JSON-contract writer.
from tests.test_graph_thread_fit import WRITER_SLUG, _pending, _pinned_model_config  # noqa: F401

KEEP = "keep my typos as is"
TEXT = ("I finaly shipped the new onboarding flow tonight. Took me three weeks of rewritting "
        "the same screens untill they felt rigth.")
FIXED = ("I finally shipped the new onboarding flow tonight. Took me three weeks of rewriting "
         "the same screens until they felt right.")


def _state(**extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [],
             "post_type": {"name": "Post", "slug": "post"},
             "_turn_message": f"Make a post from my text, {KEEP}:\n\n{TEXT}"}
    state.update(extra)
    return state


def _norm(state, **plan):
    return normalize_plan(state, PostPlan(**{
        "brief": "the user's text as a post", "sub_mode": "FROM_TEXT", "source_text": TEXT,
        "keep_wording": True, "keep_wording_quote": KEEP, **plan}))


def _post(text):
    return json.dumps({"text": text, "parts": None})


# --- create: keep the user's text as written ---------------------------------

def test_the_ask_is_one_post_unless_a_count_is_named():
    state = _state()
    assert _norm(state).total_posts == 1
    assert normalize_plan(state, PostPlan(brief="b", sub_mode="FROM_TEXT", source_text=TEXT)).total_posts == DEFAULT_COUNT
    state["_turn_message"] += "\nGive me two posts."
    assert _norm(state, count=2, count_explicit=True, count_quote="two posts").total_posts == 2


def test_the_writer_is_told_to_keep_the_typos():
    state = _state()
    brief = build_brief(state, _norm(state), 0, 1, None, "", "", "", "")
    assert KEEP_WORDING_RULES in brief and "typos" in brief
    assert "fix grammar, typos" not in brief
    plain = build_brief(state, normalize_plan(state, PostPlan(
        brief="b", sub_mode="FORMAT", source_text=TEXT)), 0, 1, None, "", "", "", "")
    assert KEEP_WORDING_RULES not in plain


async def test_a_single_post_with_its_typos_fixed_is_sent_back():
    state = _state()
    ctx = FakeCtx(state, responses=[_post(FIXED), _post(TEXT)])
    result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state), 0)
    assert result["success"] is True and len(ctx.run_calls) == 2
    retry = ctx.run_calls[1]["node_input"]
    assert "finaly" in retry and "typos included" in retry and "split it between" not in retry
    assert _pending(state)[0]["post"] == TEXT
    assert "words_note" not in result


async def test_a_writer_that_keeps_fixing_them_is_said_as_changed():
    state = _state()
    ctx = FakeCtx(state, responses=[_post(FIXED)] * MAX_ATTEMPTS)
    result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state), 0)
    assert result["success"] is True and len(ctx.run_calls) == MAX_ATTEMPTS
    assert result["words_note"] == (
        "You asked to keep every word, but your text was changed: 4 of its words are not in "
        "the post, and it has 4 words that are not in your text.")


async def test_a_thread_with_no_hard_cap_is_checked_too():
    state = _state(post_type={"name": "Thread", "slug": "thread"})
    norm = _norm(state, is_thread=True)
    first, second = TEXT.split(". ")
    fixed = json.dumps({"text": "x", "parts": FIXED.split(". ")})
    kept = json.dumps({"text": "x", "parts": [first + ".", second]})
    ctx = FakeCtx(state, responses=[fixed, kept])
    result = await run_one_post(ctx, WRITER_SLUG, "BASE", norm, 0)
    assert result["success"] is True and len(ctx.run_calls) == 2
    assert "split it between sentences" in ctx.run_calls[1]["node_input"]
    assert _pending(state)[0]["parts"] == [first + ".", second]


def test_a_single_post_over_a_length_the_user_named_may_be_shortened():
    state = _state()
    state["_turn_message"] += "\nUnder 100 characters."
    norm = _norm(state, user_char_limit=100, char_limit_quote="Under 100 characters", length_counts="post_characters")
    assert norm.char_limit == 100 and norm.keep_wording
    assert changed_words_feedback(norm, [TEXT[:90]]) is None


def test_the_note_says_shortened_only_when_words_were_only_cut():
    state = _state()
    norm = _norm(state)
    state["_pending_post:cut"] = {"post": TEXT.split(". ")[0] + "."}
    state["_pending_post:add"] = {"post": TEXT + " #buildinpublic"}
    cut = kept_words_note(state, norm, {"success": True, "post_id": "cut"})["words_note"]
    add = kept_words_note(state, norm, {"success": True, "post_id": "add"})["words_note"]
    assert cut.startswith("You asked to keep every word, but your text was shortened: ")
    assert add == "You asked to keep every word, but the post has 1 words that are not in your text."


# --- thread edit: a per-part cap changes only the parts over it ---------------

CAP = "make each part under 200 characters"
FIT = ["5 tools I use evry day as a solo founder.",
       "1. Linear - plans my week in ten minuts\n2. Raycast - launches evrything",
       "3. Notion - where all my notes live. What does your stack look like?"]
OVER = "3. Postory - " + "writes and schedules my posts across X, Threads and Bluesky, " * 4
CUT = "3. Postory - writes and schedules my posts across X, Threads and Bluesky."


def _thread_state(parts):
    return {"posts": [{"id": "t1", "post": parts[0], "parts": list(parts), "is_thread": True}],
            "archived_posts": [], "selected_post_id": "t1", "_turn_message": CAP}


def _edit(index, text):
    return ThreadOperation(action="edit", post_id="t1", index=index, content=text)


def _cap_plan(ops, limit=200, quote="each part under 200 characters", **extra):
    return ThreadEditPlan(operations=ops, char_limit=limit, length_counts="post_characters", char_limit_quote=quote, **extra)


def _typo_fixes():
    return [_edit(1, FIT[0].replace("evry", "every")), _edit(2, FIT[1].replace("minuts", "minutes"))]


def test_under_200_read_as_199_is_the_users_cap():
    state = _thread_state(FIT)
    assert char_limit_quoted(state, 199, "under 200 characters")
    assert char_limit_quoted(state, 200, "under 200 characters")
    assert not char_limit_quoted(state, 198, "under 200 characters")


def test_a_cap_drops_edits_that_reword_parts_within_it():
    state = _thread_state(FIT)
    assert drop_noop_edits(state, _cap_plan(_typo_fixes())).operations == []
    assert changed_words(state, _cap_plan(_typo_fixes())) == {}
    # An unquoted cap is no cap: the words are checked as for any edit.
    assert changed_words(state, _cap_plan(_typo_fixes(), quote="")) == {"t1": ["evry", "minuts"]}
    # The cap governs a rewrites_wording flag too: the planner set it on a bare cap.
    assert drop_noop_edits(state, _cap_plan(_typo_fixes(), rewrites_wording=True)).operations == []


def test_only_the_part_over_the_cap_may_change():
    state = _thread_state([*FIT[:2], OVER])
    plan = _cap_plan([*_typo_fixes(), _edit(3, CUT)])
    assert [op.index for op in drop_noop_edits(state, plan).operations] == [3]
    assert changed_words(state, plan) == {}
    # A part the user did not name is outside the cap, over it or not.
    named = _cap_plan([_edit(3, CUT)], char_limit_parts=[2])
    assert drop_noop_edits(state, named).operations == []


def test_an_addition_within_the_cap_keeps_its_edit():
    state = _thread_state(FIT)
    added = _edit(2, FIT[1] + "\nlinear.app")
    assert drop_noop_edits(state, _cap_plan([added])).operations == [added]


def _reply(summary, state):
    return asyncio.run(edit_finalize_node(FakeCtx(state), summary)).content.parts[0].text


def test_a_thread_that_fits_is_left_as_written_and_said_so():
    state = _thread_state(FIT)
    ctx = FakeCtx(state)
    summary = asyncio.run(thread_apply_node(ctx, _cap_plan(_typo_fixes()))).output
    assert state["posts"][0]["parts"] == FIT and ctx.run_calls == []
    assert _reply(summary, state) == "That post already fits that limit — nothing changed."


def test_a_planner_reading_199_with_no_edits_is_answered_already_fits():
    state = _thread_state(FIT)
    summary = asyncio.run(thread_apply_node(FakeCtx(state), _cap_plan([], 199, "under 200 characters"))).output
    assert _reply(summary, state) == "That post already fits that limit — nothing changed."


def test_one_part_over_is_cut_and_the_rest_kept_word_for_word():
    state = _thread_state([*FIT[:2], OVER])
    plan = _cap_plan([*_typo_fixes(), _edit(3, CUT)], rewrites_wording=True)
    summary = asyncio.run(thread_apply_node(FakeCtx(state), plan)).output
    assert summary["updated"] == 1
    assert state["posts"][0]["parts"] == [*FIT[:2], CUT]


def test_a_replan_is_told_how_much_to_cut():
    state = _thread_state([*FIT[:2], OVER])
    short = OVER.strip() + " Every day."  # the planner's first cut, still over 200
    retry = _cap_plan([_edit(3, CUT)])
    ctx = FakeCtx(state, responses=[retry])
    asyncio.run(thread_apply_node(ctx, _cap_plan([_edit(3, short.strip())])))
    feedback = ctx.run_calls[0]["node_input"]
    assert f"{len(short.strip())} characters" in feedback
    assert f"remove about {len(short.strip()) - 150} characters (aim for 150)" in feedback
    assert state["posts"][0]["parts"][2] == CUT
