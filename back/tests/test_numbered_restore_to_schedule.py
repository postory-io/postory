"""Round 5: "restore post N" the router sent to MANAGE reaches SCHEDULE's restore.

MANAGE's undo brings back the latest archive, and its board list knows only the live post N, so a
"restore post 2" routed there restored the wrong card (one archived after post 2) or answered "no post
with that number". ``archived_refs.restore_of_was_board_post`` reads the plan's fields and the chat's
archived cards (``restore_index``) alone; a bare undo stays MANAGE's.
"""

from __future__ import annotations

import uuid

import pytest

from app.agents.graph.pipeline.archived_refs import PREV_ARCHIVE_REPLY_KEY, restore_of_was_board_post
from app.agents.graph.pipeline.manage import manage_apply_node
from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY
from app.agents.graph.pipeline.schedule_restore_target import RESTORE_BOARD_N_KEY, settle_restore_target
from app.agents.graph.pipeline.schedule_schemas import PostSearch, SchedulePlan
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.usefixtures("fake_redis")

BOARD = [{"id": "p1", "post": "Sourdough"}]
# Two cards that were board post 2 (archived one after another), then post 1 archived last.
ARCHIVED = [
    {"id": "a-roses", "post": "Roses", "archived_at": "2026-11-24T01:00:00", "restore_index": 1},
    {"id": "a-tulips", "post": "Tulips", "archived_at": "2026-11-24T02:00:00", "restore_index": 1},
    {"id": "a-first", "post": "First", "archived_at": "2026-11-24T03:00:00", "restore_index": 0},
]


def _state(archived=ARCHIVED, prev_archive=False) -> dict:
    state = {"posts": list(BOARD), "archived_posts": [dict(a) for a in archived], "selected_post_id": None,
             "_session_id": "t-168", "_user_id": str(uuid.uuid4()), "_turn_message": "restore post 2"}
    if prev_archive:
        state[PREV_ARCHIVE_REPLY_KEY] = True
    return state


def _restore(position, lst="board", earlier=False) -> ManagePlan:
    return ManagePlan(operations=[ManageOperation(action="restore_last", position=position, list=lst,
                                                  earlier_version=earlier)])


@pytest.mark.parametrize("lst", ["board", "archived"])
async def test_restore_post_n_goes_to_schedule(lst):
    state = _state()
    event = await manage_apply_node(FakeCtx(state), _restore(2, lst))
    assert event.actions.route == "SCHEDULE" and state["_turn_intent"] == "SCHEDULE"
    assert state[RESTORE_BOARD_N_KEY] == 2  # the number goes on with it
    assert [a["id"] for a in state["archived_posts"]] == ["a-roses", "a-tulips", "a-first"]  # nothing restored here


@pytest.mark.parametrize("code", ["post_not_found", "out_of_range"])
async def test_a_restore_the_planner_found_no_post_for_goes_to_schedule(code):
    plan = ManagePlan(error="There is no post 2.", error_code=code, error_action="restore_last")
    state = _state()
    event = await manage_apply_node(FakeCtx(state), plan)
    assert event.actions.route == "SCHEDULE" and state[RESTORE_BOARD_N_KEY] is None  # no number to hand on


def test_what_stays_manage():
    state = _state()
    assert restore_of_was_board_post(state, ManagePlan(operations=[ManageOperation(action="restore_last")])) is None
    assert restore_of_was_board_post(state, _restore(2, earlier=True)) is None  # the live post's previous text
    assert restore_of_was_board_post(state, _restore(3)) is None  # no card was board post 3
    assert restore_of_was_board_post(state, _restore(-1)) is None
    assert restore_of_was_board_post(_state(prev_archive=True), _restore(2, "archived")) is None  # the listing's [2]
    assert restore_of_was_board_post(_state(prev_archive=True), _restore(2, "board")) == 2
    assert restore_of_was_board_post(_state(archived=[]), _restore(2)) is None
    snapshot = [{"id": "v1", "post": "old text", "restore_index": 1, "original_post_id": "p1"}]
    assert restore_of_was_board_post(_state(archived=snapshot), _restore(2)) is None  # an edit's snapshot is no card
    no_place = [{"id": "a1", "post": "x", "archived_at": "2026-11-24T01:00:00"}]
    assert restore_of_was_board_post(_state(archived=no_place), _restore(2)) is None
    for code in ("needs_selection", "other"):
        assert restore_of_was_board_post(state, ManagePlan(error="?", error_code=code, error_action="restore_last")) is None
    assert restore_of_was_board_post(state, ManagePlan(error="?", error_code="post_not_found", error_action="archive")) is None
    assert restore_of_was_board_post(state, ManagePlan(operations=[ManageOperation(action="archive", position=2)])) is None


async def test_a_bare_undo_still_runs_restore_last(monkeypatch):
    calls = []

    async def fake_undo(state, post_id=None):
        calls.append(post_id)
        return {"success": True, "line": "Undone: brought back post 1.", "restored_ids": []}

    monkeypatch.setattr("app.agents.graph.pipeline.manage.run_undo", fake_undo)

    async def no_saves(*_a, **_k):
        return []

    monkeypatch.setattr("app.agents.graph.pipeline.manage.restore_saved", no_saves)
    monkeypatch.setattr("app.agents.graph.pipeline.manage.write_saved_drafts", no_saves)
    state = _state()
    event = await manage_apply_node(FakeCtx(state), ManagePlan(operations=[ManageOperation(action="restore_last")]))
    assert event.actions.route != "SCHEDULE" and calls == [None]
    assert event.output["kind"] == "restore_last" and event.output["undo_line"].startswith("Undone")


# --- SCHEDULE's planner planned nothing on a handed-on "restore post 2" ------------------------

_LISTING = [
    {"post_id": "d-live", "kind": "scheduled", "at": "2026-11-27T09:00:00+00:00", "preview": "Basil"},
    {"post_id": "a-roses", "kind": "archived", "at": None, "preview": "Roses", "was_board_n": 2, "chat_archived": True},
    {"post_id": "a-tulips", "kind": "archived", "at": None, "preview": "Tulips", "was_board_n": 2, "chat_archived": True},
]


def _ops(plan):
    return [(o.action, o.list, o.position) for o in plan.operations]


def test_an_empty_plan_on_a_handed_on_restore_restores_that_number():
    state = {"posts": list(BOARD), SCHEDULE_LIST_KEY: _LISTING[:2], RESTORE_BOARD_N_KEY: 2}
    assert _ops(settle_restore_target(state, SchedulePlan())) == [("restore", "calendar", 2)]
    state[SCHEDULE_LIST_KEY] = _LISTING  # two cards were post 2: ask which
    settled = settle_restore_target(state, SchedulePlan())
    assert settled.error_code == "needs_post" and settled.calendar_candidates == [2, 3]


def test_a_plan_that_says_something_keeps_it():
    state = {"posts": list(BOARD), SCHEDULE_LIST_KEY: _LISTING[:2], RESTORE_BOARD_N_KEY: 2}
    for plan in (SchedulePlan(error_code="needs_post", needs_post_action="cancel", candidates=[1]),
                 SchedulePlan(error="Which day?", error_code="other"),
                 SchedulePlan(find=PostSearch(keywords=["roses"]))):
        assert settle_restore_target(state, plan).operations == [], plan
    del state[RESTORE_BOARD_N_KEY]  # not handed on: an empty plan stays empty
    assert settle_restore_target(state, SchedulePlan()).operations == []
