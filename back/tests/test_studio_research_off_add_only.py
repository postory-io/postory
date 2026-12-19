"""An explicit web ask in a mode without research is said, and a
request that only adds to the selected post keeps its words.

Prod (draft source): the user's own 2-part thread with "use the web and
make each plugin a link to its GitHub". The planner was told research is UNAVAILABLE,
never set web_search_query, and the reply said only "Created!": nothing told the user
the web was not used. The replacement also rewrote their hook and every item, because a
typed request on the selected post ran the Recreate contract (no sentence unchanged, a
new shape, a guard against reprinting it).

Now the off-mode planner records the explicit ask as usual; dispatch drops it, runs no
search and passes a structured flag to turn_notes, which says where web search runs.
An only-add request (``adds_details`` on a selected recreate) keeps every word: its own
brief, no shape slot, no reprint guard, and a dropped word sends the writer back.
"""

import json

import pytest

from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.briefs import ADD_TO_POST_RULES, build_brief
from app.agents.graph.pipeline.kept_words import changed_words_feedback, kept_words_note
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.planner_prompt import _PLANNER_INSTRUCTION
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.turn_notes import turn_notes
from app.agents.shared.constants import RECREATE_INTENT
from tests.support.fakes.graph import FakeCtx

# The node module's autouse fixtures (offline batch guard, pinned writer model).
from tests.test_graph_dispatch_node import (  # noqa: F401
    OK_REPLY,
    WRITER_SLUG,
    _offline_batch_guard,
    _pinned_model_config,
    _run,
    _state,
    _summary,
)
from tests.test_graph_post_assistant import _plan_payload
from tests.test_graph_post_assistant import _state as _context_state

OFF_NOTE = "Web search does not run in this chat (a new chat from the Studio input has it)"
UNREACHED_NOTE = "could not be reached"

PART_1 = "5 plugins that change how you work.\n\n1. Graphify - a knowledge graph of your repo"
PART_2 = "2. Impeccable - one skill against AI-slop UI"
THREAD = {
    "id": "t1", "post": PART_1, "parts": [PART_1, PART_2], "is_thread": True,
    "model": WRITER_SLUG, "content_platform": "threads", "requested_char_limit": None,
}
ASK = "Use the web and add the GitHub link for each plugin."


def _draft_state(**extra):
    return _state(
        studio_source="draft", posts=[dict(THREAD)], selected_post_id="t1",
        _turn_message=f"[1/2] {PART_1}\n\n[2/2] {PART_2}\n\n{ASK}", **extra,
    )


def _add_plan(**extra) -> PostPlan:
    fields = dict(
        brief="a GitHub repository link after each plugin", archive_first="selected",
        count=1, count_explicit=True, adds_details=True,
    )
    fields.update(extra)
    return PostPlan(**fields)


# --- research off: the planner records the ask -------------------------------

@pytest.mark.parametrize("source", ["idea", "link", "draft"])
async def test_off_mode_planner_records_an_explicit_web_ask(source):
    payload = await _plan_payload(_context_state("use the web and add links", studio_source=source))
    assert "Research: OFF in this mode" in payload
    assert "Set web_search_query only when the user explicitly asks" in payload
    assert "never set web_search_query" not in payload


@pytest.mark.parametrize("source", ["assist", "agent"])
async def test_assist_mode_research_line_is_unchanged(source):
    payload = await _plan_payload(_context_state("research X", studio_source=source))
    assert "Research: web search is available when the user explicitly asks for it." in payload


def test_planner_prompt_names_the_off_mode_and_the_add_only_rule():
    assert "OFF, set it the same way for an explicit ask" in _PLANNER_INSTRUCTION
    assert "## Adding to the SELECTED post" in _PLANNER_INSTRUCTION
    assert '"rewrite this punchier"' in _PLANNER_INSTRUCTION


# --- research off: the note --------------------------------------------------

def _notes(state, plan, created=1, research_off=False):
    return turn_notes(state, plan, normalize_plan(state, plan), created, research_off=research_off)


def test_a_dropped_ask_gets_the_accurate_note_not_the_unreached_one():
    state = _draft_state()
    notes = _notes(state, _add_plan(), research_off=True)
    assert any(OFF_NOTE in n for n in notes)
    assert not any(UNREACHED_NOTE in n for n in notes)


def test_no_ask_and_no_posts_get_no_research_note():
    state = _draft_state()
    assert not any(OFF_NOTE in n for n in _notes(state, _add_plan()))
    assert not any(OFF_NOTE in n for n in _notes(state, _add_plan(), created=0, research_off=True))


def test_a_failed_allowed_search_still_says_it_was_unreached():
    state = _state(studio_source="assist")
    plan = PostPlan(brief="b", count=1, web_search_query="posting times")
    notes = _notes(state, plan)
    assert any(UNREACHED_NOTE in n for n in notes) and not any(OFF_NOTE in n for n in notes)


async def test_dispatch_in_draft_runs_no_search_and_says_so(monkeypatch):
    searched, briefs = [], []

    async def _search(query):
        searched.append(query)
        return {"success": False, "error": "must not run"}

    async def _writer(ctx, slug, brief, norm, index, guard):
        briefs.append((brief, norm, guard))
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "web_search_impl", _search)
    monkeypatch.setattr(dispatch, "run_one_post", _writer)
    state = _draft_state()
    summary = _summary(await _run(FakeCtx(state), _add_plan(
        web_search_query="GitHub repositories of Claude Code plugins",
        count_quote="",
    ).model_dump()))

    assert searched == [] and summary["created"] == 1
    assert any(OFF_NOTE in n for n in summary["notes"])
    assert not any(UNREACHED_NOTE in n for n in summary["notes"])
    assert "Web research results" not in briefs[0][0]


async def test_dispatch_in_assist_still_searches(monkeypatch):
    searched = []

    async def _search(query):
        searched.append(query)
        return {"success": True, "content": "found", "sources": ["https://example.com"],
                "source_items": []}

    async def _writer(ctx, slug, brief, norm, index, guard):
        assert "Web research results" in brief
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "web_search_impl", _search)
    monkeypatch.setattr(dispatch, "record_web_sources", lambda state, items: None)
    monkeypatch.setattr(dispatch, "run_one_post", _writer)
    state = _state(studio_source="assist", _turn_message="research posting times, write a post")
    summary = _summary(await _run(FakeCtx(state), {
        "brief": "posting times", "count": 1, "count_explicit": True, "count_quote": "a post",
        "web_search_query": "best posting times",
    }))
    assert searched == ["best posting times"]
    assert not any(OFF_NOTE in n for n in summary["notes"])


# --- only adding to the selected post: the plan ------------------------------

def test_an_only_add_on_the_selected_post_keeps_its_words():
    state = _draft_state()
    norm = normalize_plan(state, _add_plan())
    assert norm.adds_to_post and norm.total_posts == 1
    assert norm.recreate_source_text and PART_2 in norm.recreate_source_text
    assert norm.is_thread and norm.thread_parts == 2
    assert norm.details_rewrite_ids == []


@pytest.mark.parametrize("plan, extra", [
    (_add_plan(adds_details=False, brief="rewrite it punchier"), {}),  # a rewrite
    (_add_plan(), {"_turn_button_intent": RECREATE_INTENT}),  # the Recreate button
    (_add_plan(archive_first="none", count=0, count_explicit=False), {}),  # no selected recreate
])
def test_no_only_add_on_another_path(plan, extra):
    state = _draft_state(**extra)
    assert not normalize_plan(state, plan).adds_to_post


# --- only adding: the writer brief and the fan-out ---------------------------

def test_the_only_add_brief_keeps_the_post_and_asks_for_no_new_hook():
    state = _draft_state()
    norm = normalize_plan(state, _add_plan())
    brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
    assert ADD_TO_POST_RULES in brief
    assert "What the user asked to add: a GitHub repository link after each plugin" in brief
    assert "the user's own thread, with only the addition" in brief
    assert "No sentence of it may come back unchanged" not in brief
    assert "Part 1 is the hook" not in brief
    assert PART_1.splitlines()[0] in brief


def test_a_typed_rewrite_still_recreates():
    state = _draft_state()
    norm = normalize_plan(state, _add_plan(adds_details=False, brief="make it punchier"))
    brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
    assert "No sentence of it may come back unchanged" in brief
    assert ADD_TO_POST_RULES not in brief


async def test_only_add_fans_out_with_no_idea_and_no_reprint_guard(monkeypatch):
    seen = []

    async def _writer(ctx, slug, brief, norm, index, guard):
        seen.append((brief, guard))
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", _writer)
    state = _draft_state()
    summary = _summary(await _run(FakeCtx(state), _add_plan(count_quote="").model_dump()))
    assert summary["created"] == 1
    (brief, guard), = seen
    assert guard is None and "This post's idea" not in brief
    assert [p["id"] for p in state["archived_posts"]] == ["t1"]


async def test_a_typed_rewrite_still_gets_a_guard(monkeypatch):
    seen = []

    async def _writer(ctx, slug, brief, norm, index, guard):
        seen.append((brief, guard))
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", _writer)
    state = _draft_state()
    await _run(FakeCtx(state), _add_plan(adds_details=False, brief="punchier", count_quote="").model_dump())
    (brief, guard), = seen
    assert guard is not None


# --- only adding: the word check ---------------------------------------------

def _single_norm():
    post = {"id": "s1", "post": "Graphify builds a knowledge graph of your repo.",
            "model": WRITER_SLUG, "requested_char_limit": None}
    state = _state(studio_source="draft", posts=[post], selected_post_id="s1")
    return state, normalize_plan(state, _add_plan())


def test_additions_alone_pass_the_word_check():
    _, norm = _single_norm()
    kept = "Graphify builds a knowledge graph of your repo.\ngithub.com/graphify-dev/graphify"
    assert changed_words_feedback(norm, [kept]) is None


def test_a_dropped_word_sends_the_writer_back():
    _, norm = _single_norm()
    feedback = changed_words_feedback(norm, ["Graphify maps your repo.\ngithub.com/x/graphify"])
    assert feedback and "only to add to their post" in feedback and "knowledge" in feedback


def test_a_saved_post_missing_words_says_so():
    state, norm = _single_norm()
    state["_pending_post:n1"] = {"post": "Graphify maps your repo. github.com/x/graphify"}
    result = kept_words_note(state, norm, {"success": True, "post_id": "n1"})
    assert "You asked only to add to your post" in result["words_note"]
    state["_pending_post:n2"] = {"post": "Graphify builds a knowledge graph of your repo. github.com/x/g"}
    assert "words_note" not in kept_words_note(state, norm, {"success": True, "post_id": "n2"})


def test_keep_wording_threads_are_checked_as_before():
    """The keep-every-word check on single posts stays off (only hard-cap threads)."""
    state = _state(posts=[])
    plan = PostPlan(brief="b", sub_mode="FROM_TEXT", source_text="one two three", keep_wording=True,
                    keep_wording_quote="")
    norm = normalize_plan(state, plan)
    assert changed_words_feedback(norm, ["one two"]) is None


# --- an edit asked to use the web: no edit path searches, it says so ---------

def _thread_ctx():
    parts = [PART_1, PART_2]
    return FakeCtx({"posts": [{"id": "t1", "post": PART_1, "parts": parts, "is_thread": True}],
                    "archived_posts": [], "selected_post_id": "t1"})


def _thread_plan(web, ops):
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan

    return ThreadEditPlan(web_requested=web, operations=ops)


def _link_op():
    from app.agents.graph.pipeline.thread_schemas import ThreadOperation

    return ThreadOperation(action="edit", post_id="t1", index=2,
                           content=f"{PART_2}\ngithub.com/impeccable-dev/impeccable")


async def test_a_thread_edit_with_a_web_ask_says_no_search_ran():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node
    from app.agents.graph.pipeline.turn_notes import EDIT_WEB_OFF_NOTE

    ctx = _thread_ctx()
    out = (await thread_apply_node(ctx, _thread_plan(True, [_link_op()]))).output
    assert out["updated"] == 1 and EDIT_WEB_OFF_NOTE in out["notes"]
    assert ctx.state["posts"][0]["parts"][0] == PART_1

    out = (await thread_apply_node(_thread_ctx(), _thread_plan(False, [_link_op()]))).output
    assert EDIT_WEB_OFF_NOTE not in (out.get("notes") or [])


async def test_a_thread_edit_with_a_web_ask_and_nothing_added_says_why():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node
    from app.agents.graph.pipeline.turn_notes import EDIT_WEB_UNCHANGED

    out = (await thread_apply_node(_thread_ctx(), _thread_plan(True, []))).output
    assert out == {"updated": 0, "failed": 0, "error": EDIT_WEB_UNCHANGED}
    out = (await thread_apply_node(_thread_ctx(), _thread_plan(False, []))).output
    assert out["error"].startswith("Nothing was changed in your thread")  # a thread is there


async def test_a_post_edit_with_a_web_ask_says_no_search_ran(monkeypatch):
    from app.agents.graph.pipeline import edits
    from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
    from app.agents.graph.pipeline.turn_notes import EDIT_WEB_OFF_NOTE

    async def _op(ctx, op, index, user_char_limit=None, **_kw):
        return {"success": True, "kind": "updated", "post_id": op.post_id}

    monkeypatch.setattr(edits, "_run_edit_op", _op)
    post = {"id": "p1", "post": "Graphify builds a knowledge graph.", "model": WRITER_SLUG}
    for web in (True, False):
        ctx = FakeCtx(_state(posts=[dict(post)], selected_post_id="p1"))
        plan = EditPlan(web_requested=web, operations=[
            EditOperation(post_id="p1", op="polish", instruction="Add the GitHub link")])
        out = (await edits.edit_dispatch_node(ctx, plan)).output
        assert out["updated"] == 1
        assert (EDIT_WEB_OFF_NOTE in (out.get("notes") or [])) is web


def test_an_only_add_planned_with_count_zero_never_removes_the_post():
    """Local run: the planner sent adds_details with count=0, count_explicit=true — the
    pure-remove backstop archived the user's post and wrote nothing."""
    state = _draft_state()
    norm = normalize_plan(state, _add_plan(count=0))
    assert norm.total_posts == 1 and norm.adds_to_post


def test_a_count_named_this_turn_with_nothing_archived_is_no_removal():
    """Local assist run: "write one post about it" planned count=0, count_explicit=true."""
    state = _state(_turn_message="Search the web for X and write one post about it")
    plan = PostPlan(brief="X", count=0, count_explicit=True, count_quote="write one post")
    assert normalize_plan(state, plan).total_posts == 1
    plan = PostPlan(brief="X", count=0, count_explicit=True, count_quote="write 2 posts")
    state["_turn_message"] = "Search the web for X and write 2 posts about it"
    assert normalize_plan(state, plan).total_posts == 2


@pytest.mark.parametrize("plan", [
    PostPlan(brief="remove", count=0, count_explicit=True, archive_first="selected"),
    PostPlan(brief="remove", count=0, count_explicit=True, count_quote="from an earlier turn"),
])
def test_a_pure_remove_stays_one(plan):
    state = _draft_state()
    state["_turn_message"] = "remove it"
    assert normalize_plan(state, plan).total_posts == 0


# --- r2: an off-mode web ask on a facts-dependent topic asks first, free -------

def test_planner_decides_facts_as_if_an_off_mode_query_were_unset():
    assert "except when the input says research is OFF" in _PLANNER_INSTRUCTION
    assert "decided exactly as if it were unset" in _PLANNER_INSTRUCTION


async def test_off_mode_research_line_names_facts_question():
    payload = await _plan_payload(_context_state("use the web and write a post", studio_source="idea"))
    assert "write the brief and facts_question as if no search was asked" in payload


async def test_a_dropped_query_does_not_skip_the_facts_question():
    """The draft is written from what is known, the question said after it."""
    state = _state(studio_source="idea", _turn_message="Use the web and write one post about the newest release")
    summary = _summary(await _run(FakeCtx(state, responses=[OK_REPLY]), {
        "brief": "the newest release", "count": 1, "count_explicit": True, "count_quote": "one post",
        "web_search_query": "newest Claude Code release", "facts_question": "Which release, and what is in it?",
    }))
    assert summary["created"] == 1 and summary["facts_question"] == "Which release, and what is in it?"


def test_writer_missing_facts_is_parsed():
    from app.agents.graph.pipeline.writers import parse_writer_output

    out = parse_writer_output('{"text": "", "parts": null, "missing_facts": true}')
    assert out is not None and out.missing_facts is True
    assert parse_writer_output('{"text": "a post", "parts": null}').missing_facts is False


async def test_a_writer_with_no_facts_is_sent_back_once_then_saves_nothing():
    """Draft first: one more try to draft; a second empty answer saves nothing."""
    from app.agents.graph.pipeline.post_runs import run_one_post

    state = _state(studio_source="idea")
    norm = normalize_plan(state, PostPlan(brief="the newest release", count=1))
    empty = '{"text": "", "parts": null, "missing_facts": true, "facts_question": "Which release?"}'
    ctx = FakeCtx(state, responses=[empty, empty])
    result = await run_one_post(ctx, WRITER_SLUG, "BRIEF", norm, 0)
    assert result["success"] is False and result["missing_facts"] is True
    assert result["facts_question"] == "Which release?"
    assert len(ctx.run_calls) == 2
    assert not [k for k in state if k.startswith("_pending_post:")]


async def test_the_users_own_text_is_never_dropped_for_missing_facts():
    from app.agents.graph.pipeline.post_runs import run_one_post

    state = _state(studio_source="idea")
    norm = normalize_plan(state, PostPlan(brief="b", sub_mode="FROM_TEXT", source_text="My launch went well.", count=1))
    ctx = FakeCtx(state, responses=[
        '{"text": "", "parts": null, "missing_facts": true}',
        '{"text": "My launch went well.", "parts": null}',
    ])
    result = await run_one_post(ctx, WRITER_SLUG, "BRIEF", norm, 0)
    assert result["success"] is True


@pytest.mark.parametrize("source, web_off", [("idea", True), ("assist", False)])
async def test_no_facts_from_every_writer_asks_free(monkeypatch, source, web_off):
    from app.agents.graph.finalize import _create_message
    from app.agents.graph.pipeline.turn_notes import FACTS_ASK, FACTS_ASK_WEB_OFF

    async def _writer(ctx, slug, brief, norm, index, guard):
        return {"success": False, "missing_facts": True, "reason": "no facts"}

    async def _search(query):
        return {"success": False, "error": "offline"}

    monkeypatch.setattr(dispatch, "run_one_post", _writer)
    monkeypatch.setattr(dispatch, "web_search_impl", _search)
    state = _state(studio_source=source, _turn_message="Use the web and write one post about the newest release")
    summary = _summary(await _run(FakeCtx(state), {
        "brief": "the newest release", "count": 1, "count_explicit": True, "count_quote": "one post",
        "web_search_query": "newest release",
    }))
    assert summary["created"] == 0 and summary["error"].startswith(FACTS_ASK)
    assert (FACTS_ASK_WEB_OFF in summary["error"]) is web_off
    _create_message(FakeCtx(state), summary)
    assert state["_noop"] is True  # not charged


# --- r3/r4: a thread edit keeps the user's typos unless they ask to change wording ---

TYPO_1 = "3 tools I use.\n\n1. Context7 - fresh docsin your prompt"
TYPO_2 = "2. Playwright - drives a real browsr\n\n3. CodeReview - a second pair of eyes"
FIXED_2 = "2. Playwright - drives a real browser\ngithub.com/microsoft/playwright\n\n3. CodeReview - a second pair of eyes"
KEPT_2 = "2. Playwright - drives a real browsr\ngithub.com/microsoft/playwright\n\n3. CodeReview - a second pair of eyes"
PUNCHY_2 = "2. Playwright: a real browser, driven for you.\n\n3. CodeReview: a second pair of eyes."


def _typo_ctx(responses=None):
    state = {"posts": [{"id": "t1", "post": TYPO_1, "parts": [TYPO_1, TYPO_2], "is_thread": True}],
             "archived_posts": [], "selected_post_id": "t1", "_turn_message": "add the GitHub link"}
    return FakeCtx(state, responses=responses) if responses else FakeCtx(state)


def _typo_plan(content, rewrites=False, **extra):
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation

    return ThreadEditPlan(rewrites_wording=rewrites, operations=[
        ThreadOperation(action="edit", post_id="t1", index=2, content=content)], **extra)


def test_changed_words_is_on_unless_the_user_asks_to_change_wording():
    from app.agents.graph.pipeline.thread_kept_words import changed_words

    state = _typo_ctx().state
    # The default (no flag set, as when the planner misses it) checks.
    assert changed_words(state, _typo_plan(FIXED_2)) == {"t1": ["browsr"]}
    assert changed_words(state, _typo_plan(KEPT_2)) == {}
    assert changed_words(state, _typo_plan(FIXED_2, rewrites=True)) == {}
    # A cap is no wording ask: a part it does not cut keeps its words.
    assert changed_words(state, _typo_plan(PUNCHY_2, char_limit=200)) != {}


def test_structural_edits_keep_words_and_pass():
    from app.agents.graph.pipeline.thread_kept_words import changed_words
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation as Op

    state = _typo_ctx().state
    remove = ThreadEditPlan(operations=[Op(action="remove", post_id="t1", index=2)])
    head, tail = TYPO_2.split("\n\n")
    split = ThreadEditPlan(operations=[Op(action="edit", post_id="t1", index=2, content=head),
                                       Op(action="add", post_id="t1", content=tail)])
    merge = ThreadEditPlan(operations=[Op(action="edit", post_id="t1", index=1, content=f"{TYPO_1}\n\n{TYPO_2}"),
                                       Op(action="remove", post_id="t1", index=2)])
    reorder = ThreadEditPlan(operations=[Op(action="reorder", post_id="t1", order=[2, 1])])
    # "add the link to part 2 and drop part 1": part 1's words leave with it, asked.
    link_and_drop = ThreadEditPlan(operations=[Op(action="edit", post_id="t1", index=2, content=KEPT_2),
                                               Op(action="remove", post_id="t1", index=1)])
    plans = (remove, split, merge, reorder, link_and_drop)
    assert [changed_words(state, p) for p in plans] == [{}] * len(plans)


async def test_an_edit_that_fixes_a_typo_unasked_is_replanned_with_it_named():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node

    ctx = _typo_ctx(responses=[_typo_plan(KEPT_2)])
    out = (await thread_apply_node(ctx, _typo_plan(FIXED_2))).output
    assert out["updated"] == 1
    assert ctx.state["posts"][0]["parts"] == [TYPO_1, KEPT_2]
    (call,) = ctx.run_calls
    assert call["run_id"] == "thread-plan-words" and "(browsr)" in call["node_input"]
    assert "rewrites_wording=true" in call["node_input"]


async def test_an_edit_that_keeps_fixing_a_typo_leaves_the_thread_as_written():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node
    from app.agents.graph.pipeline.thread_kept_words import KEPT_AS_WRITTEN

    ctx = _typo_ctx(responses=[_typo_plan(FIXED_2)])
    out = (await thread_apply_node(ctx, _typo_plan(FIXED_2))).output
    assert out == {"updated": 0, "failed": 0, "error": KEPT_AS_WRITTEN}
    assert ctx.state["posts"][0]["parts"] == [TYPO_1, TYPO_2]


async def test_a_rewrite_whose_flag_was_missed_applies_once_the_replan_sets_it():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node

    ctx = _typo_ctx(responses=[_typo_plan(PUNCHY_2, rewrites=True)])
    out = (await thread_apply_node(ctx, _typo_plan(PUNCHY_2))).output
    assert out["updated"] == 1 and ctx.state["posts"][0]["parts"][1] == PUNCHY_2


async def test_a_requested_fix_still_fixes():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node

    # A flagged wording change of a named part is written by the edit writer; no
    # kept-words re-plan runs.
    ctx = _typo_ctx(responses=[json.dumps({"text": TYPO_1, "parts": [TYPO_1, FIXED_2]})])
    out = (await thread_apply_node(ctx, _typo_plan(FIXED_2, rewrites=True))).output
    assert out["updated"] == 1 and ctx.state["posts"][0]["parts"] == [TYPO_1, FIXED_2]
    assert [call["run_id"] for call in ctx.run_calls] == ["edit0-try1"]


# --- r3: the planner's facts question after a dropped web ask says so --------

async def test_the_planners_facts_question_carries_the_no_web_line(monkeypatch):
    from app.agents.graph.finalize import create_finalize_node

    no_web = "Web search does not run in this chat"
    q = "Which release do you mean?"
    for source, web_off in (("idea", True), ("assist", False)):
        state = _state(studio_source=source, _turn_message="Use the web and write one post about the newest release")
        if source == "assist":
            async def _search(query):
                return {"success": True, "content": "facts", "sources": [], "source_items": []}
            monkeypatch.setattr(dispatch, "web_search_impl", _search)
            monkeypatch.setattr(dispatch, "record_web_sources", lambda state, items: None)
        plan = {"brief": "newest release", "count": 1, "count_explicit": True, "count_quote": "one post",
                "facts_question": q}
        if web_off:
            plan["web_search_query"] = "newest release"
        summary = _summary(await _run(FakeCtx(state, responses=[OK_REPLY]), plan))
        assert summary["facts_question"] == q and "facts_note" not in summary
        message = (await create_finalize_node(FakeCtx(state), summary)).message.parts[0].text
        assert f"\n\n{q}" in message  # after the draft
        # Said once, by the turn note before the question; never again after it.
        assert message.count(no_web) == (1 if web_off else 0)
        if web_off:
            assert message.index(no_web) < message.index(q)
        assert not state.get("_noop")


# --- r5: a web ask planned empty, its note on every outcome, an edit that changed nothing ---

async def test_a_web_ask_planned_empty_is_replanned_once_to_add_what_is_known():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node
    from app.agents.graph.pipeline.turn_notes import EDIT_WEB_OFF_NOTE

    ctx = FakeCtx(_thread_ctx().state, responses=[_thread_plan(True, [_link_op()])])
    empty = _thread_plan(True, []).model_copy(update={"shortfall": "No GitHub link is known for any of them."})
    out = (await thread_apply_node(ctx, empty)).output
    assert out["updated"] == 1 and out["notes"][-1] == EDIT_WEB_OFF_NOTE
    (call,) = ctx.run_calls
    assert call["run_id"] == "thread-plan-known"


async def test_a_web_ask_that_still_adds_nothing_says_why_and_that_no_search_ran():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node
    from app.agents.graph.pipeline.turn_notes import EDIT_WEB_NOTHING

    gap = "No GitHub link is known for any of them."
    empty = _thread_plan(True, []).model_copy(update={"shortfall": gap})
    ctx = FakeCtx(_thread_ctx().state, responses=[empty])
    out = (await thread_apply_node(ctx, empty)).output
    assert out == {"updated": 0, "failed": 0, "error": f"{gap}\n\n{EDIT_WEB_NOTHING}"}
    # No web ask: no re-plan, no note.
    ctx = _thread_ctx()
    out = (await thread_apply_node(ctx, empty.model_copy(update={"web_requested": False}))).output
    assert out["error"] == gap and ctx.run_calls == []


async def test_a_kept_words_replan_that_gives_up_leaves_the_post_as_written():
    from app.agents.graph.pipeline.thread_edits import thread_apply_node
    from app.agents.graph.pipeline.thread_kept_words import KEPT_AS_WRITTEN

    ctx = _typo_ctx(responses=[_typo_plan(KEPT_2).model_copy(update={"operations": []})])
    out = (await thread_apply_node(ctx, _typo_plan(FIXED_2))).output
    assert out == {"updated": 0, "failed": 0, "error": KEPT_AS_WRITTEN}
    assert ctx.state["posts"][0]["parts"] == [TYPO_1, TYPO_2]


async def test_operations_that_change_nothing_are_no_edit_and_keep_no_version():
    from app.agents.graph.finalize import edit_finalize_node
    from app.agents.graph.pipeline.thread_edits import thread_apply_node
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation as Op
    from app.agents.graph.pipeline.turn_notes import EDIT_WEB_NOTHING

    # "Split part 1": the planner re-ordered the parts into the order they had.
    same = ThreadEditPlan(operations=[Op(action="reorder", post_id="t1", order=[1, 2])])
    ctx = _typo_ctx()
    out = (await thread_apply_node(ctx, same)).output
    assert out["updated"] == 0 and out["unchanged"] == 1
    assert ctx.state["posts"][0]["parts"] == [TYPO_1, TYPO_2] and ctx.state["archived_posts"] == []
    reply = (await edit_finalize_node(ctx, out)).message.parts[0].text
    assert not reply.startswith("Updated!") and ctx.state["_noop"] is True
    # With the planner's reason, the reason is the answer.
    out = (await thread_apply_node(_typo_ctx(), same.model_copy(update={"shortfall": "Part 1 is one sentence."}))).output
    assert out == {"updated": 0, "failed": 0, "error": "Part 1 is one sentence."}
    # A web ask's note shows under an unchanged reply too.
    ctx = _typo_ctx()
    out = (await thread_apply_node(ctx, same.model_copy(update={"web_requested": True}))).output
    assert out["notes"] == [EDIT_WEB_NOTHING]
    assert EDIT_WEB_NOTHING in (await edit_finalize_node(ctx, out)).message.parts[0].text


def test_the_thread_planner_and_the_add_writer_read_the_same_link_guidance():
    from app.agents.graph.pipeline.thread_planner_prompt import _THREAD_PLANNER_INSTRUCTION
    from app.agents.shared.post_guidelines import KNOWN_LINKS

    assert KNOWN_LINKS in _THREAD_PLANNER_INSTRUCTION and KNOWN_LINKS in ADD_TO_POST_RULES
