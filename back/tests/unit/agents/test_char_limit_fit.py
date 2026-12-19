"""A post under a hard limit is never an error, and a Recreate of the board loses no post.

A user's chat: "Recreate all posts" on X with the chat's 280 limit — post 1's writer came back
282 characters on tries 3-5, word for word (the same feedback made it echo itself), the post failed,
and with it the original: the button had archived the board before writing. Now a repeat is told so,
the closest attempt is trimmed by whole lines or sentences to fit, and a post whose writer failed
comes back on the board. v1 and v2 share the loop and the button's path.
"""

from __future__ import annotations

import json

import pytest

from app.agents import model_config
from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS, repeat_feedback, trimmed_to_fit
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.graph.pipeline.turn_notes import soft_accept_notes
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_dispatch_node import (  # noqa: F401  (the node module's autouse fixtures)
    _offline_batch_guard,
    _run,
    _state as _node_state,
    _summary,
)

WRITER_SLUG = "sonnet"


@pytest.fixture(autouse=True)
def _pinned_model_config(monkeypatch):
    model_config.reset_model_configs()
    monkeypatch.setattr(model_config, "_model_configs",
                        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _state(message="a post about MCP 2.0, under 280 characters", **extra):
    return {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "post_type": {"name": "Post", "slug": "post"},
            "_turn_message": message, **extra}


def _norm(state):
    return normalize_plan(state, PostPlan(brief="MCP 2.0", length_counts="post_characters", user_char_limit=280,
                                          char_limit_quote="under 280 characters"))


def _reply(text: str) -> str:
    return json.dumps({"text": text, "parts": None})


LONG = ("MCP 2.0 fixes one root problem. " * 8).strip() + "\nEverything used to pass through the chat window."


def _pending(state):
    return [v for k, v in state.items() if k.startswith("_pending_post:")]


def test_a_trim_drops_whole_lines_then_sentences_until_it_fits():
    state = _state()
    norm = _norm(state)
    out = WriterOutput(text=LONG, parts=None)
    trimmed = trimmed_to_fit(norm, out)
    assert trimmed is not None and len(trimmed.text) <= 280
    assert trimmed.text.endswith("problem.") and LONG.startswith(trimmed.text)
    assert trimmed_to_fit(norm, WriterOutput(text="x" * 400, parts=None)) is None  # one unit: nothing to drop


async def test_a_word_for_word_repeat_is_told_so_and_the_closest_is_saved_trimmed():
    state = _state()
    over = [_reply(LONG)] * MAX_ATTEMPTS
    ctx = FakeCtx(state, responses=over)
    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
    assert len(ctx.run_calls) == MAX_ATTEMPTS
    assert repeat_feedback(280).strip() not in ctx.run_calls[1]["node_input"]   # the first rejection
    assert repeat_feedback(280).strip() in ctx.run_calls[2]["node_input"]       # its echo
    assert "about 250 characters" in ctx.run_calls[2]["node_input"]
    assert result["success"] is True
    [post] = _pending(state)
    assert len(post["post"]) <= 280 and LONG.startswith(post["post"])
    assert soft_accept_notes([result]) == ["One post was cut at the end to fit 280 characters."]


async def test_a_post_that_fits_on_a_retry_is_never_trimmed():
    state = _state()
    ctx = FakeCtx(state, responses=[_reply(LONG), _reply("MCP 2.0 fixes one root problem.")])
    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
    assert result == {"success": True, "post_id": result["post_id"]}
    assert _pending(state)[0]["post"] == "MCP 2.0 fixes one root problem."


BOARD = [{"id": "p1", "post": "One."}, {"id": "p2", "post": "Two."}, {"id": "p3", "post": "Three."}]


async def test_a_board_recreate_keeps_each_post_whose_writer_failed(monkeypatch):
    async def writers(_ctx, _slug, _brief, _norm, index, guard=None):
        if index == 0:
            return {"success": False, "reason": "could not fit post within character limit."}
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", writers)
    state = _node_state(posts=[dict(p) for p in BOARD], _turn_message="Recreate all posts",
                        social_connection_platform="x", **{TURN_INTENT_KEY: RECREATE_INTENT})
    summary = _summary(await _run(FakeCtx(state), {"brief": "recreate"}))
    assert summary["created"] == 2 and summary["failed"] == 1
    assert [p["id"] for p in state["posts"]] == ["p1"]                 # its writer failed: it stays
    assert {p["id"] for p in state["archived_posts"]} == {"p2", "p3"}   # replaced: archived
    assert state["_turn_archived_count"] == 2
