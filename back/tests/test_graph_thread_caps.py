"""Graph engine: a thread plan is measured against every per-part cap before it runs.

"Make it up to 280 characters." on a selected X thread whose part 1 was 308
characters ended "Failed: The text exceeds the 280-character per-part limit"
with nothing changed: the planner's one-shot rewrite was 285 characters, nothing
re-planned it, and a cap the user asked for was never checked at all.
The planner reads the cap and its scope into structured fields; code
only measures numbers, re-plans with exact feedback, and applies a plan only once
it fits — or says honestly that it could not, with nothing applied.
"""

import asyncio

from app.agents.graph.finalize import edit_finalize_node
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.graph.pipeline.thread_edits import thread_apply_node, thread_context_node
from app.agents.tools.post_core import apply_thread_edit_core, thread_part_limit

from tests.support.fakes.graph import FakeCtx

CAP_280 = "Make it up to 280 characters."


def _thread(post_id, parts):
    return {"id": post_id, "post": parts[0], "parts": list(parts), "is_thread": True}


def _single(post_id, text):
    return {"id": post_id, "post": text, "parts": None, "is_thread": False}


def _state(posts, message=CAP_280, premium=True, platform="x", **extra):
    state = {
        "posts": posts, "archived_posts": [], "_turn_message": message,
        "social_connection_platform": platform,
        "_social_connection_data": {"verified_type": "blue" if premium else "none"},
    }
    state.update(extra)
    return state


def _edit(post_id, index, text):
    return ThreadOperation(action="edit", post_id=post_id, index=index, content=text)


def _plan(ops, limit=None, quote="", parts=(), post_ids=()):
    # These plans stand for rewrites; the user's-words check: test_studio_research_off_add_only.py.
    return ThreadEditPlan(operations=ops, char_limit=limit, length_counts="post_characters", char_limit_quote=quote, rewrites_wording=True,
                          char_limit_parts=list(parts), char_limit_post_ids=list(post_ids))


def _run(state, plan, responses=None):
    ctx = FakeCtx(state, responses=responses) if responses else FakeCtx(state)
    return asyncio.run(thread_apply_node(ctx, plan)).output, ctx


def _parts(state, post_id):
    post = next(p for p in state["posts"] if p["id"] == post_id)
    return post.get("parts") or [post["post"]]


def _reply(summary, state):
    event = asyncio.run(edit_finalize_node(FakeCtx(state), summary))
    return event.content.parts[0].text


class TestRequestedCapEveryPart:
    def test_over_cap_rewrite_is_replanned_then_saved(self):
        """Premium X (no 280 platform cap): the user's own 280 is what binds."""
        state = _state([_thread("t1", ["a" * 308, "b" * 98])], selected_post_id="t1")
        first = _plan([_edit("t1", 1, "c" * 285)], 280, "up to 280 characters")
        retry = _plan([_edit("t1", 1, "d" * 270)], 280, "up to 280 characters")
        summary, ctx = _run(state, first, [retry])
        assert summary == {"updated": 1, "failed": 0, "failures": []}
        assert _parts(state, "t1") == ["d" * 270, "b" * 98]
        assert len(ctx.run_calls) == 1
        feedback = ctx.run_calls[0]["node_input"]
        assert "post t1 part 1: 285 characters, 5 over the user's cap of 280" in feedback
        assert "your text for it:\n" + "c" * 285 in feedback
        assert len(state["archived_posts"]) == 1

    def test_a_plan_that_leaves_a_covered_part_over_is_replanned(self):
        state = _state([_thread("t1", ["a" * 308, "b" * 98])], selected_post_id="t1")
        summary, ctx = _run(state, _plan([], 280, "up to 280 characters"),
                            [_plan([_edit("t1", 1, "d" * 279)], 280, "up to 280 characters")])
        assert summary["updated"] == 1
        assert "you left it unchanged; its current text:\n" + "a" * 308 in ctx.run_calls[0]["node_input"]
        assert _parts(state, "t1") == ["d" * 279, "b" * 98]

    def test_requested_cap_200_on_every_part(self):
        state = _state([_thread("t1", ["a" * 250, "b" * 150, "c" * 220])],
                       message="Make every part 200 characters.", selected_post_id="t1")
        plan = _plan([_edit("t1", 1, "x" * 190), _edit("t1", 3, "z" * 199)],
                     200, "every part 200 characters")
        summary, ctx = _run(state, plan)
        assert summary["updated"] == 2 and ctx.run_calls == []
        assert _parts(state, "t1") == ["x" * 190, "b" * 150, "z" * 199]

    def test_platform_limit_below_the_requested_cap_binds(self):
        """Free X: "300" still means 280 per part."""
        state = _state([_thread("t1", ["a" * 350, "b"])], message="Make each part up to 300 characters.",
                       premium=False, selected_post_id="t1")
        first = _plan([_edit("t1", 1, "c" * 290)], 300, "up to 300 characters")
        summary, ctx = _run(state, first, [_plan([_edit("t1", 1, "d" * 260)], 300, "up to 300 characters")])
        assert summary["updated"] == 1
        assert "290 characters, 10 over X's per-part limit of 280" in ctx.run_calls[0]["node_input"]

    def test_cap_not_quoted_this_turn_holds_nothing(self):
        """A number carried from an earlier turn is not this turn's cap."""
        state = _state([_thread("t1", ["a" * 308, "b"])], message="Make it funnier",
                       selected_post_id="t1")
        summary, ctx = _run(state, _plan([_edit("t1", 2, "b!")], 200, "under 200 characters"))
        assert summary["updated"] == 1 and ctx.run_calls == []
        assert _parts(state, "t1") == ["a" * 308, "b!"]


class TestExplicitPartScope:
    def test_only_the_named_part_changes_and_an_over_part_elsewhere_is_no_error(self):
        state = _state([_thread("t1", ["a" * 320, "b" * 250])],
                       message="Make only the second part 200 characters.", selected_post_id="t1")
        plan = _plan([_edit("t1", 2, "y" * 190)], 200, "the second part 200 characters", parts=[2])
        summary, ctx = _run(state, plan)
        assert summary == {"updated": 1, "failed": 0, "failures": []}
        assert ctx.run_calls == []
        assert _parts(state, "t1") == ["a" * 320, "y" * 190]

    def test_named_part_still_over_is_replanned(self):
        state = _state([_thread("t1", ["a" * 320, "b" * 250])],
                       message="Make only the second part 200 characters.", selected_post_id="t1")
        quote = "the second part 200 characters"
        summary, ctx = _run(state, _plan([_edit("t1", 2, "y" * 230)], 200, quote, parts=[2]),
                            [_plan([_edit("t1", 2, "y" * 180)], 200, quote, parts=[2])])
        assert summary["updated"] == 1 and len(ctx.run_calls) == 1
        assert "part 1" not in ctx.run_calls[0]["node_input"].split("LENGTH CHECK FAILED")[1]
        assert _parts(state, "t1") == ["a" * 320, "y" * 180]


class TestNoSelectionEveryPost:
    def test_two_posts_each_part_within_the_cap(self):
        state = _state([_thread("t1", ["a" * 300, "b" * 100]), _single("p2", "c" * 290)])
        quote = "up to 280 characters"
        first = _plan([_edit("t1", 1, "x" * 270)], 280, quote)
        retry = _plan([_edit("t1", 1, "x" * 270), _edit("p2", 1, "y" * 250)], 280, quote)
        summary, ctx = _run(state, first, [retry])
        assert summary == {"updated": 2, "failed": 0, "failures": []}
        assert "post p2 part 1: 290 characters, 10 over the user's cap of 280" in ctx.run_calls[0]["node_input"]
        assert _parts(state, "t1") == ["x" * 270, "b" * 100]
        assert _parts(state, "p2") == ["y" * 250]

    def test_selection_limits_the_cap_to_the_selected_post(self):
        state = _state([_thread("t1", ["a" * 300, "b"]), _single("p2", "c" * 400)], selected_post_id="t1")
        summary, ctx = _run(state, _plan([_edit("t1", 1, "x" * 270)], 280, "up to 280 characters"))
        assert summary["updated"] == 1 and ctx.run_calls == []
        assert _parts(state, "p2") == ["c" * 400]


class TestAlreadyFitsAndExhausted:
    def test_already_fits_is_said_and_not_charged(self):
        state = _state([_thread("t1", ["a" * 100, "b" * 120])], selected_post_id="t1")
        summary, ctx = _run(state, _plan([], 280, "up to 280 characters"))
        assert summary["unchanged"] == 1 and summary["unchanged_fits"] is True
        assert ctx.run_calls == [] and state["archived_posts"] == []
        assert _reply(summary, state) == "That post already fits that limit — nothing changed."
        assert state["_noop"] is True

    def test_an_edit_that_hands_the_part_back_is_no_edit(self):
        state = _state([_thread("t1", ["a" * 100, "b" * 120])], selected_post_id="t1")
        summary, _ = _run(state, _plan([_edit("t1", 1, "a" * 100)], 280, "up to 280 characters"))
        assert summary["unchanged_fits"] is True and state["archived_posts"] == []

    def test_exhausted_attempts_fail_honestly_with_nothing_applied(self):
        state = _state([_thread("t1", ["a" * 308, "b" * 98])], selected_post_id="t1",
                       _session_id=None)
        over = _plan([_edit("t1", 1, "c" * 290), _edit("t1", 2, "short")], 280, "up to 280 characters")
        summary, ctx = _run(state, over, [over])
        assert len(ctx.run_calls) == 2
        assert summary["error"] == (
            "You asked for at most 280 characters per part, but part 1 is 290 characters. "
            "I couldn't shorten it enough, so I left this post unchanged — try again, or trim "
            "that part by hand."
        )
        assert _parts(state, "t1") == ["a" * 308, "b" * 98]
        assert state["archived_posts"] == []
        assert _reply(summary, state).startswith("You asked for at most 280")
        assert state["_noop"] is True

    def test_a_refusing_replan_ends_the_loop_with_the_honest_failure(self):
        state = _state([_thread("t1", ["a" * 308, "b"]), _single("p2", "c")])
        summary, ctx = _run(state, _plan([_edit("t1", 1, "c" * 300)], 280, "up to 280 characters"),
                            [ThreadEditPlan(error="no")])
        assert len(ctx.run_calls) == 1
        assert "post 1, part 1 is 300 characters" in summary["error"]
        assert "these posts" not in summary["error"]


class TestPlatformCountsAndTiers:
    def test_a_link_counts_23_on_x(self):
        """Code points over 280, X-weighted 274: no false refusal, no re-plan."""
        text = "w" * 250 + " https://example.com/" + "p" * 100
        assert len(text) > 280
        state = _state([_thread("t1", ["a", "b"])], message="Put the link in part 2",
                       premium=False, selected_post_id="t1")
        summary, ctx = _run(state, _plan([_edit("t1", 2, text)]))
        assert summary["updated"] == 1 and ctx.run_calls == []
        assert apply_thread_edit_core(state, "t1", ["a", text], "edit", validate_texts=[text])["success"]

    def test_premium_x_saves_a_long_part(self):
        state = _state([_thread("t1", ["a", "b"])], message="Make the thread funnier", selected_post_id="t1")
        assert thread_part_limit(state, "t1") is None
        summary, ctx = _run(state, _plan([_edit("t1", 1, "f" * 300)]))
        assert summary["updated"] == 1 and ctx.run_calls == []
        assert _parts(state, "t1") == ["f" * 300, "b"]

    def test_free_x_still_replans_a_long_part(self):
        state = _state([_thread("t1", ["a", "b"])], message="Make the thread funnier",
                       premium=False, selected_post_id="t1")
        assert thread_part_limit(state, "t1") == 280
        summary, ctx = _run(state, _plan([_edit("t1", 1, "f" * 300)]),
                            [_plan([_edit("t1", 1, "f" * 200)])])
        assert summary["updated"] == 1 and len(ctx.run_calls) == 1

    def test_a_platform_cap_replan_is_said_under_updated(self):
        """Free X, "expand part 2 to about 500": re-planned under 280 and saved, and the
        reply names the cap and the way out instead of a bare "Updated!"."""
        state = _state([_thread("t1", ["a" * 200, "b" * 256])], message="Expand part 2 into about 500 characters",
                       premium=False, selected_post_id="t1")
        summary, ctx = _run(state, _plan([_edit("t1", 2, "e" * 500)]), [_plan([_edit("t1", 2, "e" * 255)])])
        assert summary["updated"] == 1 and len(ctx.run_calls) == 1
        assert summary["notes"] == [
            "X allows 280 characters per part on this account, so part 2 stays within 280. "
            "Ask me to spread it over more parts if you want more room."]
        reply = _reply(summary, state)
        assert reply.startswith("Updated post 1: rewrote part 2.\n\n")
        assert "280 characters per part" in reply

    def test_a_user_cap_replan_adds_no_platform_note(self):
        state = _state([_thread("t1", ["a" * 308, "b"])], selected_post_id="t1")
        summary, _ = _run(state, _plan([_edit("t1", 1, "c" * 285)], 280, "up to 280 characters"),
                          [_plan([_edit("t1", 1, "d" * 270)], 280, "up to 280 characters")])
        assert "notes" not in summary

    def test_x_named_while_another_account_is_selected_still_caps_280(self):
        state = _state([_thread("t1", ["a", "b"])], platform="threads", premium=False,
                       _turn_destination_platform="x")
        assert thread_part_limit(state, "t1") == 280

    def test_premium_context_marks_no_x_overage(self):
        state = _state([_thread("t1", ["a" * 308, "b"])], selected_post_id="t1")
        payload = thread_context_node(FakeCtx(state), None).output
        assert "ALREADY OVER" not in payload
        assert "destination_platform=x" not in payload
        assert "destination_platform=bluesky" in payload

    def test_free_context_counts_as_x_counts(self):
        text = "w" * 250 + " https://example.com/" + "p" * 100
        state = _state([_thread("t1", [text, "b"])], premium=False, selected_post_id="t1")
        assert "ALREADY OVER" not in thread_context_node(FakeCtx(state), None).output
