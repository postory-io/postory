"""(owner walk): a clear thread ask is never a dead end, and a thread edit that only moves words
between parts carries each network's adapted version, with no writer and no charge.

F1: "merge the last two parts" came to 292 on X's 280; the cap step shortened the merged part, the kept-words guard
then refused the whole edit ("Your thread is unchanged"). Now validate refuses it first (``over_part_cap``) so the
agent asks; a rewrite applies the shortened part; the apply-time backstop names the limit.
F2: "move part 2 to the end" re-adapted Threads and Facebook (2 charged), and each version writer applied the move again
to the moved text (the turn's request rides in its brief), so they came back in the old order. No model is called.
"""

from __future__ import annotations

import asyncio

import pytest

from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.pipeline import edit_versions, thread_edits
from app.agents.graph.pipeline.thread_part_versions import carried_parts
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.shared.constants import NO_REPLAN_KEY
from app.services.sessions.accounts import CONTEXTS_KEY, NETWORK_VERSIONS_KEY
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

X1, TH, FB = "x-1", "threads-1", "facebook-1"
CONTEXTS = {
    TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"},
    FB: {"platform": "facebook", "username": "fb", "text_limit": 5000, "thread_state": "available"},
}
PARTS = ["Alpha one is here.", "Beta two is here.", "Gamma three is here."]
TH_V = ["Alpha one, Threads.", "Beta two, Threads.", "Gamma three, Threads."]


def _state(parts=None, settings=None, message="", **post_extra) -> dict:
    parts = list(parts or PARTS)
    post = {"id": "t1", "post": parts[0], "parts": parts, "is_thread": True, "updated_at": "u0",
            "per_connection_settings": settings if settings is not None else {
                TH: {"target": True, "parts_override": list(TH_V)}, FB: {"target": True}}, **post_extra}
    return {"social_connection_id": X1, "social_connection_platform": "x", "_social_connection_data": {},
            "social_connection_ids": [X1, TH, FB], CONTEXTS_KEY: dict(CONTEXTS), "posts": [post],
            "archived_posts": [], NO_REPLAN_KEY: True, "_turn_message": message}


def _no_writer(monkeypatch):
    def never(ctx, slug):
        async def write(*_a, **_k):
            raise AssertionError("no version writer for a structural thread edit")
        return write
    monkeypatch.setattr(edit_versions, "_model_writer", never)
    monkeypatch.setattr(edit_versions, "_writer_slug", lambda state, post: "sonnet")


def _apply(state, ops, rewrites=False):
    plan = ThreadEditPlan(operations=[ThreadOperation(post_id="t1", **op) for op in ops], rewrites_wording=rewrites)
    return asyncio.run(thread_edits.thread_apply_node(FakeCtx(state), plan)).output


def _version(state, aid=TH):
    return (state["posts"][0]["per_connection_settings"].get(aid) or {}).get("parts_override")


# --- F2: the versions follow the parts -------------------------------------------------------------------------------

@pytest.mark.parametrize("ops, parts, version", [
    ([{"action": "reorder", "order": [1, 3, 2]}], [PARTS[0], PARTS[2], PARTS[1]], [TH_V[0], TH_V[2], TH_V[1]]),
    ([{"action": "remove", "index": 2}], [PARTS[0], PARTS[2]], [TH_V[0], TH_V[2]]),
    ([{"action": "add", "position": 2, "content": "New middle part."}], [PARTS[0], "New middle part.", *PARTS[1:]],
     [TH_V[0], "New middle part.", TH_V[1], TH_V[2]]),
    ([{"action": "edit", "index": 2, "content": f"{PARTS[1]} {PARTS[2]}"}, {"action": "remove", "index": 3}],
     [PARTS[0], f"{PARTS[1]} {PARTS[2]}"], [TH_V[0], f"{TH_V[1]}\n\n{TH_V[2]}"]),
])
def test_a_structural_edit_carries_the_adapted_version_with_no_writer_and_no_charge(monkeypatch, ops, parts, version):
    _no_writer(monkeypatch)
    state = _state(message="Move part 2 to the end")
    out = _apply(state, ops)
    assert out.get("updated"), out
    assert state["posts"][0]["parts"] == parts
    assert _version(state) == version
    assert _version(state, FB) is None  # an account on the shared text stays on it: no new version written
    assert NETWORK_VERSIONS_KEY not in state
    # Undo puts the versions back with the parts (the thread core's history copy holds them).
    from app.agents.tools.post_undo import stage_revert

    assert stage_revert(state, "t1", state["archived_posts"][-1])
    staged = state["_pending_update:t1"]
    assert staged["parts"] == PARTS and staged["per_connection_settings"][TH]["parts_override"] == TH_V


def test_a_version_whose_parts_do_not_match_is_dropped_and_an_own_version_stays(monkeypatch):
    _no_writer(monkeypatch)
    own = ["My own Facebook words."]
    state = _state(settings={TH: {"target": True, "parts_override": ["Two", "parts"]},
                             FB: {"target": True, "parts_override": own}}, own_versions=[FB])
    assert _apply(state, [{"action": "reorder", "order": [2, 1, 3]}]).get("updated")
    assert _version(state) is None  # Threads now takes the shared thread
    assert _version(state, FB) == own


def test_a_rewording_or_a_part_over_a_networks_limit_re_adapts_as_before(monkeypatch):
    calls, briefs = [], []

    def writer(ctx, slug):
        async def write(brief, run_id, target):
            from app.agents.graph.pipeline.schemas import WriterOutput
            calls.append(target.profile.platform)
            briefs.append(brief)
            return WriterOutput(text="A", parts=["Short A.", "Short B."])
        return write
    monkeypatch.setattr(edit_versions, "_model_writer", writer)
    monkeypatch.setattr(edit_versions, "_writer_slug", lambda state, post: "sonnet")
    # An added part longer than Threads' 500 (a Premium X thread): Threads gets its version written.
    state = _state(_social_connection_data={})
    state["_social_connection_data"] = {"verified_type": "blue"}
    assert _apply(state, [{"action": "add", "content": "word " * 130}]).get("updated")
    assert "threads" in calls
    # A plan that rewords: today's re-adapt, from the edited thread without the turn's ask (each version writer
    # applied "remove part 3" again to the thread it had already been applied to).
    calls.clear()
    briefs.clear()
    state = _state(message="Reword part 1 and remove part 3")
    assert _apply(state, [{"action": "edit", "index": 1, "content": "Alpha reworded."},
                          {"action": "remove", "index": 3}], rewrites=True).get("updated")
    assert calls and not any("remove part 3" in b for b in briefs)
    assert "Alpha reworded." in briefs[0]


def test_carried_parts_maps_by_origin_and_gives_up_where_it_cannot():
    old, version = ["A a.", "B b.", "C c."], ["A'", "B'", "C'"]
    assert carried_parts(old, ["C c.", "A a.", "B b."], [3, 1, 2], version) == ["C'", "A'", "B'"]
    # A split: the version cannot be cut where the shared part was.
    assert carried_parts(old, ["A a.", "B", "b.", "C c."], [1, 2, None, 3], version) is None
    # A part this version held as shared takes the new shared text.
    assert carried_parts(old, ["A a.", "B", "b.", "C c."], [1, 2, None, 3], ["A'", "B b.", "C'"]) == \
        ["A'", "B", "b.", "C'"]
    assert carried_parts(old, ["A a."], [1], ["only"]) is None


# --- F1: over a per-part cap is never a dead end ----------------------------------------------------------------------

LONG = ["Commit messages matter for every team that ships code.",
        "Lead with an imperative verb and keep the subject line short so that the history reads like a "
        "changelog and every reviewer can scan it quickly without opening the diff at all.",
        "Use the body to explain why the change was made, since the diff already shows what changed, and "
        "keep one logical change per commit so the message stays honest and easy to revert later on."]


def _merge(rewrite=False):
    return {"kind": "thread", "target": "1", "rewrite": rewrite, "ops": [
        {"op": "edit", "part": 2, "text": f"{LONG[1]} {LONG[2]}"}, {"op": "remove", "part": 3}]}


def test_a_merge_over_xs_cap_is_refused_at_validate_with_the_choice():
    state = _state(LONG, settings={}, message="Merge the last two parts into one")
    errors = check_batch(state, Batch.model_validate({"actions": [_merge()]}).actions, [])
    assert [e["code"] for e in errors] == ["over_part_cap"]
    over = errors[0]["over"]
    assert over[0]["part"] == 2 and over[0]["cap"] == 280 and over[0]["length"] > 280 and over[0]["network"] == "X"
    assert "rewrite true" in errors[0]["hint"] and "keep the parts" in errors[0]["hint"]
    # The user said "yes, shorten it": the same action with rewrite true passes.
    assert check_batch(state, Batch.model_validate({"actions": [_merge(True)]}).actions, []) == []


def _shorten(monkeypatch):
    async def shortened(state, plan, violations):
        ops = [op.model_copy(update={"content": "Lead with an imperative verb; say why in the body."})
               if op.action == "edit" else op for op in plan.operations]
        return plan.model_copy(update={"operations": ops})
    monkeypatch.setattr(thread_edits, "shortened_plan", shortened)


def test_a_merge_with_rewrite_applies_the_shortened_part(monkeypatch):
    _shorten(monkeypatch)
    _no_writer(monkeypatch)
    state = _state(LONG, settings={})
    out = _apply(state, [{"action": "edit", "index": 2, "content": f"{LONG[1]} {LONG[2]}"},
                         {"action": "remove", "index": 3}], rewrites=True)
    assert out.get("updated") and not out.get("error"), out
    assert state["posts"][0]["parts"] == [LONG[0], "Lead with an imperative verb; say why in the body."]


def test_the_apply_backstop_names_the_cap_when_only_the_shortening_changed_words(monkeypatch):
    _shorten(monkeypatch)
    state = _state(LONG, settings={})
    out = _apply(state, [{"action": "edit", "index": 2, "content": f"{LONG[1]} {LONG[2]}"},
                         {"action": "remove", "index": 3}])
    assert out["updated"] == 0
    assert out["error"].startswith("X allows 280 characters per part, and part 2 would be ")
    assert "shorten it" in out["error"] and state["posts"][0]["parts"] == LONG
