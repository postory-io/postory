"""A redo of one post or thread into N says the posts in drafts, all N of them.

"redo it as 2 threads" left both threads in drafts, yet the reply said "Saved it to your drafts.":
the first new thread took the original's draft (``regeneration.carry_entries``) and was written onto
it (``edit_drafts.write_saved_drafts``), so the placement saved one and counted one. The written
draft is counted from the write's own outcome (no live delivery, no placement date), never a word.
"""

from __future__ import annotations

import asyncio

from app.agents.graph.pipeline import create_place as cp
from app.agents.graph.pipeline import edit_drafts
from app.agents.graph.pipeline.create_place import placement_lines
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from tests.support.fakes.graph import FakeCtx

SAVED = "Saved them to your drafts."
ONE = "Saved it to your drafts."
AT = "2030-11-22T09:00:00+00:00"


def _saved(pid: str, at: str | None = None) -> dict:
    return {"op": "place", "code": "draft_saved", "ok": True, "session_post_id": pid, "at": at}


def test_a_redo_into_two_counts_the_draft_it_took_over():
    assert SAVED in placement_lines({"_timezone": "UTC"}, [_saved("p2")], in_drafts=1)


def test_a_plain_create_says_what_it_saved_as_before():
    assert ONE in placement_lines({"_timezone": "UTC"}, [_saved("p1")])
    assert SAVED in placement_lines({"_timezone": "UTC"}, [_saved("p1"), _saved("p2")])


def test_a_one_for_one_redo_adds_no_saved_line():
    assert not [line for line in placement_lines({"_timezone": "UTC"}, [], in_drafts=1) if "drafts" in line]


def test_dated_drafts_keep_their_own_line():
    lines = placement_lines({"_timezone": "UTC"}, [_saved("p2", AT)], in_drafts=1)
    assert lines[0].startswith("Dated 1 draft for the time you asked") and ONE not in lines and SAVED not in lines


def _state(*posts: dict) -> dict:
    state = {"_user_id": "11111111-0000-0000-0000-0000000000ff", "_timezone": "UTC",
             PENDING_CREATED_KEY: {"request": "x", "post_ids": [p["id"] for p in posts], "count": len(posts)}}
    for post in posts:
        state[f"_pending_post:{post['id']}"] = post
    return state


def _carried(**extra) -> dict:
    # A replacement holding its target's draft, behind it (carry_entries).
    return {"id": "p1", "post": "new one", "updated_at": "r2", "saved_draft_id": "d1", "saved_revision": None,
            "placed_at": None, **extra}


def _run(state: dict, monkeypatch, live: list | None = None) -> tuple[list[str], list[str]]:
    placed: list[str] = []

    def fake_write(user_id, snapshot, posts, sink, **_guard):
        if live is not None:
            sink.update({p["id"]: live for p in posts})
        return {p["id"]: ("saved", None) for p in posts}

    def fake_place(user_id, state, posts, placement, verify=None):
        posts = [p for p in posts if not (state.get(f"_pending_post:{p['id']}") or p).get("saved_draft_id")]
        placed.extend(p["id"] for p in posts)
        return [_saved(p["id"]) for p in posts], {p["id"]: f"draft-{p['id']}" for p in posts}, {}

    monkeypatch.setattr(edit_drafts, "_write", fake_write)
    monkeypatch.setattr(cp, "_place", fake_place)
    monkeypatch.setattr("app.services.studio_placement.resolve", lambda state, fields: {"kind": "drafts"})
    state[cp.PLAN_ACTIONS_KEY] = {}
    summary = {"created": len(state[PENDING_CREATED_KEY]["post_ids"]), "notes": []}
    out = asyncio.run(cp.create_place_node(FakeCtx(state=state), summary)).output
    return out.get("notes") or [], placed


def test_the_create_turn_counts_a_redo_into_two(monkeypatch):
    notes, placed = _run(_state(_carried(), {"id": "p2", "post": "second"}), monkeypatch)
    assert placed == ["p2"] and SAVED in notes and ONE not in notes


def test_a_redo_into_two_threads_counts_both(monkeypatch):
    thread = {"parts": ["a", "b"], "content_type": "thread"}
    notes, _ = _run(_state(_carried(**thread), {"id": "p2", "post": "second", **thread}), monkeypatch)
    assert SAVED in notes


def test_a_one_for_one_redo_says_no_saved_line(monkeypatch):
    notes, placed = _run(_state(_carried()), monkeypatch)
    assert placed == [] and ONE not in notes and SAVED not in notes


def test_a_carried_scheduled_draft_is_not_counted_as_in_drafts(monkeypatch):
    from datetime import datetime, timezone

    live = [(datetime(2030, 11, 22, 9, tzinfo=timezone.utc), "acc")]
    notes, _ = _run(_state(_carried(), {"id": "p2", "post": "second"}), monkeypatch, live=live)
    assert ONE in notes and SAVED not in notes and any("stays scheduled" in n for n in notes)


def test_a_carried_dated_draft_is_not_counted_as_in_drafts(monkeypatch):
    notes, _ = _run(_state(_carried(placed_at=AT), {"id": "p2", "post": "second"}), monkeypatch)
    assert ONE in notes and SAVED not in notes


def test_a_plain_create_of_two_is_unchanged(monkeypatch):
    notes, placed = _run(_state({"id": "p1", "post": "one"}, {"id": "p2", "post": "two"}), monkeypatch)
    assert placed == ["p1", "p2"] and SAVED in notes
