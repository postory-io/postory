"""Pins the defects found reviewing the chat rebuild against reported cases.

Each class is one finding. They are grouped by what the failure cost the user:
an admin-only tool reachable by anyone, a wipe nobody asked for, a cancelled run
that threw away finished drafts, a topic silently swapped for a different one.
"""

from __future__ import annotations

import asyncio

import pytest

from app.agents.graph.pipeline.authorization import (
    ASKS_TO_REPLACE_ALL_KEY,
    offer_archive,
    scope_to_selection,
    wipe_authorized,
)
from app.agents.shared.constants import ARCHIVE_OFFER_KEY, RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.graph.pipeline.turn_notes import soft_accept_notes as _soft_accept_notes
from app.agents.tools.post_core import apply_thread_edit_core
from app.agents.tools.post_core_manage import restore_last_archived_core

pytestmark = pytest.mark.unit


class TestAWipeIsAClickNeverText:
    """`archive_all` is chosen by a planner that reads post bodies and extracted
    page content, and the user's own message may be a pasted draft. A plan is a
    suggestion and no text authorizes a wipe: only the Recreate button does.
    A typed request gets the offer button."""

    def test_no_message_authorizes_a_wipe(self):
        assert not wipe_authorized({"_turn_message": "delete all of them, start over"})

    def test_the_recreate_button_with_no_selection_does(self):
        assert wipe_authorized({TURN_INTENT_KEY: RECREATE_INTENT})

    def test_the_recreate_button_on_a_selected_post_means_that_post(self):
        assert not wipe_authorized({TURN_INTENT_KEY: RECREATE_INTENT, "selected_post_id": "p1"})

    def test_the_offer_shows_only_when_the_router_read_a_replace_all_request(self):
        state = {ASKS_TO_REPLACE_ALL_KEY: False}
        assert offer_archive(state, ["p1", "p2"], "create") == 0
        assert ARCHIVE_OFFER_KEY not in state
        state.update({ASKS_TO_REPLACE_ALL_KEY: True, "posts": [{"id": "p1", "post": "one"}, {"id": "p2", "post": "two"}]})
        assert offer_archive(state, ["p1", "p2"], "create") == 2
        offer = state[ARCHIVE_OFFER_KEY]
        assert offer["kind"] == "create" and offer["offer_id"]
        assert [(p["session_post_id"], p["preview"]) for p in offer["posts"]] == [("p1", "one"), ("p2", "two")]

    def test_an_empty_board_has_nothing_to_offer(self):
        state = {ASKS_TO_REPLACE_ALL_KEY: True}
        assert offer_archive(state, [], "manage") == 0


class TestASelectionScopesDestructiveWork:
    """A bare command with a post selected means THAT post. A planner handed the
    whole board sometimes answered by touching all of them."""

    class Op:
        def __init__(self, post_id):
            self.post_id = post_id

    def _scope(self, state, ids):
        ops = [self.Op(i) for i in ids]
        return [op.post_id for op in scope_to_selection(state, ops, lambda o: o.post_id, branch="t")]

    def _scope_q(self, state, ids, quote):
        ops = [self.Op(i) for i in ids]
        return [op.post_id for op in scope_to_selection(
            state, ops, lambda o: o.post_id, branch="t", target_quote=quote)]

    @pytest.mark.parametrize("message,quote", [
        ("remove all of them", "all of them"),
        ("видали перший і другий", "перший і другий"),
    ])
    def test_a_quoted_target_lifts_the_scope(self, message, quote):
        state = {"selected_post_id": "a", "_turn_message": message}
        assert self._scope_q(state, ["a", "b", "c"], quote) == ["a", "b", "c"]

    def test_a_target_quote_not_in_the_message_keeps_the_scope(self):
        state = {"selected_post_id": "a", "_turn_message": "remove it"}
        assert self._scope_q(state, ["a", "b", "c"], "all of them") == ["a"]

    def test_no_target_quote_stays_on_the_selection(self):
        state = {"selected_post_id": "a", "_turn_message": "remove all of them"}
        assert self._scope(state, ["a", "b", "c"]) == ["a"]


class TestARecreateIsMeasuredAgainstWhatItReplaced:
    """A single-post recreate fans out one writer, so there is no sibling to
    clash with — the guard has to remember the post being thrown away."""

    def test_reprinting_the_replaced_post_is_rejected(self, monkeypatch):
        from tests.support.fakes.graph import stub_batch_guard_embeddings
        from app.agents.graph.pipeline.post_runs import BatchGuard

        stub_batch_guard_embeddings(monkeypatch)
        old = "Pricing pages convert better when the plan names describe outcomes."
        guard = BatchGuard(replaced=[old])
        assert asyncio.run(guard.claim(old)) == old

    def test_a_genuinely_different_post_is_accepted(self, monkeypatch):
        from tests.support.fakes.graph import stub_batch_guard_embeddings
        from app.agents.graph.pipeline.post_runs import BatchGuard

        stub_batch_guard_embeddings(monkeypatch)
        guard = BatchGuard(replaced=["Pricing pages convert better with outcome names."])
        assert asyncio.run(guard.claim("Cold email dies when your opening line is about you.")) is None


class TestUndoingAWholeThreadRewriteGetsTheOriginalBack:
    """Every part edit archived the thread as it stood at that moment, so a
    three-part rewrite left three snapshots and undo rewound to a half-edited
    version the user had never seen."""

    def _state(self):
        return {
            "posts": [{
                "id": "t1", "post": "one", "parts": ["one", "two", "three"],
                "is_thread": True, "created_at": "2026-01-01T00:00:00",
            }],
            "archived_posts": [],
        }

    def test_one_turn_leaves_one_snapshot(self):
        state = self._state()
        stamp = "2026-08-05T10:00:00+00:00"
        apply_thread_edit_core(state, "t1", ["A", "two", "three"], "edit_thread_part", [], stamp)
        apply_thread_edit_core(state, "t1", ["A", "B", "three"], "edit_thread_part", [], stamp)
        apply_thread_edit_core(state, "t1", ["A", "B", "C"], "edit_thread_part", [], stamp)
        assert len(state["archived_posts"]) == 1

    def test_undo_returns_the_thread_the_user_actually_had(self):
        state = self._state()
        stamp = "2026-08-05T10:00:00+00:00"
        for parts in (["A", "two", "three"], ["A", "B", "three"], ["A", "B", "C"]):
            apply_thread_edit_core(state, "t1", parts, "edit_thread_part", [], stamp)

        restore_last_archived_core(state)

        restored = [p for p in state["posts"] if p.get("original_post_id") == "t1"]
        assert restored and restored[0]["parts"] == ["one", "two", "three"]

    def test_without_a_stamp_each_call_still_snapshots(self):
        """Single-operation callers keep their per-call history."""
        state = self._state()
        apply_thread_edit_core(state, "t1", ["A", "two", "three"], "edit_thread_part", [])
        apply_thread_edit_core(state, "t1", ["A", "B", "three"], "edit_thread_part", [])
        assert len(state["archived_posts"]) == 2


class TestAKeptPostSaysWhatItCouldNotMeet:
    """`run_one_post` keeps a post that ran out of retries on a contract it could
    not satisfy — better than a gap — but the note was dropped and the turn said
    only "Created!"."""

    def test_a_soft_accepted_thread_is_reported(self):
        notes = _soft_accept_notes([{"success": True, "note": "part count differs from requested"}])
        assert len(notes) == 1

    def test_one_line_per_distinct_contract_not_per_post(self):
        results = [{"success": True, "note": "option overlaps a sibling"}] * 3
        assert len(_soft_accept_notes(results)) == 1

    def test_a_clean_batch_says_nothing(self):
        assert _soft_accept_notes([{"success": True, "post_id": "p1"}]) == []
