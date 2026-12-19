"""An approximate length the user names ("~195 chars per post") is held.

The planner reads it into ``user_char_target`` with its quote; code keeps it only
when the quote is this turn's and carries the number (as ``user_char_limit``),
the writer brief asks for it, and a post (each part of a thread) far over it
(~+25%) is rejected and retried — on exhaustion the closest attempt is kept with
a note, never a failed post. A maximum ("under 200") stays ``user_char_limit``.
"""

import pytest

from app.agents import model_config
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.turn_notes import soft_accept_notes, turn_notes
from app.agents.tools.post_limits import target_ceiling, target_floor
from tests.support.fakes.graph import FakeCtx

WRITER_SLUG = "sonnet"
TARGET_MESSAGE = "3 posts about tea, ~195 chars per post"


@pytest.fixture(autouse=True)
def _pinned_model_config(monkeypatch):
    """The JSON-contract writer the scripted replies match (see test_graph_dispatch_writer_loop)."""
    model_config.reset_model_configs()
    monkeypatch.setattr(
        model_config, "_model_configs",
        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}},
    )
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _state(message=TARGET_MESSAGE, **extra):
    state = {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [],
        "post_type": {"name": "Post", "slug": "post"}, "_turn_message": message,
    }
    state.update(extra)
    return state


def _norm(state, **plan_kwargs):
    plan_kwargs.setdefault("user_char_target", 195)
    plan_kwargs.setdefault("char_target_quote", "~195 chars per post")
    plan_kwargs.setdefault("length_counts", "post_characters")
    return normalize_plan(state, PostPlan(brief="write about tea", **plan_kwargs))


def _reply(length, parts=None):
    if parts:
        return '{"text": "' + "x" * parts[0] + '", "parts": [' + ", ".join(
            '"' + "y" * n + '"' for n in parts) + "]}"
    return '{"text": "' + "x" * length + '", "parts": null}'


def _pending(state):
    return [v for k, v in state.items() if k.startswith("_pending_post:")]


class TestPlannerTarget:
    def test_a_quoted_target_is_kept(self):
        norm = _norm(_state())
        assert norm.char_target == 195
        # The default ceiling stays the maximum; the target is no user limit.
        assert norm.char_limit == 500 and norm.char_limit_is_default is True
        assert norm.plan.user_char_limit is None

    def test_a_uk_target_is_kept(self):
        state = _state("3 пости, приблизно 200 символів кожен")
        norm = _norm(state, length_counts="post_characters", user_char_target=200, char_target_quote="приблизно 200 символів")
        assert norm.char_target == 200

    def test_a_target_not_quoted_this_turn_is_dropped(self):
        state = _state("write 3 posts about tea")
        assert _norm(state).char_target is None

    def test_a_quote_without_the_number_drops_the_target(self):
        assert _norm(_state(), length_counts="post_characters", user_char_target=150).char_target is None

    def test_a_target_never_rises_past_a_real_cap(self):
        state = _state("a Threads post, about 800 characters", social_connection_platform="threads")
        norm = _norm(state, length_counts="post_characters", user_char_target=800, char_target_quote="about 800 characters")
        assert norm.char_limit == 500 and norm.char_target == 500

    def test_a_long_target_raises_the_default_ceiling(self):
        state = _state("a post about tea, about 800 characters")
        norm = _norm(state, length_counts="post_characters", user_char_target=800, char_target_quote="about 800 characters")
        assert norm.char_target == 800 and norm.char_limit == target_ceiling(800)

    def test_a_user_limit_request_is_unchanged(self):
        state = _state("3 posts about tea, under 200 characters")
        norm = normalize_plan(state, PostPlan(
            brief="x", length_counts="post_characters", user_char_limit=200, char_limit_quote="under 200 characters"))
        assert norm.char_limit == 200 and norm.char_limit_is_default is False
        assert norm.char_target is None
        brief = build_brief(state, norm, 0, 3, None, "", "", "", "")
        assert "ABSOLUTE RULE" in brief and "Aim for about" not in brief


def test_the_writer_brief_asks_for_the_target():
    state = _state()
    norm = _norm(state)
    brief = build_brief(state, norm, 0, 3, None, "", "", "", "")
    assert f"Aim for about 195 characters per post (stay between ~{target_floor(195)} " \
        f"and ~{target_ceiling(195)})" in brief
    assert "That is a maximum, never a target" not in brief


class TestWriterLoop:
    async def test_a_post_far_over_the_target_is_rejected_then_retried(self):
        state = _state()
        norm = _norm(state)
        ctx = FakeCtx(state, responses=[_reply(370), _reply(200)])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
        assert result == {"success": True, "post_id": result["post_id"]}
        assert len(ctx.run_calls) == 2
        retry = ctx.run_calls[1]["node_input"]
        assert "Post is 370 characters" in retry and "about 195 characters" in retry
        assert len(_pending(state)[0]["post"]) == 200

    async def test_within_the_band_is_accepted_first_time(self):
        state = _state()
        ctx = FakeCtx(state, responses=[_reply(target_ceiling(195))])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
        assert result["success"] and "note" not in result and len(ctx.run_calls) == 1

    async def test_each_thread_part_is_held_to_the_target(self):
        state = _state("a thread about tea, ~195 chars per part")
        norm = _norm(state, is_thread=True, char_target_quote="~195 chars per part")
        ctx = FakeCtx(state, responses=[_reply(0, parts=[190, 380]), _reply(0, parts=[190, 200])])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
        assert result["success"] and len(ctx.run_calls) == 2

    async def test_exhaustion_keeps_the_closest_attempt_with_a_note(self):
        state = _state()
        replies = [_reply(400), _reply(300), _reply(380), _reply(420), _reply(390)]
        ctx = FakeCtx(state, responses=replies)
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
        assert len(ctx.run_calls) == MAX_ATTEMPTS
        assert result["success"] is True
        assert result["note"] == "longer than the requested length"
        assert len(_pending(state)[0]["post"]) == 300
        assert soft_accept_notes([result]) == [
            "One post came out longer than the length you asked for — "
            "say \"shorten it\" and I'll trim it."
        ]

    async def test_a_target_never_fails_a_post_after_a_hard_rejection(self):
        # The last attempt broke the platform cap; an earlier one only ran long.
        state = _state("a Threads post, about 400 chars", social_connection_platform="threads")
        norm = _norm(state, length_counts="post_characters", user_char_target=400, char_target_quote="about 400 chars")
        replies = [_reply(510), _reply(600), _reply(600), _reply(600), _reply(600)]
        ctx = FakeCtx(state, responses=replies)
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
        assert result["success"] is False  # 510 is over Threads' 500: never kept

        state = _state("a Threads post, about 300 chars", social_connection_platform="threads")
        norm = _norm(state, length_counts="post_characters", user_char_target=300, char_target_quote="about 300 chars")
        replies = [_reply(450), _reply(600), _reply(600), _reply(600), _reply(600)]
        ctx = FakeCtx(state, responses=replies)
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
        assert result["success"] is True and len(_pending(state)[0]["post"]) == 450


def test_a_target_over_the_platform_cap_is_noted():
    state = _state("a Threads post, about 800 characters", social_connection_platform="threads")
    norm = _norm(state, length_counts="post_characters", user_char_target=800, char_target_quote="about 800 characters")
    notes = turn_notes(state, norm.plan, norm, created=1)
    assert any("Threads allows 500 characters" in note for note in notes)
