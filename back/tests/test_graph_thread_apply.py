"""Graph engine: thread_apply_node operation ordering.

Every op's indices/positions reference the thread AS THE PLANNER SAW IT
(the original part order). Length-changing and order-changing ops shift
positions, so the apply node must sequence and translate them so that
original indices stay meaningful.
"""

import asyncio

import pytest

from app.agents.graph.pipeline.edit_planner_recovery import edit_planner_payload
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.graph.pipeline.thread_turn_outcome import BETWEEN_POSTS
from app.agents.graph.pipeline.thread_edits import (
    _apply_order_key,
    _translate_reorder,
    thread_apply_node,
    thread_context_node,
)
from app.agents.tools.post_core import thread_part_limit

from tests.support.fakes.graph import FakeCtx


def _post(post_id, parts):
    return {"id": post_id, "post": parts[0], "parts": list(parts), "is_thread": True}


def _thread_state(parts, **extra):
    state = {"posts": [_post("t1", parts)], "archived_posts": []}
    state.update(extra)
    return state


def _plan(ops, destination=None, destination_quote="for Bluesky"):
    # These plans stand for rewrites ("rewrite part 2"); the user's-words check is
    # tested in test_studio_research_off_add_only.py.
    return ThreadEditPlan(operations=ops, destination_platform=destination, rewrites_wording=True,
                          destination_quote=destination_quote if destination else "")


def _apply(state, ops, destination=None, destination_quote="for Bluesky", responses=None):
    """A named destination carries the planner's quote; it holds only when the quote
    is in this turn's message or the hand-off brief. ``responses``: the planner's
    re-plans after a plan left a part over its cap; none scripted = a
    re-plan fails the test."""
    ctx = FakeCtx(state, responses=responses) if responses else FakeCtx(state)
    event = asyncio.run(thread_apply_node(ctx, _plan(ops, destination, destination_quote)))
    return event.output, state["posts"][0]["parts"]


def _parts_of(state, post_id):
    """Current parts of a post — a post that fell back to a single part has
    ``parts=None``, so read through current_parts semantics."""
    post = next(p for p in state["posts"] if p["id"] == post_id)
    return post.get("parts") or [post["post"]]


class TestSingleOps:
    """Regression guards: solo ops keep today's exact behavior."""

    def test_named_bluesky_conversion_rejects_existing_overlong_first_part(self):
        state = _thread_state(["a" * 450], _turn_message="Turn this into a thread for Bluesky")
        ops = [ThreadOperation(action="add", post_id="t1", content="A short second part", position=0)]
        summary, parts = _apply(state, ops, destination="bluesky",
                                responses=[_plan(ops, "bluesky")])
        assert "Bluesky allows 300 characters per part, but part 1 is 450 characters" in summary["error"]
        assert parts == ["a" * 450]
        assert "content_platform" not in state["posts"][0]

    def test_named_bluesky_thread_cap_persists_for_followup(self):
        state = _thread_state(["First part"], _turn_message="Turn this into a thread for Bluesky")
        summary, parts = _apply(state, [ThreadOperation(
            action="add", post_id="t1", content="Second part", position=0,
        )], destination="bluesky")
        assert summary["failed"] == 0 and parts == ["First part", "Second part"]
        assert state["posts"][0]["content_platform"] == "bluesky"
        state["_turn_message"] = "Make part 2 longer"
        assert thread_part_limit(state, "t1") == 300

    def test_reorder_only(self):
        state = _thread_state(["A", "B", "C"])
        summary, parts = _apply(
            state, [ThreadOperation(action="reorder", post_id="t1", order=[3, 1, 2])]
        )
        assert summary["failed"] == 0
        assert parts == ["C", "A", "B"]

    def test_malformed_reorder_still_rejected(self):
        state = _thread_state(["A", "B", "C"])
        summary, parts = _apply(
            state, [ThreadOperation(action="reorder", post_id="t1", order=[1, 2])]
        )
        assert summary["failed"] == 1
        assert parts == ["A", "B", "C"]

    def test_remove_then_add_combo(self):
        state = _thread_state(["A", "B", "C"])
        summary, parts = _apply(
            state,
            [
                ThreadOperation(action="remove", post_id="t1", index=2),
                ThreadOperation(action="add", post_id="t1", content="D", position=0),
            ],
        )
        assert summary["failed"] == 0
        assert parts == ["A", "C", "D"]

    def test_two_removes_use_original_indices(self):
        state = _thread_state(["A", "B", "C", "D", "E"])
        summary, parts = _apply(
            state,
            [
                ThreadOperation(action="remove", post_id="t1", index=2),
                ThreadOperation(action="remove", post_id="t1", index=4),
            ],
        )
        assert summary["failed"] == 0
        assert parts == ["A", "C", "E"]

    def test_edit_runs_before_remove_so_a_tail_index_stays_valid(self):
        """"rewrite the last part and drop the first" — both indices are against
        the ORIGINAL thread. Only the edit-before-remove bucket order keeps index 3
        meaningful; run the remove first and the edit fails "out of range (1..2)"
        and the user silently gets the old text back on a shorter thread."""
        state = _thread_state(["A", "B", "C"])
        summary, parts = _apply(
            state,
            [
                ThreadOperation(action="edit", post_id="t1", index=3, content="C2"),
                ThreadOperation(action="remove", post_id="t1", index=1),
            ],
        )
        assert summary == {"updated": 2, "failed": 0, "failures": []}
        assert parts == ["B", "C2"]


class TestReorderMixedWithIndexOps:
    """The planner emits ALL indices against the original thread — a reorder in
    the same plan must not silently re-target the other ops."""

    def test_reorder_plus_remove_targets_original_part(self):
        # "move part 3 to the front and drop part 1"
        state = _thread_state(["A", "B", "C"])
        summary, parts = _apply(
            state,
            [
                ThreadOperation(action="reorder", post_id="t1", order=[3, 1, 2]),
                ThreadOperation(action="remove", post_id="t1", index=1),
            ],
        )
        assert summary["failed"] == 0
        # Original part 1 (A) removed; surviving parts keep the asked order C, B.
        assert parts == ["C", "B"]

    def test_reorder_plus_edit_targets_original_part(self):
        # "swap the parts and rewrite part 1"
        state = _thread_state(["A", "B"])
        summary, parts = _apply(
            state,
            [
                ThreadOperation(action="reorder", post_id="t1", order=[2, 1]),
                ThreadOperation(action="edit", post_id="t1", index=1, content="A2"),
            ],
        )
        assert summary["failed"] == 0
        # Original part 1 (A) got the new text; order per the reorder.
        assert parts == ["B", "A2"]

    def test_reorder_plus_add_keeps_new_part(self):
        # "add a closing part and move part 2 to the front"
        state = _thread_state(["A", "B"])
        summary, parts = _apply(
            state,
            [
                ThreadOperation(action="reorder", post_id="t1", order=[2, 1]),
                ThreadOperation(action="add", post_id="t1", content="D", position=0),
            ],
        )
        assert summary["failed"] == 0
        # Originals reordered as asked; the appended part stays at the end.
        assert parts == ["B", "A", "D"]


class TestApplyOrderKey:
    """The sort key IS the correctness argument of the whole node — every op's
    index references the original thread, so the buckets and the within-bucket
    direction are load-bearing, not cosmetic."""

    def test_ops_sort_edits_then_high_removes_then_high_adds_then_reorder(self):
        reorder = ThreadOperation(action="reorder", post_id="t1", order=[1, 2, 3])
        add_append = ThreadOperation(action="add", post_id="t1", content="x", position=0)
        add_mid = ThreadOperation(action="add", post_id="t1", content="y", position=2)
        remove_low = ThreadOperation(action="remove", post_id="t1", index=1)
        remove_high = ThreadOperation(action="remove", post_id="t1", index=3)
        edit = ThreadOperation(action="edit", post_id="t1", index=2, content="z")

        emitted = [reorder, add_append, add_mid, remove_low, remove_high, edit]
        assert sorted(emitted, key=_apply_order_key) == [
            edit, remove_high, remove_low, add_mid, add_append, reorder,
        ]


class TestTranslateReorder:
    """A reorder's permutation is in ORIGINAL indices; by the time it runs, other
    ops in the same plan may have removed or inserted parts."""

    def test_identity_tags_leave_the_permutation_untouched(self):
        """A reorder-only plan must reach the core function byte-for-byte —
        including staying invalid when the planner sent a bad permutation, so the
        core keeps rejecting it instead of a translation silently "repairing" it."""
        assert _translate_reorder([1, 2, 3], [3, 1, 2]) == [3, 1, 2]

    def test_added_part_keeps_its_slot_at_the_end(self):
        """The planner can't name a part that didn't exist when it planned, so an
        added part (tag None) is absent from `order`. Dropping it from the
        translated permutation would make it an invalid permutation and the whole
        reorder would fail."""
        assert _translate_reorder([1, None, 3], [3, 1]) == [3, 1, 2]

    def test_duplicate_original_index_is_deduped(self):
        assert _translate_reorder([1, 2, 3], [2, 2, 1]) == [2, 1]

    def test_index_of_a_removed_original_is_skipped(self):
        assert _translate_reorder([1, 2, 3], [9]) == []

    def test_untranslatable_permutation_is_rejected_by_the_core(self):
        """Skipping unknown originals can leave an incomplete permutation. That
        must surface as a failed op, never as a partial reorder."""
        state = _thread_state(["A", "B", "C"])
        summary, parts = _apply(
            state, [ThreadOperation(action="reorder", post_id="t1", order=[9, 1, 2])]
        )
        assert summary["failed"] == 1
        assert "permutation" in summary["failures"][0]
        assert parts == ["A", "B", "C"]


class TestPlanGuards:
    """Nothing downstream validates a thread plan, so these three dead ends are
    the only thing between a malformed planner reply and a stack trace."""

    @pytest.mark.parametrize(
        "node_input, expected_error",
        [
            pytest.param(
                "garbage",
                "I couldn't plan this thread edit. Please rephrase and try again.",
                id="unparseable",
            ),
            pytest.param(
                ThreadEditPlan(error="This post is not a thread."),
                "This post is not a thread.",
                id="planner-error",
            ),
            pytest.param(
                ThreadEditPlan(operations=[]),
                # The board holds this thread: nothing changed, never "no thread".
                "Nothing was changed in your thread: I couldn't tell what to change. Try "
                "rephrasing — name the part and what you'd like different.",
                id="no-operations",
            ),
            pytest.param(
                # "swap the closing line here with the closing line of the reading
                # one" overwrote part 2 with all of post 2's text; a move or swap with another
                # post is refused before any op runs.
                ThreadEditPlan(between_posts=True, rewrites_wording=True, operations=[
                    ThreadOperation(action="edit", post_id="t1", index=2, content="Post 2's whole text.")]),
                BETWEEN_POSTS,
                id="between-posts",
            ),
        ],
    )
    def test_each_dead_end_has_its_own_message_and_changes_nothing(
        self, node_input, expected_error
    ):
        state = _thread_state(["A", "B"], selected_post_id="t1")
        event = asyncio.run(thread_apply_node(FakeCtx(state), node_input))
        assert event.output == {"updated": 0, "failed": 0, "error": expected_error}
        assert state["posts"][0]["parts"] == ["A", "B"]
        assert state["archived_posts"] == []  # no history snapshot for a no-op

    @pytest.mark.parametrize(
        "raw, expected",
        [("null", ""), ("None", ""), ("n/a", ""), ("undefined", ""), (None, ""),
         ("No thread post exists.", "No thread post exists.")],
    )
    def test_nullish_error_tokens_do_not_abort_a_good_plan(self, raw, expected):
        """`if plan.error` gates the branch: an unnormalized "null" from
        gemini-flash discards a valid operation list and shows the user "null"."""
        assert ThreadEditPlan(operations=[], error=raw).error == expected


class TestOperationFailures:
    """Per-op failures must be isolated: one bad index cannot abort the rest of
    the plan, and it must never leave the thread half-edited."""

    def test_second_remove_that_would_empty_the_thread_fails_alone(self):
        """Two removes on a 2-part thread: the planner counted parts from the
        original, so the second one is only impossible once the first landed. The
        thread must survive as a single post, not be silently deleted. (The same
        remove twice is a repeat, dropped before apply.)"""
        state = _thread_state(["A", "B"])
        summary, _ = _apply(
            state,
            [
                ThreadOperation(action="remove", post_id="t1", index=1),
                ThreadOperation(action="remove", post_id="t1", index=2),
            ],
        )
        assert summary["updated"] == 1
        assert summary["failed"] == 1
        assert "Cannot remove the only part" in summary["failures"][0]
        assert _parts_of(state, "t1") == ["A"]

    def test_add_past_the_end_appends_instead_of_failing(self):
        """position is a planner guess ("add it at the end" often arrives as a
        big number). Appending is the intended reading; failing would lose the
        text the planner already wrote."""
        state = _thread_state(["A", "B", "C"])
        summary, parts = _apply(
            state, [ThreadOperation(action="add", post_id="t1", content="D", position=99)]
        )
        assert summary == {"updated": 1, "failed": 0, "failures": []}
        assert parts == ["A", "B", "C", "D"]

    @pytest.mark.parametrize("index", [0, 8])
    def test_out_of_range_edit_index_fails_without_touching_the_thread(self, index):
        """1-based indexing: 0 is as invalid as 8. A silent clamp would rewrite
        the wrong part with text meant for another."""
        state = _thread_state(["A", "B", "C"])
        summary, parts = _apply(
            state,
            [ThreadOperation(action="edit", post_id="t1", index=index, content="X")],
        )
        assert summary["updated"] == 0
        assert "out of range (1..3)" in summary["failures"][0]
        assert parts == ["A", "B", "C"]

    def test_unknown_action_fails_that_op_only(self):
        """A schema-bypassing action (older session state, a future action name)
        must not fall through to the reorder branch and touch AttributeErrors."""
        state = _thread_state(["A", "B"])
        summary, parts = _apply(
            state,
            [
                ThreadOperation.model_construct(action="nuke", post_id="t1"),
                ThreadOperation(action="edit", post_id="t1", index=2, content="B2"),
            ],
        )
        assert summary["updated"] == 1
        assert summary["failed"] == 1
        assert "unknown action" in summary["failures"][0]
        assert parts == ["A", "B2"]


class TestMultiPostAndLimits:
    def test_two_posts_in_one_plan_keep_separate_index_bookkeeping(self):
        """`tags` is keyed by post_id. If it leaked, a reorder on one thread would
        be translated against another thread's removals and silently scramble it."""
        state = {
            "posts": [_post("t1", ["A", "B", "C"]), _post("t2", ["X", "Y"])],
            "archived_posts": [],
        }
        ctx = FakeCtx(state)
        event = asyncio.run(thread_apply_node(ctx, ThreadEditPlan(operations=[
            ThreadOperation(action="remove", post_id="t1", index=2),
            ThreadOperation(action="reorder", post_id="t1", order=[3, 1]),
            ThreadOperation(action="reorder", post_id="t2", order=[2, 1]),
        ])))
        assert event.output["failed"] == 0
        assert _parts_of(state, "t1") == ["C", "A"]
        assert _parts_of(state, "t2") == ["Y", "X"]

    def test_per_part_limit_replans_an_edit_that_introduces_a_long_part(self):
        """`edit` replaces a part with text the PLANNER wrote, and the planner is only
        *asked* to respect the limit by a prompt line. An over-limit part is measured
        before anything runs and goes back to the planner with its length:
        it used to fail the whole turn with nothing changed."""
        state = _thread_state(["A", "B", "C"], social_connection_platform="x")
        ctx = FakeCtx(state, responses=[_plan([
            ThreadOperation(action="edit", post_id="t1", index=2, content="E" * 200)])])
        event = asyncio.run(thread_apply_node(ctx, _plan([
            ThreadOperation(action="edit", post_id="t1", index=2, content="E" * 300)])))
        # The re-plan the platform's limit forced is said under "Updated!".
        assert event.output == {"updated": 1, "failed": 0, "failures": [], "notes": [
            "X allows 280 characters per part on this account, so part 2 stays within 280. "
            "Ask me to spread it over more parts if you want more room."]}
        assert _parts_of(state, "t1") == ["A", "E" * 200, "C"]
        assert len(ctx.run_calls) == 1
        assert "post t1 part 2: 300 characters, 20 over X's per-part limit of 280" in (
            ctx.run_calls[0]["node_input"])

    def test_thread_branch_never_runs_a_writer(self):
        """The thread planner writes every part itself and ``thread_apply_node`` is
        deterministic — the branch must cost zero writer LLM calls. Its only model call
        is the renumber step after a structural op; with no script it fails
        open, so the parts are the operations' own."""
        state = _thread_state(["A", "B", "C"])
        ctx = FakeCtx(state)
        event = asyncio.run(thread_apply_node(ctx, ThreadEditPlan(rewrites_wording=True, operations=[
            ThreadOperation(action="edit", post_id="t1", index=1, content="A2"),
            ThreadOperation(action="add", post_id="t1", content="D", position=0),
            ThreadOperation(action="reorder", post_id="t1", order=[3, 2, 1]),
        ])))
        assert event.output["failed"] == 0
        assert [call["run_id"] for call in ctx.run_calls] == ["thread-renumber"]
        assert _parts_of(state, "t1") == ["C", "B", "A2", "D"]

    def test_too_long_add_is_refused_but_an_old_long_part_blocks_nothing(self):
        """Only the texts a plan WRITES are held to the platform's limit. A
        pre-existing over-limit part (pasted by the user, or written before the
        account was connected) must not block an unrelated structural edit — and
        a too-long new part is still refused, since publishing would fail at the
        platform: after the last re-plan the turn says so and applies nothing,
        never half the plan."""
        long_part = "L" * 300
        ops = [
            ThreadOperation(action="add", post_id="t1", content="N" * 300, position=0),
            ThreadOperation(action="remove", post_id="t1", index=3),
        ]
        state = _thread_state([long_part, "B", "C"], social_connection_platform="x")
        summary, parts = _apply(state, ops, responses=[_plan(ops)])
        assert summary["error"].startswith("X allows 280 characters per part, but the new part is 300")
        assert parts == [long_part, "B", "C"]
        assert state["archived_posts"] == []

        state = _thread_state([long_part, "B", "C"], social_connection_platform="x")
        summary, parts = _apply(state, [ops[1]])
        assert summary == {"updated": 1, "failed": 0, "failures": []}
        assert parts == [long_part, "B"]


class TestThreadContextNode:
    """The planner writes part text itself, so the limit line and the selection
    note in its payload are the only guardrails on what it writes."""

    @pytest.mark.parametrize(
        "platform, expected",
        [
            ("x", "Per-part character limit for this platform: 280 characters."),
            ("threads", "Per-part character limit for this platform: 500 characters."),
            (None, "No per-part character limit configured."),
        ],
    )
    def test_limit_line_follows_the_connected_platform(self, platform, expected):
        state = _thread_state(["A", "B"], social_connection_platform=platform)
        payload = thread_context_node(FakeCtx(state), None).output
        assert expected in payload

    def test_unknown_platform_has_no_invented_x_limit(self):
        state = _thread_state(["A", "B"], social_connection_platform="linkedin")
        payload = thread_context_node(FakeCtx(state), None).output
        assert "No per-part character limit configured." in payload

    def test_sole_bluesky_post_uses_saved_platform_limit_without_selection(self):
        state = _thread_state(["A", "B"], social_connection_platform=None)
        state["posts"][0]["content_platform"] = "bluesky"
        payload = thread_context_node(FakeCtx(state), None).output
        assert "Per-part character limit for this platform: 300 characters." in payload

    def test_selection_note_scopes_the_plan_to_the_selected_post(self):
        state = _thread_state(["A", "B"], selected_post_id="t1")
        payload = thread_context_node(FakeCtx(state), None).output
        assert "SELECTED POST ID: t1 — a message naming no other post applies ONLY to this post" in payload

    def test_no_selection_says_so_explicitly(self):
        payload = thread_context_node(FakeCtx(_thread_state(["A", "B"])), None).output
        assert "NO SELECTION in thread context." in payload

    def test_payload_carries_full_part_texts_and_the_turn_message(self):
        """The planner must edit from state, never from chat history — truncated
        parts would make it invent the text it "restores"."""
        state = _thread_state(["A" * 400, "B"], _turn_message="make part 2 funnier",
                              _turn_tail="User: hi")
        payload = thread_context_node(FakeCtx(state), None).output
        assert "A" * 400 in payload
        assert "part 2: B" in payload
        assert "User message:\nmake part 2 funnier" in payload
        assert "Recent conversation:\nUser: hi" in payload


def test_sole_post_hint_only_without_selection_and_with_one_active_post():
    state = _thread_state(["A", "B", "C"])
    assert "SOLE POST: t1 — target it" in thread_context_node(FakeCtx(state), None).output
    assert "SOLE POST: t1 — target it" in edit_planner_payload(state)

    selected = _thread_state(["A", "B", "C"], selected_post_id="t1")
    assert "SOLE POST:" not in thread_context_node(FakeCtx(selected), None).output
    assert "SOLE POST:" not in edit_planner_payload(selected)

    many = {"posts": [_post("t1", ["A", "B"]), _post("t2", ["C", "D"])]}
    assert "SOLE POST:" not in thread_context_node(FakeCtx(many), None).output
    assert "SOLE POST:" not in edit_planner_payload(many)


@pytest.mark.asyncio
async def test_sole_thread_false_selection_error_retries_once_and_edits_in_place():
    state = _thread_state(["A", "B", "C"], _turn_message="Make part 2 clearer")
    ctx = FakeCtx(state, responses=[ThreadEditPlan(operations=[
        ThreadOperation(action="edit", post_id="t1", index=2, content="B clarified"),
    ])])

    result = await thread_apply_node(ctx, ThreadEditPlan(error="Please select a post first.",
                                                         error_code="needs_selection"))

    assert result.output == {"updated": 1, "failed": 0, "failures": []}
    assert [post["id"] for post in state["posts"]] == ["t1"]
    assert _parts_of(state, "t1") == ["A", "B clarified", "C"]
    assert len(ctx.run_calls) == 1
    assert ctx.run_calls[0]["run_id"] == "thread-plan-retry"
    assert ctx.run_calls[0]["scope"] == "thread-plan-retry"
    assert "SOLE POST: t1 — target it" in ctx.run_calls[0]["node_input"]


@pytest.mark.asyncio
async def test_sole_thread_retry_keeps_first_error_if_second_plan_still_refuses():
    state = _thread_state(["A", "B", "C"])
    ctx = FakeCtx(state, responses=[ThreadEditPlan(error="Still no matching thread")])

    result = await thread_apply_node(ctx, ThreadEditPlan(error="Please select a post.",
                                                         error_code="needs_selection"))

    assert result.output["error"] == "Please select a post."
    assert len(ctx.run_calls) == 1
    assert _parts_of(state, "t1") == ["A", "B", "C"]


@pytest.mark.asyncio
async def test_thread_error_with_multiple_posts_does_not_retry():
    state = {"posts": [_post("t1", ["A", "B"]), _post("t2", ["C", "D"])]}
    ctx = FakeCtx(state)

    result = await thread_apply_node(ctx, ThreadEditPlan(error="Select a post.",
                                                         error_code="needs_selection"))

    assert result.output["error"] == "Select a post."
    assert ctx.run_calls == []


@pytest.mark.asyncio
async def test_a_part_past_the_end_on_the_sole_thread_does_not_retry():
    state = _thread_state(["A", "B", "C"], _turn_message="Make part 7 clearer")
    ctx = FakeCtx(state)
    result = await thread_apply_node(ctx, ThreadEditPlan(error="There is no part 7.",
                                                         error_code="out_of_range"))
    assert result.output["error"] == "There is no part 7."
    assert ctx.run_calls == []


class TestNamedPlatformFinalCheck:
    """A platform named this turn caps the FINISHED thread, not each operation."""

    def _three_long(self, **extra):
        return _thread_state(["a" * 450, "b" * 450, "c" * 450],
                             _turn_message="Adapt this thread for Bluesky", **extra)

    def test_per_part_rewrite_for_bluesky_succeeds(self):
        state = self._three_long()
        summary, parts = _apply(state, [
            ThreadOperation(action="edit", post_id="t1", index=i, content=ch * 280)
            for i, ch in ((1, "x"), (2, "y"), (3, "z"))
        ], destination="bluesky")
        assert summary == {"updated": 3, "failed": 0, "failures": []}
        assert parts == ["x" * 280, "y" * 280, "z" * 280]
        assert state["posts"][0]["content_platform"] == "bluesky"
        assert len(state["archived_posts"]) == 1

    def test_old_overlong_part_left_is_replanned_then_refused_untouched(self, monkeypatch):
        """A part the plan leaves over the named platform's cap goes back to the
        planner; still there after the last re-plan, nothing ran at all — no
        half-rewritten thread to roll back, no in-progress flicker (was a
        rollback after apply)."""
        import app.agents.graph.pipeline.thread_edits as thread_edits

        updates = []
        monkeypatch.setattr(thread_edits, "add_in_progress_update",
                            lambda sid, upd: updates.append(upd))
        ops = [
            ThreadOperation(action="edit", post_id="t1", index=1, content="x" * 280),
            ThreadOperation(action="edit", post_id="t1", index=2, content="y" * 280),
        ]
        state = self._three_long(_session_id="s1")
        ctx = FakeCtx(state, responses=[_plan(ops, "bluesky")])
        event = asyncio.run(thread_apply_node(ctx, _plan(ops, "bluesky")))
        assert "part 3 is 450 characters" in event.output["error"]
        assert "Bluesky allows 300" in event.output["error"]
        assert len(ctx.run_calls) == 2
        assert "you left it unchanged; its current text:\n" + "c" * 450 in ctx.run_calls[0]["node_input"]
        assert _parts_of(state, "t1") == ["a" * 450, "b" * 450, "c" * 450]
        assert "content_platform" not in state["posts"][0]
        assert state["archived_posts"] == []
        assert updates == []

    def test_single_long_post_add_only_blames_part_one(self):
        state = {"posts": [{"id": "t1", "post": "a" * 450, "parts": None, "is_thread": False}],
                 "archived_posts": [], "_turn_message": "Turn this into a thread for Bluesky"}
        ops = [ThreadOperation(action="add", post_id="t1", content="A short follow-up", position=0)]
        summary, _ = _apply(state, ops, destination="bluesky", responses=[_plan(ops, "bluesky")])
        assert "but part 1 is 450 characters" in summary["error"]
        assert state["posts"][0] == {"id": "t1", "post": "a" * 450, "parts": None, "is_thread": False}
        assert state["archived_posts"] == []

    def test_handoff_brief_names_platform_like_turn_message(self):
        state = _thread_state(["a" * 450, "b"], _turn_message="ok",
                              _handoff_brief="Adapt this thread for Bluesky")
        ops = [ThreadOperation(action="edit", post_id="t1", index=2, content="short")]
        summary, parts = _apply(state, ops, destination="bluesky", responses=[_plan(ops, "bluesky")])
        assert "part 1 is 450" in summary["error"]
        assert parts == ["a" * 450, "b"]

    def test_planner_context_marks_parts_over_the_limit(self):
        state = _thread_state(["a" * 450, "b"], _turn_message="Turn this into a thread for Bluesky")
        payload = thread_context_node(FakeCtx(state), None).output
        assert "destination_platform=bluesky, these parts are over its 300-character limit" in payload
        assert "post t1 part 1: 450 characters" in payload
        assert "destination_platform=threads" not in payload


def test_declared_platform_not_named_this_turn_caps_nothing():
    state = _thread_state(["a" * 450, "b"], _turn_message="Make part 2 clearer")
    summary, parts = _apply(state, [ThreadOperation(
        action="edit", post_id="t1", index=2, content="clearer",
    )], destination="bluesky")
    assert summary["failed"] == 0 and parts == ["a" * 450, "clearer"]
    assert "content_platform" not in state["posts"][0]
