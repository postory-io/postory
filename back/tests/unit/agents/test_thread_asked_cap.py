"""A thread ask with a length covers its own post alone and never dead-ends.

Seen: "Shorten post 1 for X to one single post under 280 characters. Keep LinkedIn post 2 unchanged." — a merge with
``char_limit`` 280 and no text passed the checks (skipped them with a length asked), then ``thread_apply`` measured
post 2 (384) too and, re-planning nothing in v2, changed nothing. Now the plan's length names the action's post, and
validate tells the agent this turn. The real checks, ``run_thread`` and finalizer; no model.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import edit_adapters
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, apply_actions
from app.agents.graph.agent_v2.edit_adapters import run_thread, thread_plan
from app.agents.graph.agent_v2.validate import STILL_OVER_CODE, check_batch
from app.agents.graph.pipeline import thread_edits
from app.agents.graph.pipeline.thread_caps import drop_noop_edits
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.shared.constants import NO_REPLAN_KEY
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

X1 = "x-1"
SAID = "Shorten post 1 for X to one single post under 280 characters. Keep LinkedIn post 2 unchanged."
QUOTE = "under 280 characters"
P1 = ("Most release notes hide the one change people will feel, under a list of things nobody asked about, and readers "
      "learn to skip them all. ").strip() + " Put that change first, then the rest in plain words."
P2 = ("Write it for the person who opens the app on Monday morning and wonders what moved. Name the screen, name the "
      "button, and say what they should do now, before anything else.")
TWO = [P1, P2]
OTHER = ("LinkedIn keeps the longer version of this story. " * 8).strip()
SHORT = "Put the one change people will feel first, then name the screen, the button and what they should do now."


def _state(parts=None, message=SAID, selected=None, **extra) -> dict:
    parts = list(parts or TWO)
    return {"_user_id": "u1", "_timezone": "UTC", "_reply_language": "English", "social_connection_id": X1,
            "social_connection_platform": "x", "_social_connection_data": {}, "archived_posts": [],
            "selected_post_id": selected, "_turn_message": message, NO_REPLAN_KEY: True, "posts": [
                {"id": "t1", "post": parts[0], "parts": parts, "is_thread": len(parts) > 1, "updated_at": "u0",
                 "per_connection_settings": {}},
                {"id": "p2", "post": OTHER, "parts": None, "updated_at": "u0", "per_connection_settings": {}}], **extra}


def _action(ops, rewrite=False, **extra) -> dict:
    return {"kind": "thread", "target": "1", "ops": ops, "rewrite": rewrite, "char_limit": 280,
            "char_limit_quote": QUOTE, **extra}


def _merge(text="", rewrite=False, **extra) -> dict:
    return _action([{"op": "merge", "part": 1, **({"text": text} if text else {})}], rewrite, **extra)


def _check(state, *actions) -> list[dict]:
    """The checks as ``apply_actions`` runs them: the executor's no-replan flag is not on yet."""
    state = {k: v for k, v in state.items() if k != NO_REPLAN_KEY}
    return check_batch(state, Batch.model_validate({"actions": list(actions)}).actions, [])


async def _run(state, action) -> ActionResult:
    out = None
    async for item in run_thread(FakeCtx(state, invocation_id="i1"),
                                 Batch.model_validate({"actions": [action]}).actions[0], {}):
        if isinstance(item, ActionResult):
            out = item
    return out


def test_the_texts_are_the_seen_lengths():
    assert 280 < len(f"{P1}\n\n{P2}") < 400 and len(OTHER) > 280 and len(SHORT) <= 280


# --- the Seen case ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("selected", [None, "t1", "p2"])
def test_an_empty_merge_over_the_asked_length_is_refused_naming_its_own_post_alone(selected):
    errors = _check(_state(selected=selected), _merge())
    assert [e["code"] for e in errors] == ["over_asked_cap"]
    (over,) = errors[0]["over"]  # post 2's 391 characters are not in it
    assert over == {"part": 1, "length": len(f"{P1}\n\n{P2}"), "cap": 280, "aim": 210}
    assert "rewrite true" in errors[0]["hint"] and "merged part's text" in errors[0]["hint"]


@pytest.mark.parametrize("selected", [None, "p2"])
async def test_the_text_written_within_it_is_applied_and_the_other_post_stays(selected):
    state = _state(selected=selected)
    assert _check(state, _merge(SHORT, True)) == []
    before = {**state["posts"][1]}
    out = await _run(state, _merge(SHORT, True))
    staged = state.get("_pending_update:t1") or {}
    post = next(p for p in state["posts"] if p["id"] == "t1")
    assert (staged.get("parts") or post.get("parts") or [staged.get("content") or post["post"]]) == [SHORT]
    assert out.ok and state["posts"][1] == before and "_pending_update:p2" not in state
    assert "post 2" not in out.text.lower() and "280" not in out.text, out.text


async def test_a_three_part_thread_is_made_one_part():
    state = _state([P1, P2, "And keep the link last."])
    ops = [{"op": "merge", "part": 1}, {"op": "merge", "part": 1, "text": SHORT}]
    assert _check(state, _action(ops, True)) == []
    # The same by an edit and two removes.
    removes = [{"op": "edit", "part": 1, "text": SHORT}, {"op": "remove", "part": 3}, {"op": "remove", "part": 2}]
    assert _check(state, _action(removes, True)) == []
    out = await _run(state, _action(ops, True))
    post = next(p for p in state["posts"] if p["id"] == "t1")
    assert out.ok and (post.get("parts") or [post["post"]]) == [SHORT]


def test_a_part_left_standing_over_the_asked_length_is_named():
    state = _state([P1 + " " + P2, "Short."], message="every part under 280 characters")
    edit = _action([{"op": "edit", "part": 2, "text": "Shorter."}], True)
    errors = _check(state, edit)
    assert [(e["code"], [o["part"] for o in e["over"]]) for e in errors] == [("over_asked_cap", [1])]


def test_a_merge_that_fits_the_length_passes():
    assert _check(_state(["One is here.", "Two is here."]), _merge()) == []


# --- written by the agent, counted wrong -------------------------------------------------------------------------------
def test_the_agents_own_text_still_over_is_told_so():
    errors = _check(_state(), _merge((SHORT + " ") * 4, True))
    assert [e["code"] for e in errors] == [STILL_OVER_CODE]
    assert errors[0]["over"][0]["aim"] == 210 and "shortened to about aim" in errors[0]["hint"]


async def _tool(state, *actions):
    ctx = SimpleNamespace(state=state, session=SimpleNamespace(events=[]), invocation_id="i1", function_call_id="c1")
    return await apply_actions(ctx, actions=list(actions), message="On it.", reply_language="English")


async def test_still_over_is_refused_once_and_the_last_round_leaves_it_to_the_cap_step():
    state = _state()
    first = await _tool(state, _merge())
    assert [e["code"] for e in first["errors"]] == ["over_asked_cap"] and BATCH_KEY not in state
    second = await _tool(state, _merge((SHORT + " ") * 4, True))  # the last round: accepted, the cap step cuts it
    assert second.get("status") != "error" and state[BATCH_KEY]["actions"]
    # On the first round it is told; the same on the second passes.
    state = _state()
    over = _merge((SHORT + " ") * 4, True)
    assert [e["code"] for e in (await _tool(state, over))["errors"]] == [STILL_OVER_CODE]
    assert (await _tool(state, over)).get("status") != "error"
    # An unwritten merge stays refused on both: nothing the cap step may cut.
    state = _state()
    await _tool(state, _merge())
    out = await _tool(state, _merge())
    assert [e["code"] for e in out["errors"]] == ["over_asked_cap"] and "ask" in out["message"]


async def test_the_cap_step_cuts_that_text(monkeypatch):
    cut = []

    async def shortened(state, plan, violations):
        cut.extend(v.post_id for v in violations)
        ops = [op.model_copy(update={"content": SHORT}) if op.action == "edit" else op for op in plan.operations]
        return plan.model_copy(update={"operations": ops})

    monkeypatch.setattr(thread_edits, "shortened_plan", shortened)
    state = _state(selected="p2")
    out = await _run(state, _merge((SHORT + " ") * 4, True))
    post = next(p for p in state["posts"] if p["id"] == "t1")
    assert out.ok and cut == ["t1"] and (post.get("parts") or [post["post"]]) == [SHORT]


# --- what hold -----------------------------------------------------------------------------------
def test_no_length_asked_reads_as_before():
    bare = {"kind": "thread", "target": "1", "ops": [{"op": "merge", "part": 1}]}
    errors = _check(_state(message="merge them"), bare)
    assert [e["code"] for e in errors] == ["over_part_cap"] and errors[0]["over"][0]["network"] == "X"
    assert _check(_state(message="merge them"), {**bare, "rewrite": True}) == []


def test_the_users_words_are_kept_without_a_rewrite():
    changed = {"kind": "thread", "target": "1", "ops": [{"op": "edit", "part": 1, "text": SHORT}]}
    assert [e["code"] for e in _check(_state(message="add a link"), changed)] == ["words_changed"]
    # A part within the asked length is not the cap's to reword, beside one merged or not.
    small = ["One is here.", "Two is here."]
    reworded = _action([{"op": "edit", "part": 1, "text": "Uno was there."}, {"op": "remove", "part": 2}])
    assert [e["code"] for e in _check(_state(small), reworded)] == ["words_changed"]


# --- drop_noop_edits ------------------------------------------------------------------------------------------------------
def _plan(*ops):
    return ThreadEditPlan(operations=[ThreadOperation(post_id="t1", **op) for op in ops], char_limit=280,
                          char_limit_quote=QUOTE, length_counts="post_characters", char_limit_post_ids=["t1"])


def test_a_merge_keeps_its_edit_in_v2_and_the_older_graph_drops_it_as_before():
    state = _state(["One is here.", "Two is here."])
    merge = _plan({"action": "edit", "index": 1, "content": "Both are there."}, {"action": "remove", "index": 2})
    assert drop_noop_edits(state, merge) == merge
    alone = _plan({"action": "edit", "index": 1, "content": "Uno was there."})
    assert drop_noop_edits(state, alone).operations == []  # A lone rewording under a bare cap
    older = {k: v for k, v in state.items() if k != NO_REPLAN_KEY}
    assert [op.action for op in drop_noop_edits(older, merge).operations] == ["remove"]


def test_the_older_graphs_length_covers_the_selected_post_then_the_named_then_all():
    from app.agents.graph.pipeline.thread_caps import CapScope, scoped_posts

    def ids(state, *named):
        return [p["id"] for p in scoped_posts(state, CapScope(280, (), named))]

    v2, older = _state(selected="p2"), {k: v for k, v in _state(selected="p2").items() if k != NO_REPLAN_KEY}
    assert ids(v2, "t1") == ["t1"] and ids(v2) == ["p2"]
    assert ids(older, "t1") == ["p2"]
    older["selected_post_id"] = None
    assert ids(older, "t1") == ["t1"] and ids(older) == ["t1", "p2"]


def test_the_plan_names_its_own_post_only_with_a_length():
    action = Batch.model_validate({"actions": [_merge(SHORT, True)]}).actions[0]
    assert thread_plan(action, "t1", TWO)[0]["char_limit_post_ids"] == ["t1"]
    bare = Batch.model_validate({"actions": [{"kind": "thread", "target": "1", "ops": [
        {"op": "merge", "part": 1}]}]}).actions[0]
    assert thread_plan(bare, "t1", TWO)[0]["char_limit_post_ids"] == []
    assert edit_adapters.plan_of.__name__ in edit_adapters.__all__
