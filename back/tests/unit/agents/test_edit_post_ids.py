"""An edit op's post id off the board is resolved in code.

GPT-6 Luna copied the board's only post UUID with one group altered and the edit
ended "post … not found". No model is called here.
"""

from __future__ import annotations

import logging

import pytest

from app.agents.graph.pipeline.edit_plan_resolution import resolve_edit_plan
from app.agents.graph.pipeline.edit_post_ids import snap_post_ids
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
from tests.support.fakes.graph import FakeCtx

A = "3f2b8c1e-7a4d-4e9b-9c21-5d8e0f6a1b2c"
B = "00000102-0000-4000-8000-000000000102"
A_CORRUPTED = "3f2b8c1e-7a4d-4e9b-1234-5d8e0f6a1b2c"  # one middle group altered
B_CORRUPTED = "00000102-0000-4000-1234-000000000102"


def _state(*ids, **extra):
    return {"posts": [{"id": post_id, "post": f"text {post_id[:4]}"} for post_id in ids],
            "_session_id": "s1", "_user_id": "u1", **extra}


def _plan(*post_ids, **extra):
    return EditPlan(operations=[EditOperation(post_id=post_id, op="polish", instruction="Shorter.")
                                for post_id in post_ids], **extra)


def _ids(plan):
    return [op.post_id for op in plan.operations]


def test_sole_post_takes_a_corrupted_id(caplog):
    with caplog.at_level(logging.WARNING):
        snapped = snap_post_ids(_state(A), _plan(A_CORRUPTED))
    assert _ids(snapped) == [A]
    record = next(r for r in caplog.records if getattr(r, "failure_kind", "") == "edit_post_id_snapped")
    assert (record.returned_post_id, record.resolved_post_id) == (A_CORRUPTED, A)
    assert (record.session_id, record.user_id, record.resolved_via) == ("s1", "u1", "sole_post")


def test_selection_takes_a_corrupted_id_even_when_it_is_closer_to_another_post():
    assert _ids(snap_post_ids(_state(A, B, selected_post_id=A), _plan(B_CORRUPTED))) == [A]


def test_selection_never_yields_to_another_post_when_the_user_named_one():
    """Post 1 selected, "make the second one shorter", post 2's id miscopied: not post 1."""
    plan = _plan(B_CORRUPTED, referenced_position=2)
    assert _ids(snap_post_ids(_state(A, B, selected_post_id=A), plan)) == [B_CORRUPTED]


def test_a_selection_off_the_board_resolves_nothing():
    assert _ids(snap_post_ids(_state(A, selected_post_id="gone"), _plan(A_CORRUPTED))) == [A_CORRUPTED]


def test_two_posts_an_id_one_group_off_post_b_takes_b():
    assert _ids(snap_post_ids(_state(A, B), _plan(B_CORRUPTED))) == [B]


def test_the_named_place_wins_over_the_closest_id():
    assert _ids(snap_post_ids(_state(A, B), _plan(B_CORRUPTED, referenced_position=1))) == [A]


@pytest.mark.parametrize("garbage", ["nonexistent", "11111111-2222-3333-4444-555555555555", ""])
def test_two_posts_a_far_or_garbage_id_stays_for_the_not_found_path(garbage):
    assert _ids(snap_post_ids(_state(A, B), _plan(garbage))) == [garbage]


def test_a_tie_between_two_board_ids_resolves_nothing():
    a, b = "aaaa0000", "bbbb0000"
    assert _ids(snap_post_ids(_state(a, b), _plan("aabb0000"))) == ["aabb0000"]


def test_exact_ids_are_untouched_and_only_the_miscopied_op_moves(caplog):
    plan = _plan(A, B)
    with caplog.at_level(logging.WARNING):
        assert snap_post_ids(_state(A, B), plan) is plan
    assert not caplog.records
    assert _ids(snap_post_ids(_state(A, B), _plan(A, B_CORRUPTED))) == [A, B]


def test_a_translate_op_resolves_to_its_source_post():
    plan = EditPlan(operations=[EditOperation(post_id=A_CORRUPTED, op="translate", instruction="Translate.",
                                              target_language="Spanish")])
    snapped = snap_post_ids(_state(A), plan)
    assert (snapped.operations[0].post_id, snapped.operations[0].op) == (A, "translate")


@pytest.mark.asyncio
async def test_resolve_edit_plan_hands_dispatch_the_board_id():
    ctx = FakeCtx(_state(A), run_node=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no re-plan")))
    plan, error = await resolve_edit_plan(ctx, _plan(A_CORRUPTED))
    assert error is None and _ids(plan) == [A]
