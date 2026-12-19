"""A ``reply_to`` run that edits a draft says in its answer's ``used`` the language the writer
wrote the edit in. The edit changes the text, so the post's language stamp no longer holds (``post_language``)."""

from __future__ import annotations

from app.agents import generation_turn as gt
from app.agents.generation_facts import ended
from app.agents.shared.constants import TURN_RECORD_KEY
from app.agents.tools.post_language import language_stamp
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_edit_loop import _pinned_model_config  # noqa: F401 — the edit loop's slug pin
from tests.unit.agents.test_network_titles import X1, chat

GEN = "00000103-0000-4000-8000-000000000103"
DRAFT = "11111111-1111-4111-8111-111111111111"
TEXT = "How we cut our build time in half."


def _state(generation: bool = True) -> dict:
    record = {"task_id": "t1", **({"mcp_run": True, "generation_id": GEN} if generation else {})}
    post = {"id": "p1", "post": TEXT, "model": "sonnet", "social_connection_id": X1, "saved_draft_id": DRAFT,
            **language_stamp(TEXT, "English")}
    return {**chat(X1), "mode": {"name": "Auto", "slug": "auto"}, "posts": [post], TURN_RECORD_KEY: record}


async def _edit(state: dict, reply: str) -> FakeCtx:
    from app.agents.graph.pipeline.edits import _run_edit_op
    from app.agents.graph.pipeline.schemas import EditOperation

    ctx = FakeCtx(state, responses=[reply])
    await _run_edit_op(ctx, EditOperation(post_id="p1", op="polish", instruction="make it punchier"), 0)
    return ctx


async def test_a_reply_runs_edit_answers_the_language_it_was_written_in():
    ctx = await _edit(_state(), '{"text": "We halved our build time.", "parts": null, "language": "English"}')
    edited = [{**ctx.state["posts"][0], "post": "We halved our build time."}]  # merged: the stamp no longer holds
    facts = gt.answer_facts(ended(ctx.state, edited, {DRAFT: "updated"}, []), GEN)
    assert facts["posts"][DRAFT]["language"] == "English"


async def test_an_edit_with_no_language_read_or_off_a_generation_notes_none():
    ctx = await _edit(_state(), '{"text": "We halved our build time.", "parts": null}')
    edited = [{**ctx.state["posts"][0], "post": "We halved our build time."}]
    assert "language" not in gt.answer_facts(ended(ctx.state, edited, {DRAFT: "updated"}, []), GEN)["posts"][DRAFT]
    web = await _edit(_state(generation=False), '{"text": "We halved it.", "parts": null, "language": "English"}')
    assert gt.FACTS_KEY not in web.state
