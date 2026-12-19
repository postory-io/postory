"""One idea per post in place of the shape slots.

No model call: the planner and the writers are scripted, the embeddings faked.
"""

import json

import pytest

from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, ApplyActionsTool, apply_actions
from app.agents.graph.agent_v2.validate import IDEAS_CODE, check_create
from app.agents.graph.pipeline import planner, planner_prompt, post_ideas
from app.agents.graph.pipeline.angles import is_near_duplicate
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.create_place import _POST_PROMPTS, PLAN_ACTIONS_KEY
from app.agents.graph.pipeline.planner import normalize_plan, remember_planner_input
from app.agents.graph.pipeline.post_runs import BatchGuard
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.shared.constants import NO_REPLAN_KEY, TURN_INTENT_KEY
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_dispatch_node import (  # noqa: F401
    _offline_batch_guard, _pinned_model_config, _run, _state, _summary,
)
from tests.test_recreate_language_slot import TOPIC_BOARD, _recorder, _x_state

IDEAS = ["boredom makes deep work possible", "a meeting costs a day", "one open tab at a time"]
PLAN = {"brief": "focus", "count": 3, "count_explicit": True}


class TestTheWritersIdeas:
    async def test_each_writer_gets_its_own_idea_and_no_shape(self, monkeypatch):
        calls = _recorder(monkeypatch)
        state = _state()
        assert _summary(await _run(FakeCtx(state), {**PLAN, "angles": IDEAS}))["created"] == 3
        for call, idea in zip(calls, IDEAS):
            assert f"## This post's idea\n{idea}\n" in call["brief"]
            assert "Required shape" not in call["brief"] and "assigned angle" not in call["brief"]
            assert sum(i in call["brief"] for i in IDEAS) == 1
            assert isinstance(call["guard"], BatchGuard)

    @pytest.mark.parametrize("angles", [[], IDEAS[:2], [IDEAS[0], IDEAS[0].upper(), IDEAS[2]]])
    async def test_missing_short_or_repeated_ideas_ask_the_planner_once_more(self, monkeypatch, angles):
        calls = _recorder(monkeypatch)
        state = _state()
        # Only its ideas are read: its other count and brief are not.
        ctx = FakeCtx(state, responses=[PostPlan(brief="another", count=5, angles=IDEAS)])
        remember_planner_input("inv-1", "PAYLOAD")
        assert _summary(await _run(ctx, {**PLAN, "angles": angles}))["created"] == 3
        (retry,) = ctx.run_calls
        assert retry["node_input"] == "PAYLOAD" + post_ideas.ideas_feedback(3)
        assert [i for c in calls for i in IDEAS if i in c["brief"]] == IDEAS
        assert all("another" not in c["brief"] for c in calls)
        assert len(state[PLAN_ACTIONS_KEY][_POST_PROMPTS]) == 3  # image prompts read them too
        assert planner._PLANNER_INPUTS.get("inv-1") is None

    @pytest.mark.parametrize("again", [PostPlan(brief="x", angles=["one"]), RuntimeError("provider down")])
    async def test_none_again_the_writers_run_on_the_topic_and_the_guard(self, monkeypatch, again):
        calls = _recorder(monkeypatch)
        ctx = FakeCtx(_state(), responses=[again])
        remember_planner_input("inv-1", "PAYLOAD")
        assert _summary(await _run(ctx, {**PLAN, "angles": IDEAS[:2]}))["created"] == 3
        assert all("This post's idea" not in c["brief"] and c["guard"] for c in calls)

    async def test_a_chat_v2_action_is_never_re_planned(self, monkeypatch):
        _recorder(monkeypatch)
        ctx = FakeCtx(_state(**{NO_REPLAN_KEY: True}))
        remember_planner_input("inv-1", "PAYLOAD")
        assert _summary(await _run(ctx, PLAN))["created"] == 3
        assert ctx.run_calls == []

    @pytest.mark.parametrize("plan", [
        {"brief": "x", "count": 1, "count_explicit": True},
        {**PLAN, "post_topics": ["roses", "tea", "bread"]},
        {**PLAN, "sub_mode": "FORMAT", "source_text": "my text"},
    ])
    async def test_a_lone_post_own_subjects_and_a_format_ask_for_none(self, plan, monkeypatch):
        _recorder(monkeypatch)
        monkeypatch.setattr(post_ideas, "replan_ideas", pytest.fail)
        ctx = FakeCtx(_state())
        remember_planner_input("inv-1", "PAYLOAD")
        await _run(ctx, plan)
        assert not any(str(c["node_input"]).startswith("PAYLOAD") for c in ctx.run_calls)

    async def test_the_faithful_first_post_keeps_the_users_text(self, monkeypatch):
        calls = _recorder(monkeypatch)
        text = "I stopped checking email before noon and my mornings came back."
        state = _state(_turn_message=f"3 posts from my thoughts: {text}")
        await _run(FakeCtx(state), {**PLAN, "sub_mode": "FROM_TEXT", "source_text": text, "angles": IDEAS})
        assert "This post's idea" not in calls[0]["brief"] and IDEAS[0] not in calls[0]["brief"]
        assert IDEAS[1] in calls[1]["brief"] and IDEAS[2] in calls[2]["brief"]

    async def test_a_second_language_gets_the_same_ideas(self, monkeypatch):
        calls = _recorder(monkeypatch)
        state = _state(language=[{"name": "English"}, {"name": "Polish"}])
        await _run(FakeCtx(state), {"brief": "focus", "count": 2, "count_explicit": True, "angles": IDEAS[:2]})
        assert [next(i for i in IDEAS if i in c["brief"]) for c in calls] == [*IDEAS[:2], *IDEAS[:2]]

    def test_the_post_format_wins_over_the_idea(self):
        state = _state(post_type={"slug": "one_liner", "name": "One-Liner"})
        norm = normalize_plan(state, PostPlan(**PLAN, count_quote=state["_turn_message"], angles=IDEAS))
        brief = build_brief(state, norm, 1, 3, None, IDEAS[1], "", "", "")
        assert "Post format: One-Liner" in brief
        assert "within the post format in Session config, which wins over the idea" in brief
        state["post_type"] = None
        assert "wins over the idea" not in build_brief(
            state, normalize_plan(state, PostPlan(**PLAN, angles=IDEAS)), 1, 3, None, IDEAS[1], "", "", "")


class TestRecreate:
    async def test_no_recreate_takes_an_idea_or_a_shape(self, monkeypatch):
        calls = _recorder(monkeypatch)
        plan = {"brief": "coffee", "angles": IDEAS}
        for selected, posts in ((None, 5), ("t3", 1), ("t4", 1)):  # the board, a post, a thread
            calls.clear()
            state = _x_state(TOPIC_BOARD, selected_post_id=selected)
            assert _summary(await _run(FakeCtx(state), plan))["created"] == posts
            for call in calls:
                assert "Recreate the post in" in call["brief"] and isinstance(call["guard"], BatchGuard)
                assert "Required shape" not in call["brief"] and not any(i in call["brief"] for i in IDEAS)

    async def test_three_presses_on_one_post_never_return_an_earlier_text(self):
        """Each press's writer answers first with a text the user already had; the guard sends it back."""
        first = "Meetings cost a whole day when nobody writes the question down first."
        second = "Nobody writes anything before the call, so the calendar eats the afternoon."
        third = "Ask for one line of text up front and half of your week's calls vanish."
        fourth = "A shared doc beats thirty minutes of talking past each other, every time."
        state = _x_state([{"id": "a", "post": first, "created_at": "2026-11-30", "updated_at": "2026-11-30"}],
                         selected_post_id="a")

        async def press(*answers):
            ctx = FakeCtx(state, responses=[json.dumps({"text": t, "parts": None}) for t in answers])
            assert _summary(await _run(ctx, {"brief": "Recreate"}))["created"] == 1
            (key,) = [k for k, v in state.items() if k.startswith("_pending_post:") and v]
            post = state.pop(key)
            state["posts"], state["selected_post_id"] = [post], post["id"]
            state["_selection_replace_pending"] = False
            return post, ctx

        post, _ = await press(second)
        assert post["version_of"] == "a"
        post, ctx = await press(first, third)      # the first version again: an earlier one
        assert post["post"] == third and len(ctx.run_calls) == 2
        retry = str(ctx.run_calls[1]["node_input"])
        assert "reprint of a version of it" in retry and first in retry and second in retry
        assert "required shape" not in retry
        post, ctx = await press(second, fourth)
        assert (post["post"], post["version_of"], len(ctx.run_calls)) == (fourth, "a", 2)

    async def test_a_recreate_by_name_is_guarded_and_a_boards_posts_keep_their_own_lines(self, monkeypatch):
        from app.agents.graph.pipeline.regeneration import REGENERATE_IDS_KEY

        calls = _recorder(monkeypatch)
        board = TOPIC_BOARD[:2]
        state = _x_state(board, message="recreate post 2", button=False)
        state[REGENERATE_IDS_KEY] = [board[1]["id"]]
        state.pop(TURN_INTENT_KEY, None)
        await _run(FakeCtx(state), {"brief": "x", "redo_kind": "new_versions"})
        assert calls[0]["guard"].is_replaced(board[1]["post"])

    def test_the_versions_of_a_post_are_its_line_and_its_history(self):
        state = {"archived_posts": [
            {"id": "a", "post": "one"}, {"id": "b", "post": "two", "version_of": "a"},
            {"id": "h", "post": "two before its edit", "original_post_id": "b"},
            {"id": "n", "post": "three before its edit", "original_post_id": "c"},
            {"id": "z", "post": "another post's"}, {"id": "y", "post": "three", "version_of": "a"}]}
        assert post_ideas.earlier_versions(state, [{"id": "c", "post": "three", "version_of": "a"}]) == [
            "one", "two", "three before its edit"]

    def test_a_board_stamps_each_new_post_with_its_own_line(self):
        state = {"_pending_post:x": {"id": "x"}, "_pending_post:y": {"id": "y"}}
        norm = normalize_plan(_x_state(TOPIC_BOARD[:2]), PostPlan(brief="Recreate"))
        before = {"p": {"id": "p"}, "q": {"id": "q", "version_of": "root"}}
        post_ideas.stamp_versions(state, norm, [{"success": True, "post_id": "x"}, {"success": True, "post_id": "y"}],
                                  before, ["p", "q"])
        assert state["_pending_post:x"]["version_of"] == "p" and state["_pending_post:y"]["version_of"] == "root"


class TestVersionsAreHeldApart:
    # Invented pair measuring 0.19 on words: one frame and order of ideas, synonyms here and there.
    OLD = ("Quiet mornings don't create focus. They create a desk full of tabs that never close.\n\n"
           "Put the phone in a drawer. The people who need you will call again before noon, and the ones who don't "
           "already found another way.\n\nYour attention is the one thing you can't get back.")
    NEAR = ("Quiet mornings don't build focus. They build a desk full of tabs that were never going to close.\n\n"
            "Put the phone somewhere else. The people who need you will call again, and the rest "
            "already found another way.\n\nAttention spent on noise doesn't come back.")
    FRESH = "Noon is when my best sentence shows up. Guard the two hours before it like a paid meeting."

    async def test_a_recreate_refuses_a_version_a_batch_would_keep(self):
        assert not is_near_duplicate(self.NEAR, self.OLD)
        assert await BatchGuard(semantic=False, replaced=[self.OLD], earlier=[]).claim(self.NEAR) == self.OLD
        assert await BatchGuard(semantic=False, replaced=[], earlier=[self.OLD]).claim(self.NEAR) == self.OLD
        assert await BatchGuard(semantic=False, replaced=[self.OLD], earlier=[]).claim(self.FRESH) is None

    async def test_a_turn_that_is_no_recreate_keeps_the_batch_threshold(self):
        assert await BatchGuard(semantic=False, replaced=[self.OLD]).claim(self.NEAR) is None

    async def test_the_feedback_names_the_clash_as_a_version(self):
        guard = BatchGuard(semantic=False, replaced=["A"], earlier=[self.OLD])
        text = guard.feedback(self.OLD)
        assert "reprint of a version" in text and self.OLD[:40] in text and "shape" not in text


def test_a_siblings_clash_is_told_with_no_shape():
    text = BatchGuard().feedback("Meetings cost a day.")
    assert "Meetings cost a day." in text and "shape" not in text


class TestHome:
    MESSAGE = "напиши 3 пости про фокус"

    def _errors(self, **fields):
        action = CreateAction.model_validate({
            "kind": "create", "brief": "focus", "count": 3, "count_quote": "3 пости", **fields})
        return [(e["field"], e["code"]) for e in check_create({"_turn_message": self.MESSAGE, "posts": []}, 1, action, [])]

    def test_several_posts_on_one_subject_need_one_idea_each(self):
        needed = [("angles", IDEAS_CODE)]
        assert self._errors() == needed
        assert self._errors(angles=IDEAS[:2]) == needed
        assert self._errors(angles=[IDEAS[0], IDEAS[0], IDEAS[1]]) == needed
        assert self._errors(post_topics=["roses", "tea"]) == needed
        assert self._errors(angles=IDEAS) == []
        assert self._errors(post_topics=["roses", "tea", "bread"]) == []
        assert self._errors(count=1, count_quote="") == []

    def test_a_redo_a_format_and_a_post_per_photo_need_none(self):
        for fields in ({"replaces": ["1"]}, {"source": "format", "my_text": "фокус"}, {"photos_each": True}):
            assert ("angles", IDEAS_CODE) not in self._errors(**fields)

    def test_the_declaration_names_the_ideas(self):
        actions = json.dumps(ApplyActionsTool()._get_declaration().parameters_json_schema["properties"]["actions"])
        assert "Several posts on one subject: one distinct idea each, what it says (never its form)" in actions
        assert "angle" not in CreateAction.model_fields["angles"].description

    async def test_the_agent_fixes_once_then_the_posts_are_written_without_them(self):
        from types import SimpleNamespace

        state = {"_turn_message": self.MESSAGE, "posts": []}
        ctx = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c",
                              session=SimpleNamespace(events=[]))
        actions = [{"kind": "create", "brief": "focus", "count": 3, "count_quote": "3 пости"}]
        first = await apply_actions(ctx, actions, "On it.", "Ukrainian")
        assert first["status"] == "error" and [e["code"] for e in first["errors"]] == [IDEAS_CODE]
        assert (await apply_actions(ctx, actions, "On it.", "Ukrainian"))["status"] == "ok"
        assert state[BATCH_KEY]["actions"][0]["count"] == 3


class TestTheOldPlanner:
    def _instruction(self):
        from types import SimpleNamespace

        return planner_prompt.planner_instruction(SimpleNamespace(state={}))

    def test_it_is_told_of_ideas_and_its_schema_too(self):
        text = self._instruction()
        assert "one\ndistinct IDEA per post" in text and "structural shape" not in text
        assert text.count("## angles\n") == 1 and "## post_topics" in text
        schema = planner.create_post_planner().output_schema
        assert schema.model_fields["angles"].description == post_ideas.PLAN_FIELD
        assert list(schema.model_fields) == list(PostPlan.model_fields)

    def test_an_idea_never_invents_a_cause_of_the_creators_result(self):
        for rule in ("why or how\ntheir result happened", "Never its form", "stance, plans and promises"):
            assert rule in self._instruction()
        assert "It adds no fact" in post_ideas.idea_section("x", False)
