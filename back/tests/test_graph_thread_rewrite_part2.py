"""A named-part rewrite is written by the edit writer.

On "Rewrite part 2" the thread planner (the fast model) copied the part as it stood (the
turn said it could not make a change), swapped one phrase, or saved its own aside or stray
characters into the user's part under "Updated!". A wording rewrite of named parts now goes
to the account's writer with the whole thread, and code takes only the planner's targeted
parts from its reply: every other part stays byte-for-byte as it stood. The decision reads
the structured plan only; the planner's text stays the fallback.
"""

import asyncio
import json

from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_rewrites import rewrite_targets
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_edit_loop import WRITER_SLUG, _pinned_model_config  # noqa: F401 — autouse

PARTS = [
    "5 tools that run my freelance business daily. For anyone just starting out.",
    "1. Notion - client notes, project plans and invoices in one place. Nothing gets lost.",
    "2. Toggl - I track every hour. Bills stay accurate.",
    "3. Figma - fast mockups and feedback.",
    "4. Slack and 5. Loom - quick async updates.",
]
REWRITTEN_2 = "1. Notion - every client note, plan and invoice lives in one workspace, so nothing slips."


def _state(message="Rewrite part 2", **extra):
    state = {"posts": [{"id": "t1", "post": PARTS[0], "parts": list(PARTS), "is_thread": True,
                        "model": WRITER_SLUG}],
             "archived_posts": [], "_turn_message": message}
    state.update(extra)
    return state


def _edit(index, content):
    return ThreadOperation(action="edit", post_id="t1", index=index, content=content)


def _plan(ops, **extra):
    return ThreadEditPlan(operations=ops, **{"rewrites_wording": True, **extra})


def _reply(parts):
    return json.dumps({"text": parts[0], "parts": parts})


def _with(index, text, parts=PARTS):
    out = list(parts)
    out[index - 1] = text
    return out


def _apply(state, plan, **ctx_kw):
    ctx = FakeCtx(state, **ctx_kw)
    return asyncio.run(thread_apply_node(ctx, plan)).output, ctx


# --- the decision -----------------------------------------------------------------

def test_a_named_part_rewrite_targets_only_its_parts():
    assert rewrite_targets(_state(), _plan([_edit(2, "x")])) == {"t1": [2]}
    assert rewrite_targets(_state(), _plan([_edit(5, "x"), _edit(2, "y")])) == {"t1": [2, 5]}


def test_a_part_past_the_end_keeps_the_planners_plan():
    assert rewrite_targets(_state(), _plan([_edit(6, "x")])) == {}


# --- the apply ----------------------------------------------------------------------

def test_only_the_named_part_is_taken_from_the_writer():
    # The writer also touched part 3: only part 2 is taken.
    reply = _with(3, "3. Figma - mockups, fast.", _with(2, REWRITTEN_2))
    state = _state()
    summary, ctx = _apply(state, _plan([_edit(2, "1. Notion - planner near-copy.\n\nWait, let me redo this.")]),
                          responses=[_reply(reply)])
    assert summary["updated"] == 1 and summary["failed"] == 0
    assert state["posts"][0]["parts"] == [PARTS[0], REWRITTEN_2, *PARTS[2:]]
    (call,) = ctx.run_calls
    assert "Apply the instruction to the WHOLE thread" in call["node_input"]
    assert 'Change ONLY part 2 (it begins "1. Notion - client notes, project plans…") of the 5 parts' \
        in call["node_input"]
    assert "Rewrite part 2" in call["node_input"]


def test_the_planners_unchanged_copy_is_rewritten_by_the_writer():
    # Run 1 of the defect: the planner returned part 2 as it stood, and the turn said
    # "I couldn't make a change"; the writer's part now answers it.
    state = _state()
    summary, _ctx = _apply(state, _plan([_edit(2, PARTS[1])]), responses=[_reply(_with(2, REWRITTEN_2))])
    assert summary["updated"] == 1 and "error" not in summary
    assert state["posts"][0]["parts"][1] == REWRITTEN_2


def test_a_named_part_the_writer_left_as_it_stood_keeps_the_planners_text():
    # The writer rewrote part 3 instead: part 2 is the planner's, part 3 untouched.
    state = _state()
    summary, _ctx = _apply(state, _plan([_edit(2, "1. Notion - the planner's rewrite.")]),
                           responses=[_reply(_with(3, "3. Figma - mockups, fast."))])
    assert summary["updated"] == 1
    assert state["posts"][0]["parts"] == [PARTS[0], "1. Notion - the planner's rewrite.", *PARTS[2:]]


def test_a_writer_that_fails_or_changes_the_part_count_keeps_the_planners_text():
    for responses in ([RuntimeError("provider down")], [_reply(PARTS[:4])]):
        state = _state()
        summary, _ctx = _apply(state, _plan([_edit(2, "1. Notion - the planner's rewrite.")]),
                               responses=responses)
        assert summary["updated"] == 1
        assert state["posts"][0]["parts"] == [PARTS[0], "1. Notion - the planner's rewrite.", *PARTS[2:]]


def test_a_copy_neither_model_changed_says_so_and_saves_nothing():
    state = _state()
    summary, _ctx = _apply(state, _plan([_edit(2, PARTS[1])]), responses=[_reply(PARTS)])
    assert summary["updated"] == 0 and summary["unchanged"] == 1
    assert state["posts"][0]["parts"] == PARTS and state["archived_posts"] == []


def test_two_named_parts_are_both_taken():
    reply = _with(5, "4. Slack and 5. Loom - async updates instead of meetings.", _with(2, REWRITTEN_2))
    state = _state("rephrase parts 2 and 5")
    summary, _ctx = _apply(state, _plan([_edit(2, "p2"), _edit(5, "p5")]), responses=[_reply(reply)])
    assert summary["updated"] == 2
    assert state["posts"][0]["parts"] == [PARTS[0], REWRITTEN_2, *PARTS[2:4],
                                          "4. Slack and 5. Loom - async updates instead of meetings."]


def test_a_named_part_with_a_char_cap_never_reaches_the_writer():
    state = _state("only part 2 to 50 characters")
    plan = _plan([_edit(2, "1. Notion - notes, plans, invoices.")], char_limit=50,
                 char_limit_quote="to 50 characters", char_limit_parts=[2])
    summary, ctx = _apply(state, plan)
    assert ctx.run_calls == [] and summary["updated"] == 1


def test_an_add_only_edit_of_a_named_part_never_reaches_the_writer():
    state = _state("add a link to Notion")
    plan = _plan([_edit(2, PARTS[1] + "\nhttps://notion.so")], rewrites_wording=False)
    summary, ctx = _apply(state, plan)
    assert ctx.run_calls == [] and summary["updated"] == 1
