"""The Home chat's redo keeps each post's own language, text and shape.

Every drift of a redo took one of them from a model's reading: the button's label, the brief of a planner that read
another post, a thread flag it left out. Here the agent's ``create`` names the posts in ``replaces`` and its brief,
its angles and the chat all read otherwise: each replacement is still written from its own post. No test calls a model.
"""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.adapters import post_plan, prepare_create
from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.tools.post_language import language_stamp
from tests.support.fakes.graph import FakeCtx

# The node module's autouse fixtures (offline batch guard, pinned writer model).
from tests.test_graph_dispatch_node import (  # noqa: F401
    _offline_batch_guard,
    _pinned_model_config,
    _run,
    _state,
)

PARTS = ["Кава спершу.", "Потім листи.", "Потім код."]


def _board() -> list[dict]:
    return [
        {"id": "p1", "post": "Shipping beats polishing.", **language_stamp("Shipping beats polishing.", "English")},
        {"id": "p2", "post": PARTS[0], "parts": PARTS, "is_thread": True,
         **language_stamp(PARTS[0], "Ukrainian", PARTS)},
        # Rewritten in English since: its stamp is the old text's.
        {"id": "p3", "post": "Coffee first, emails later.", **language_stamp("Спершу кава.", "Ukrainian")},
    ]


def _asked(message: str, replaces: list[str], **extra) -> tuple[dict, dict]:
    """The chat's state and the plan of the agent's ``create`` replacing ``replaces``."""
    state = _state(**{"posts": _board(), "_turn_message": message, "_ui_locale": "uk",
                      "_turn_reply_language": "Ukrainian", "social_connection_platform": "x"})
    action = CreateAction.model_validate({
        "kind": "create", "brief": "Write posts about gardening.", "count": len(replaces), "replaces": replaces,
        "angles": ["roses", "tulips", "weeds"][:len(replaces)] if len(replaces) > 1 else [], **extra})
    prepare_create(state, action)
    return state, post_plan(state, action)


def _redo(message: str, replaces: list[str], **extra):
    state, plan = _asked(message, replaces, **extra)
    return normalize_plan(state, PostPlan.model_validate(plan))


@pytest.mark.parametrize("message", ["Recreate all posts", "Перероби всі пости"])
def test_every_post_redone_keeps_its_own_language_text_and_shape(message):
    items = _redo(message, ["1", "2", "3"]).board_recreate
    assert [item.recreate_source_text for item in items] == [
        "Shipping beats polishing.", "\n\n".join(PARTS), "Coffee first, emails later."]
    # A text changed since its language was read: None, and the writer reads the post itself.
    assert [item.languages for item in items] == [["English"], ["Ukrainian"], [None]]
    assert [(item.is_thread, item.thread_parts) for item in items] == [(False, None), (True, 3), (False, None)]


@pytest.mark.parametrize("ref,text,language,shape", [
    ("1", "Shipping beats polishing.", ["English"], (False, None)),
    ("2", "\n\n".join(PARTS), ["Ukrainian"], (True, 3)),
    ("3", "Coffee first, emails later.", [None], (False, None)),
])
def test_one_post_redone_keeps_its_own(ref, text, language, shape):
    norm = _redo("Зроби інакше", [ref])
    assert (norm.recreate_source_text, norm.languages, (norm.is_thread, norm.thread_parts)) == (text, language, shape)
    assert norm.total_posts == 1


def test_what_the_user_names_still_wins():
    items = _redo("Redo posts 1 and 2 in Polish", ["1", "2"], language="Polish").board_recreate
    assert [item.languages for item in items] == [["Polish"], ["Polish"]]


@pytest.mark.parametrize("replaces", [["1"], ["2"], ["1", "2", "3"]], ids=["one", "a thread", "the board"])
async def test_the_writer_reads_the_post_never_the_agents_brief(monkeypatch, replaces):
    briefs = []

    async def record(_ctx, _slug, brief, _norm, index, guard=None):
        briefs.append(str(brief))
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", record)
    state, plan = _asked("Recreate all posts", replaces)
    await _run(FakeCtx(state), plan)
    texts = ["Shipping beats polishing.", PARTS[-1], "Coffee first, emails later."]
    assert len(briefs) == len(replaces)
    for brief, ref in zip(briefs, replaces):
        assert [text in brief for text in texts] == [n == int(ref) for n in (1, 2, 3)]
        assert not [word for word in ("gardening", "roses", "tulips", "weeds") if word in brief]
