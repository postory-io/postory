"""The editor adds no em dash, and the thread planner writes a part it adds or
expands in the account's writing profile.

1. The in-modal / Formatter assistant's system prompt (single post and parts mode) carries the
   editor's dash rule and holds no em dash itself, which models mimic.
2. A thread plan whose ``add`` op writes a part, or whose wording plan the edit writer leaves
   to the planner expands a part, is planned once more with the profile block, and that block
   rides the turn's later re-plans. A plan that keeps the user's words (reorder, remove, a
   fix), a rewrite the edit writer takes (its brief has the profile, S4) and an account with no
   usable profile make no extra call. No model is called.
"""

from __future__ import annotations

from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_profile import (
    PROFILE_FEEDBACK, PROFILE_KEY, new_wording_posts, profile_section,
)
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation as Op
from app.agents.shared.post_guidelines import EDITOR_EM_DASH_RULE
from app.agents.tools.voice_tools import REWRITE_PROFILE_HEADER
from app.services import assistant_parts
from app.services.post_format import SYSTEM_PROMPT as _SYSTEM_PROMPT, build_prompt as _build_prompt
from app.schemas.assistant import AssistantEditRequest
from tests.support.fakes.graph import FakeCtx

EM_DASH = "—"
PROFILE = "Tone: dry.\nCasing: all lowercase."
#: The profile as a prompt carries it, fenced in its tag.
FENCED = f"<writing-profile>\n{PROFILE}\n</writing-profile>"
PARTS = ["Shipping beats planning every time.", "Here is what I learned this year."]


# --- 1. the assistant's dash rule ------------------------------------------------------

def test_the_assistant_prompt_carries_the_dash_rule_and_no_em_dash():
    assert EDITOR_EM_DASH_RULE in _SYSTEM_PROMPT
    assert EM_DASH not in _SYSTEM_PROMPT
    assert EM_DASH not in assistant_parts.PARTS_SYSTEM
    assert EM_DASH not in EDITOR_EM_DASH_RULE
    # An author's em dash stays where its sentence does: the rule forbids adding one.
    assert "Keep an em dash the author wrote where its sentence stays" in EDITOR_EM_DASH_RULE


def test_the_assistant_blocks_around_the_post_hold_no_em_dash():
    req = AssistantEditRequest(post_text="Ship it.", instruction="make it punchier",
                               selected_text="Ship it.")
    prompt = _build_prompt(req, "Founder, builds in public.")
    assert EM_DASH not in prompt.replace(req.post_text, "")
    ctx = assistant_parts.AccountContext(label="X", voice=PROFILE)
    adapt = AssistantEditRequest(post_text="Ship it.", instruction="Adapt", action="adapt",
                                 social_connection_id="00000000-0000-0000-0000-000000000001")
    assert all(EM_DASH not in block for block in assistant_parts.parts_extra_blocks(adapt, ctx))


# --- 2. the thread planner's new wording -----------------------------------------------

def _state(profile=PROFILE, parts=PARTS, **extra):
    state = {
        "social_connection_id": "acc-main",
        "_social_connection_data": {"voice_profile": profile},
        "posts": [{"id": "t1", "post": parts[0], "parts": list(parts), "is_thread": True}],
        "archived_posts": [],
        "selected_post_id": "t1",
        "_turn_message": "edit it",
    }
    state.update(extra)
    return state


def _planner_calls(ctx):
    """The planner's re-plans (a structural edit's renumber call is the renumberer's)."""
    return [c for c in ctx.run_calls if c["run_id"].startswith("thread-plan")]


def _plan(ops, rewrites=False):
    return ThreadEditPlan(operations=ops, rewrites_wording=rewrites)


ADD = Op(action="add", post_id="t1", position=0, content="the third lesson: write it down.")
EXPAND = Op(action="edit", post_id="t1", index=1,
            content="Shipping beats planning every time, because a real user tells you more in a day.")


def test_an_added_part_is_new_wording():
    assert new_wording_posts(_state(), _plan([ADD])) == ["t1"]


def test_an_expansion_the_planner_keeps_is_new_wording():
    # A single-part thread is no edit writer's (rewrite_targets): the planner writes it.
    state = _state(parts=PARTS[:1])
    assert new_wording_posts(state, _plan([EXPAND], rewrites=True)) == ["t1"]


def test_a_split_is_no_new_wording():
    # "Split part 1 in two": an edit keeps its first half, an add in the next slot its rest.
    long_part = "Shipping beats planning every time. A real user tells you more in a day."
    state = _state(parts=[long_part, PARTS[1]])
    head = Op(action="edit", post_id="t1", index=1, content="Shipping beats planning every time.")
    tail = Op(action="add", post_id="t1", position=2, content="A real user tells you more in a day.")
    assert new_wording_posts(state, _plan([head, tail])) == []
    # The last part split: the add appends (position 0).
    last = Op(action="edit", post_id="t1", index=2, content="Here is what I learned.")
    rest = Op(action="add", post_id="t1", position=0, content="This year.")
    assert new_wording_posts(_state(), _plan([last, rest])) == []
    # An add beside a shortened part that brings many more words is still new wording.
    more = Op(action="add", post_id="t1", position=2,
              content="A real user tells you more in a day than a month of plans, so ship early.")
    assert new_wording_posts(state, _plan([head, more])) == ["t1"]
    # An add away from the edited part is new wording too.
    apart = Op(action="add", post_id="t1", position=0, content="A real user tells you more.")
    assert new_wording_posts(state, _plan([head, apart])) == ["t1"]


async def test_a_split_makes_no_profile_call():
    long_part = "Shipping beats planning every time. A real user tells you more in a day."
    head = Op(action="edit", post_id="t1", index=1, content="Shipping beats planning every time.")
    tail = Op(action="add", post_id="t1", position=2, content="A real user tells you more in a day.")
    ctx = FakeCtx(_state(parts=[long_part, PARTS[1]]), responses=[RuntimeError("no renumber")])
    await thread_apply_node(ctx, _plan([head, tail]))
    assert _planner_calls(ctx) == []
    assert ctx.state["posts"][0]["parts"][:2] == [head.content, tail.content]


def test_ops_that_keep_the_users_words_are_no_new_wording():
    state = _state(parts=PARTS[:1])
    typo = Op(action="edit", post_id="t1", index=1, content="Shipping beats planning, every time.")
    assert new_wording_posts(state, _plan([typo], rewrites=True)) == []
    assert new_wording_posts(_state(), _plan([Op(action="reorder", post_id="t1", order=[2, 1])])) == []
    assert new_wording_posts(_state(), _plan([Op(action="remove", post_id="t1", index=2)])) == []
    # An expansion without a wording ask is the kept-words check's, never a profile's.
    assert new_wording_posts(state, _plan([EXPAND], rewrites=False)) == []


def test_a_rewrite_the_edit_writer_takes_gets_its_profile_there_not_here():
    # Every part of a 2-part thread edited on a wording plan: the edit writer's.
    other = Op(action="edit", post_id="t1", index=2, content="Here is what I learned this year, the hard way.")
    assert new_wording_posts(_state(), _plan([EXPAND, other], rewrites=True)) == []


def test_no_usable_profile_means_no_section():
    assert profile_section(_state(profile=""), ["t1"]) == ""
    assert profile_section(_state(), ["t1"]).startswith(f"\n\n{REWRITE_PROFILE_HEADER}\n{FENCED}\n")


async def test_an_add_is_replanned_with_the_profile_and_applies_the_replan():
    in_profile = Op(action="add", post_id="t1", position=0, content="lesson three: write it down.")
    ctx = FakeCtx(_state(), responses=[_plan([in_profile])])
    out = (await thread_apply_node(ctx, _plan([ADD]))).output
    assert out["updated"] == 1
    assert ctx.state["posts"][0]["parts"][-1] == in_profile.content
    (call,) = _planner_calls(ctx)
    assert call["run_id"] == "thread-plan-profile"
    assert PROFILE_FEEDBACK in call["node_input"]
    assert f"{REWRITE_PROFILE_HEADER}\n{FENCED}" in call["node_input"]
    assert ctx.state[PROFILE_KEY] == ""  # the turn's block never outlives it


async def test_the_profile_rides_a_later_replan_of_the_turn():
    long_add = Op(action="add", post_id="t1", position=0, content="word " * 80)
    fits = Op(action="add", post_id="t1", position=0, content="lesson three: write it down.")
    # The profile re-plan still runs past X's 280, so the cap re-plan follows: both carry it.
    ctx = FakeCtx(_state(social_connection_platform="x"), responses=[_plan([long_add]), _plan([fits])])
    await thread_apply_node(ctx, _plan([long_add]))
    calls = _planner_calls(ctx)
    assert [c["run_id"] for c in calls][:2] == ["thread-plan-profile", "thread-plan-cap1"]
    assert all(f"{REWRITE_PROFILE_HEADER}\n{FENCED}" in c["node_input"] for c in calls)


async def test_a_failed_profile_replan_keeps_the_first_plan():
    ctx = FakeCtx(_state(), responses=[RuntimeError("planner down")])
    out = (await thread_apply_node(ctx, _plan([ADD]))).output
    assert out["updated"] == 1 and ctx.state["posts"][0]["parts"][-1] == ADD.content


async def test_a_reorder_makes_no_profile_call():
    ctx = FakeCtx(_state(), responses=[RuntimeError("no renumber")])
    out = (await thread_apply_node(ctx, _plan([Op(action="reorder", post_id="t1", order=[2, 1])]))).output
    assert out["updated"] == 1 and _planner_calls(ctx) == []


async def test_an_add_on_an_account_with_no_usable_profile_makes_no_call():
    ctx = FakeCtx(_state(profile=""), responses=[RuntimeError("no renumber")])
    out = (await thread_apply_node(ctx, _plan([ADD]))).output
    assert out["updated"] == 1 and _planner_calls(ctx) == []
