"""What code did to fit a new post stays on its board post for an AI app's answer.

A post the writer could not fit under its hard cap is saved cut at the end; the chat's
reply says so, and the board post keeps the fact (``pipeline/fit_facts``) — the limit, what was kept
and dropped as the network counts, and a digest of the text it was made on — which ``generate_post``
answers as the draft's ``cut`` / ``fit_note`` (``tests/unit/mcp/test_generation_fit.py``).
"""

from __future__ import annotations

from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.fit_facts import FIT_KEY, keep_fit, still_fits, text_digest
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS
from app.services.post_length import post_length
from tests.support.fakes.graph import FakeCtx
from tests.unit.agents.test_char_limit_fit import (  # noqa: F401  (its autouse fixtures)
    LONG,
    WRITER_SLUG,
    _norm,
    _offline_batch_guard,
    _pending,
    _pinned_model_config,
    _reply,
    _state,
)


async def test_a_post_cut_to_fit_keeps_the_cut_on_its_board_post():
    state = _state()
    ctx = FakeCtx(state, responses=[_reply(LONG)] * MAX_ATTEMPTS)
    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)

    assert result["success"] is True and "cut" not in result  # the numbers go to the post, not the reply
    [post] = _pending(state)
    fact = post[FIT_KEY]
    kept = post_length("x", post["post"])
    assert fact["cut"] == {"limit": 280, "kept_chars": kept, "dropped_chars": post_length("x", LONG) - kept}
    assert fact["cut"]["dropped_chars"] > 0 and kept <= 280
    assert fact["note"] == "One post was cut at the end to fit 280 characters."
    assert fact["digest"] == text_digest([post["post"]])


async def test_a_post_that_fits_keeps_no_fit_fact():
    state = _state()
    ctx = FakeCtx(state, responses=[_reply(LONG), _reply("MCP 2.0 fixes one root problem.")])
    await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
    [post] = _pending(state)
    assert FIT_KEY not in post


def test_a_thread_given_more_parts_keeps_its_note_and_no_cut():
    parts = ["One.", "Two.", "Three."]
    state = {"_pending_post:p1": {"id": "p1", "post": parts[0], "parts": parts}}
    result = {"success": True, "post_id": "p1", "fit_note": "You asked for 2 parts; ... this thread has 3."}
    keep_fit(state, result)
    fact = state["_pending_post:p1"][FIT_KEY]
    assert fact == {"digest": text_digest(parts), "note": result["fit_note"]}
    # A failed or plain result stages nothing.
    for plain in ({"success": True, "post_id": "p1"}, {"success": False, "fit_note": "x"}):
        other = {"_pending_post:p1": {"id": "p1", "post": "a"}}
        keep_fit(other, dict(plain))
        assert FIT_KEY not in other["_pending_post:p1"]


def test_an_edited_text_leaves_the_fact_behind():
    fact = {"digest": text_digest(["Kept text."]), "note": "n"}
    assert still_fits(fact, ["Kept text.  "]) == fact  # stripped as the save keeps it
    assert still_fits(fact, ["Kept text. And more."]) is None
    assert still_fits(None, ["Kept text."]) is None
