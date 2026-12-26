"""A redo asked onto the calendar whose replaced post is saved already.

"Rewrite post 2 and schedule it for Friday 9:00" on a saved post put the new text on its draft and dropped the
time: a post that took a draft over is never placed again. The create is refused with the way that works, a
``schedule`` of the new post; a time per post stays with its own post; a date not taken is said.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.apply_tool import apply_actions
from app.agents.graph.agent_v2.validate import check_batch, saved_states
from app.agents.graph.pipeline import create_place, edit_drafts
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from tests.support.fakes.graph import FakeCtx

USER = "11111111-0000-0000-0000-0000000000ff"
FRIDAY = {"where": "at", "publish": True, "at": ["2030-01-11T09:00"]}
SLOT = {"where": "free_slots", "publish": True}


@pytest.fixture(autouse=True)
def drafts(monkeypatch):
    """Each saved draft's state on the calendar, by draft id; a plain draft unless a test says otherwise."""
    states: dict = {}

    def read_board(state):
        return {"placements": {p["id"]: states.get(p["saved_draft_id"], {"state": "draft_saved"})
                               for p in state["posts"]}}

    monkeypatch.setattr("app.services.sessions.board_view.read_board", read_board)
    return states


def _board(*saved: str) -> dict:
    """A chat with p1, p2, p3 on its board, whose ``saved`` ones hold a draft (``d1`` is p1's)."""
    posts = [{"id": pid, "post": pid, **({"saved_draft_id": f"d{pid[1]}"} if pid in saved else {})}
             for pid in ("p1", "p2", "p3")]
    return {"_user_id": USER, "posts": posts}


def _errors(actions: list[dict], *saved: str) -> list[dict]:
    """The refusals on :func:`_board`, the drafts' states read first as ``apply_actions`` does."""
    state, batch = _board(*saved), Batch.model_validate({"actions": actions})
    return check_batch(state, batch.actions, [], states=asyncio.run(saved_states(state, batch.actions)))


def _redo(*refs: str, place: dict | None = None, **extra) -> dict:
    return {"kind": "create", "brief": "rewrite it", "replaces": list(refs), "count": len(refs), "place": place, **extra}


def _codes(errors: list[dict]) -> list[tuple]:
    return [(e["action"], e["field"], e["code"]) for e in errors]


@pytest.mark.parametrize("place", [FRIDAY, SLOT])
def test_a_saved_draft_is_scheduled_by_its_own_action(place):
    errors = _errors([_redo("2", place=place)], "p2")
    assert _codes(errors) == [(1, "place", "takes_saved_draft")]
    assert "op schedule" in errors[0]["hint"] and "op next_slot" in errors[0]["hint"]


def test_the_way_the_refusal_names_passes():
    """The retry never loops."""
    schedule = {"kind": "schedule", "op": "schedule", "targets": ["$1"], "at": "2030-01-11T09:00"}
    assert _errors([_redo("2"), schedule], "p2") == []
    assert _errors([_redo("2"), {**schedule, "op": "next_slot", "at": ""}], "p2") == []
    assert _errors([_redo("1"), schedule, _redo("2"), {**schedule, "targets": ["$3"]}], "p1", "p2") == []


@pytest.mark.parametrize("place", [
    None, {"where": "drafts"}, {"where": "drafts", "publish": True}, {**FRIDAY, "publish": False},
    {**SLOT, "publish": False}])
def test_a_place_that_schedules_nothing_passes(place):
    assert _errors([_redo("2", place=place)], "p2") == []


def test_an_unsaved_post_keeps_its_place():
    assert _errors([_redo("2", place=FRIDAY)], "p1") == []
    assert _errors([{"kind": "create", "brief": "new", "place": FRIDAY}], "p1") == []


@pytest.mark.parametrize("read", [{"state": "published"}, {"state": "publishing"}, {"state": "failed"}, "gone"])
def test_a_draft_the_new_version_never_takes_over_keeps_the_place(drafts, read):
    drafts["d2"] = read
    assert _errors([_redo("2", place=FRIDAY)], "p2") == []


def test_a_deck_takes_no_draft_over_so_it_keeps_its_place():
    assert _errors([_redo("2", place=FRIDAY, slides=4)], "p2") == []


def test_a_scheduled_post_asked_for_the_next_free_slot_is_never_sent_to_next_slot(drafts):
    """``next_slot`` on a queued post answers already_scheduled and moves nothing."""
    drafts["d2"] = {"state": "scheduled"}
    errors = _errors([_redo("2", place=SLOT)], "p2")
    assert _codes(errors) == [(1, "place", "takes_scheduled_post")]
    assert "exact at" in errors[0]["hint"] and "keeps its time" in errors[0]["hint"]
    assert "op next_slot for a free slot" not in errors[0]["hint"]


def test_two_saved_posts_on_two_days_are_scheduled_one_by_one(drafts):
    drafts["d2"] = {"state": "scheduled"}
    place = {**FRIDAY, "at": ["2030-01-07T09:00", "2030-01-08T09:00"]}
    errors = _errors([_redo("1", "2", place=place)], "p1", "p2")
    assert _codes(errors) == [(1, "place", "takes_saved_posts")]
    assert errors[0]["saved"] == ["1", "2"] and errors[0]["scheduled"] == ["2"]
    assert "one create per post" in errors[0]["hint"]


def test_a_saved_and_an_unsaved_post_together():
    errors = _errors([_redo("1", "2", place=FRIDAY)], "p2")
    assert _codes(errors) == [(1, "place", "takes_saved_posts")] and errors[0]["saved"] == ["2"]


def test_three_made_one_is_one_post():
    errors = _errors([{**_redo("1", "2", "3", place=FRIDAY), "count": 1, "combine": True}], "p2")
    assert _codes(errors) == [(1, "place", "takes_saved_draft")]


def test_a_read_that_fails_still_refuses(monkeypatch):
    def down(_state):
        raise RuntimeError("no database")

    monkeypatch.setattr("app.services.sessions.board_view.read_board", down)
    assert _codes(_errors([_redo("2", place=FRIDAY)], "p2")) == [(1, "place", "takes_saved_draft")]


@pytest.mark.parametrize("saved, codes", [("p2", ["takes_scheduled_post"]), ("p1", [])])
async def test_the_board_is_read_off_the_event_loop_and_only_for_a_saved_post(monkeypatch, saved, codes):
    """The chat worker's loop serves every other chat: ``apply_actions`` never waits on the database there."""
    threads: list[int] = []

    def read_board(state):
        threads.append(threading.get_ident())
        return {"placements": {p["id"]: {"state": "scheduled"} for p in state["posts"]}}

    monkeypatch.setattr("app.services.sessions.board_view.read_board", read_board)
    tc = SimpleNamespace(state=_board(saved), invocation_id="i1", function_call_id="c1",
                         session=SimpleNamespace(events=[]))
    answer = await apply_actions(tc, [_redo("2", place=FRIDAY)], "Rewriting it.", "English")
    assert [e["code"] for e in answer.get("errors") or []] == codes
    assert len(threads) == len(codes) and threading.get_ident() not in threads


# --- the placing itself ------------------------------------------------------------------------- #
def _staged(*posts: dict) -> dict:
    return {"_user_id": USER, "_timezone": "UTC",
            PENDING_CREATED_KEY: {"request": "x", "post_ids": [p["id"] for p in posts], "count": len(posts)},
            **{f"_pending_post:{p['id']}": p for p in posts}}


@pytest.mark.parametrize("times, left", [(["mon", "tue", "wed"], ["mon", "wed"]), (["mon", "tue"], ["mon", None])])
def test_a_listed_time_stays_with_its_own_post(monkeypatch, times, left):
    """Post 2 is on its saved draft: post 3 never takes its Tuesday."""
    seen: dict = {}

    def place(db, user, state, posts, placement, verify=None):
        seen.update(posts=[p["id"] for p in posts], times=placement["times"])
        return [], {}

    db = SimpleNamespace(get=lambda *_a: object(), close=lambda: None)
    monkeypatch.setattr("app.database.SessionLocal", lambda: db)
    monkeypatch.setattr("app.services.studio_placement.place", place)
    monkeypatch.setattr("app.services.studio_plan.chat_connections", lambda *_a: [])
    monkeypatch.setattr("app.services.studio_plan.in_account_order", lambda *_a: [])
    monkeypatch.setattr("app.agents.tools.in_progress.set_acting", lambda *_a: None)
    monkeypatch.setattr("app.agents.tools.in_progress.add_in_progress_action", lambda *_a: None)
    posts = [{"id": "n1", "post": "a"}, {"id": "n2", "post": "b", "saved_draft_id": "d2"}, {"id": "n3", "post": "c"}]
    placement = {"kind": "schedule_at", "at": "mon", "times": times, "source": "plan"}
    create_place._place(USER, _staged(*posts), posts, placement)
    assert seen == {"posts": ["n1", "n3"], "times": left}
    assert placement["times"] == times


@pytest.mark.parametrize("placement, said", [
    ({"kind": "free_slots", "source": "plan"}, True), ({"kind": "dated_draft", "source": "plan"}, True),
    ({"kind": "drafts", "source": "plan"}, False), ({"kind": "free_slots", "source": "default"}, False)])
async def test_a_date_not_taken_is_said(monkeypatch, placement, said):
    async def written(state, in_drafts=None):
        return []

    monkeypatch.setattr(edit_drafts, "write_saved_drafts", written)
    monkeypatch.setattr(create_place, "_place", lambda *_a, **_k: ([], {}, {}))
    monkeypatch.setattr("app.services.studio_placement.resolve", lambda state, fields: placement)
    state = _staged({"id": "n1", "post": "a", "saved_draft_id": "d1", "created_at": "1"})
    state[create_place.PLAN_ACTIONS_KEY] = {}
    event = await create_place.create_place_node(FakeCtx(state), {"created": 1, "notes": []})
    line = "Post 1 kept its saved draft, and its date was not changed."
    assert (line in (event.output.get("notes") or [])) is said
