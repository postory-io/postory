"""(chat v2, S1): the executor's switches in today's apply nodes, each off when unset.

RUN_SCOPE_KEY prefixes every model child run's id, NO_REPLAN_KEY skips every hidden re-plan
(the path an empty re-plan takes, a reply the user can read), NO_REWRITE_KEY keeps code's
template reply with no model call. Unset, ids and paths are today's. No test calls a model.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph import schedule_reply
from app.agents.graph.pipeline import (
    edit_plan_resolution,
    manage,
    planner,
    schedule,
    schedule_fix_ops,
    schedule_settings,
    thread_edits,
    thread_numbering,
    writers,
)
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.shared.constants import NO_REPLAN_KEY, NO_REWRITE_KEY, RUN_SCOPE_KEY, scoped_run_id
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from app.agents.graph.reply_language import unmark  # code's quote marks


def _never(*_a, **_kw):
    raise AssertionError("a model child run under NO_REPLAN_KEY")


def _ids(ctx: FakeCtx) -> list[tuple]:
    return [(c.get("run_id"), c.get("scope")) for c in ctx.run_calls]


# --- RUN_SCOPE_KEY ---------------------------------------------------------------------------

@pytest.mark.parametrize("scope, expected", [
    (None, "post0-try1"), ("", "post0-try1"), (3, "post0-try1"), ("a2", "a2-post0-try1")])
def test_scoped_run_id_prefixes_only_a_non_empty_string(scope, expected):
    state = {} if scope is None else {RUN_SCOPE_KEY: scope}
    assert scoped_run_id(state, "post0-try1") == expected
    assert scoped_run_id(None, "post0-try1") == "post0-try1"


@pytest.mark.parametrize("scope, expected", [(None, "edit1-try2"), ("a1", "a1-edit1-try2")])
async def test_a_writer_run_takes_the_actions_scope(monkeypatch, scope, expected):
    monkeypatch.setattr(writers, "create_graph_writer", lambda *a, **kw: "writer")
    state = {} if scope is None else {RUN_SCOPE_KEY: scope}
    ctx = FakeCtx(state, responses=[{"posts": [{"content": "Hello"}]}])
    await writers.run_writer_attempt(ctx, "sonnet", "the brief", "edit1-try2", brief_only=True)
    assert _ids(ctx) == [(expected, expected)]


@pytest.mark.parametrize("scope, expected", [(None, "thread-plan-cap1"), ("a3", "a3-thread-plan-cap1")])
async def test_a_thread_replan_takes_the_actions_scope(monkeypatch, scope, expected):
    monkeypatch.setattr(thread_edits, "thread_context_node", lambda ctx, _i: SimpleNamespace(output="ctx"))
    monkeypatch.setattr(thread_edits, "create_thread_planner", lambda: "planner")
    state = {} if scope is None else {RUN_SCOPE_KEY: scope}
    ctx = FakeCtx(state, responses=[None])
    assert await thread_edits._replan(ctx, "feedback", "thread-plan-cap1", "length") is None
    assert _ids(ctx) == [(expected, expected)]


async def test_planner_retries_take_the_scope_and_keep_todays_ids_unset(monkeypatch):
    monkeypatch.setattr(planner, "create_post_planner", lambda: "planner")
    monkeypatch.setattr(edit_plan_resolution, "create_edit_planner", lambda: "planner")
    monkeypatch.setattr(edit_plan_resolution, "edit_planner_payload", lambda state: "payload")
    monkeypatch.setattr(manage, "create_manage_planner", lambda: "planner")
    monkeypatch.setattr(manage, "manage_context_node", lambda ctx, _i: SimpleNamespace(output="payload"))
    for scope, prefix in ((None, ""), ("a4", "a4-")):
        state = {} if scope is None else {RUN_SCOPE_KEY: scope}
        ctx = FakeCtx(state, responses=[None])
        planner.remember_planner_input(ctx.invocation_id, "payload")
        await planner.replan_post_once(ctx)
        await edit_plan_resolution.replan_once(ctx, "feedback")
        await manage._replan_once(ctx)
        assert [r for r, _ in _ids(ctx)] == [f"{prefix}post-plan-retry", f"{prefix}edit-plan-retry",
                                             f"{prefix}manage-plan-retry"]


# --- NO_REPLAN_KEY ---------------------------------------------------------------------------

async def test_no_replan_runs_no_planner_in_any_retry(monkeypatch):
    monkeypatch.setattr(edit_plan_resolution, "edit_planner_payload", _never)
    monkeypatch.setattr(manage, "manage_context_node", _never)
    monkeypatch.setattr(thread_edits, "thread_context_node", _never)
    ctx = FakeCtx({NO_REPLAN_KEY: True}, run_node=_never)
    planner.remember_planner_input(ctx.invocation_id, "payload")
    assert await planner.replan_post_once(ctx) is None
    assert await edit_plan_resolution.replan_once(ctx, "feedback") is None
    assert await manage._replan_once(ctx) is None
    assert await thread_edits._replan(ctx, "feedback", "thread-plan-profile", "profile") is None


async def test_no_replan_an_unparseable_create_plan_says_so(monkeypatch):
    """dispatch's re-plan yields nothing: the turn's unparseable-plan answer, no exception."""
    from app.agents.graph.pipeline import dispatch

    ctx = FakeCtx({NO_REPLAN_KEY: True, "posts": []}, run_node=_never)
    planner.remember_planner_input(ctx.invocation_id, "payload")
    events = [e async for e in dispatch.create_dispatch_node(ctx, "not a plan")]
    assert events[-1].output["error"] == dispatch.UNPARSEABLE_PLAN


async def test_no_replan_an_unparseable_edit_plan_says_so():
    ctx = FakeCtx({NO_REPLAN_KEY: True, "posts": [{"id": "b1", "post": "Hi"}]}, run_node=_never)
    plan, error = await edit_plan_resolution.resolve_edit_plan(ctx, "not a plan")
    assert plan is None and error == edit_plan_resolution.UNPARSEABLE_PLAN


async def test_no_replan_an_unparseable_manage_plan_says_so():
    ctx = FakeCtx({NO_REPLAN_KEY: True, "posts": []}, run_node=_never)
    event = await manage.manage_apply_node(ctx, "not a plan")
    assert event.output["error"] == manage.UNPARSEABLE_PLAN


async def test_no_replan_leaves_a_thread_unrenumbered(monkeypatch):
    post = {"id": "b1", "post": "1/3 one", "thread_parts": ["1/3 one", "2/3 two"]}
    monkeypatch.setattr(thread_numbering, "get_post_by_id", lambda posts, pid: post)
    ctx = FakeCtx({NO_REPLAN_KEY: True, "posts": [post]}, run_node=_never)
    await thread_numbering.renumber_threads(ctx, ["b1"], "stamp")
    assert ctx.run_calls == [] and post["thread_parts"] == ["1/3 one", "2/3 two"]


@pytest.mark.usefixtures("fake_redis")
async def test_no_replan_a_find_finalizes_not_found_without_searching(monkeypatch):
    monkeypatch.setattr(schedule, "run_search", _never)
    state = {NO_REPLAN_KEY: True, "_user_id": "u1", "posts": [], schedule.SCHEDULE_LIST_KEY: []}
    plan = SchedulePlan.model_validate({"operations": [], "find": {"keywords": ["marathon"]}})
    event = await schedule.schedule_apply_node(FakeCtx(state, run_node=_never), plan)
    assert event.actions.route != "FIND"
    assert event.output["error_code"] == "post_not_found"
    assert unmark(event.output["error"]) == "I couldn't find a post with “marathon” on any of your accounts."


@pytest.mark.usefixtures("fake_redis")
async def test_unset_a_find_still_searches_and_goes_back_to_the_planner(monkeypatch):
    monkeypatch.setattr(schedule, "run_search", lambda *a: True)
    state = {"_user_id": "u1", "posts": [], schedule.SCHEDULE_LIST_KEY: []}
    plan = SchedulePlan.model_validate({"operations": [], "find": {"keywords": ["marathon"]}})
    event = await schedule.schedule_apply_node(FakeCtx(state), plan)
    assert event.actions.route == "FIND"


def _refused_settings_turn(monkeypatch, asked: list) -> SchedulePlan:
    """A plan whose one op the network refused (``run_with_fixes`` faked), every pre-step left as is."""
    for name in ("settle_restore_target", "widened", "pick_check", "edit_asked"):
        monkeypatch.setattr(schedule, name, lambda s, p: p)
    for name in ("guessed", "schedulable", "unnamed_post"):
        monkeypatch.setattr(schedule, name, lambda s, p: None)
    monkeypatch.setattr(schedule, "day_choices", lambda s, ops: [])

    async def same(state, plan):
        return plan

    async def refused(ctx, user_id, plan):
        return [{"op": "set_settings", "ok": False, "code": "settings_invalid", "params": {"key": "community_id"},
                 "post_id": None, "session_post_id": "b1", "connection_ids": [], "scheduled_post_ids": []}], {}

    def ask(state, results, saved):
        asked.append(results)
        return True

    monkeypatch.setattr(schedule_settings, "fill_generated", same)
    monkeypatch.setattr(schedule_fix_ops, "run_with_fixes", refused)
    monkeypatch.setattr(schedule_settings, "ask_replan", ask)
    return SchedulePlan.model_validate({"operations": [{"action": "set_settings", "post_id": "b1"}]})


@pytest.mark.usefixtures("fake_redis")
async def test_no_replan_refused_settings_finalize_with_their_refusal(monkeypatch):
    asked: list = []
    plan = _refused_settings_turn(monkeypatch, asked)
    state = {NO_REPLAN_KEY: True, "_user_id": "u1", "posts": [{"id": "b1", "post": "Hi"}]}
    event = await schedule.schedule_apply_node(FakeCtx(state, run_node=_never), plan)
    assert asked == [] and event.actions.route != "FIND" and event.output == {"actions": 1}
    assert [r["code"] for r in state[schedule.TURN_ACTIONS_KEY]] == ["settings_invalid"]

    asked.clear()
    state = {"_user_id": "u1", "posts": [{"id": "b1", "post": "Hi"}]}
    event = await schedule.schedule_apply_node(FakeCtx(state), plan)
    assert len(asked) == 1 and event.actions.route == "FIND"  # unset: today's one replan


# --- NO_REWRITE_KEY --------------------------------------------------------------------------

class _Model:
    def __init__(self):
        self.calls = []

    async def complete_result(self, prompt, **kw):
        self.calls.append(prompt)
        return SimpleNamespace(text="Done — post 1 is scheduled.")


async def test_no_rewrite_keeps_the_template_with_no_model_call(monkeypatch):
    fake = _Model()
    monkeypatch.setattr(schedule_reply, "get_llm_client", lambda: fake)
    state = {"_turn_message": "schedule post 1 at 9", "_turn_tail": ""}
    draft = "Scheduled post 1 for Tue Nov 24, 9:00 on X."
    assert await schedule_reply.written_reply({**state, NO_REWRITE_KEY: True}, branch="schedule", draft=draft,
                                              slots={}, facts=[], uk=False) is None
    assert fake.calls == []
    # Unset: today's one model call.
    await schedule_reply.written_reply(state, branch="schedule", draft=draft, slots={}, facts=[], uk=False)
    assert len(fake.calls) == 1
