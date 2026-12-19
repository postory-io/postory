"""A turn that writes posts from a YouTube video says they come from AI notes: by code, once a turn,
on the structured source type alone. Through the Home agent's executor and today's create finalizer; no model."""

from __future__ import annotations

import uuid

import pytest
from google.adk.events import Event

from app.agents.graph.agent_v2 import adapters, executor
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.finalize import create_finalize_node
from app.agents.graph.pipeline import blocker_line, create_place, dispatch, image_draw
from app.agents.graph.pipeline.planner import coerce_post_plan, normalize_plan
from app.agents.graph.pipeline.turn_notes import turn_notes
from app.agents.shared.constants import VIDEO_NOTES_LINE, VIDEO_NOTES_TOLD_KEY, VIDEO_READ_KEY
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
from app.agents.tools.link_tools.extract import YOUTUBE_READER_VERSION
from tests.support.fakes.graph import FakeCtx

WATCH = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
VIDEO = {"v": YOUTUBE_READER_VERSION, "source_type": "youtube_video"}


def _state(meta=VIDEO, turn="t1", **extra) -> dict:
    return {"posts": [], "_parsed_url": WATCH, "_parsed_content": "notes", "_parsed_meta": meta,
            "_turn": {"task_id": turn}, "_turn_message": f"a post from {WATCH}", **extra}


def _notes(state: dict, sub_mode="FROM_LINK", created=1) -> list[str]:
    plan = coerce_post_plan({"sub_mode": sub_mode, "brief": "b"})
    return turn_notes(state, plan, normalize_plan(state, plan), created)


def test_every_turn_that_writes_from_the_video_says_it_once():
    state = _state()
    first = _notes(state)
    assert first.count(VIDEO_NOTES_LINE) == 1
    assert VIDEO_NOTES_LINE not in _notes(state)  # the batch's second create
    state["_turn"] = {"task_id": "t2"}
    assert VIDEO_NOTES_LINE in _notes(state)  # the next turn, from the stored notes


def test_a_create_that_wrote_nothing_leaves_it_to_the_one_that_does():
    state = _state()
    assert VIDEO_NOTES_LINE not in _notes(state, created=0)
    assert VIDEO_NOTES_LINE in _notes(state)


@pytest.mark.parametrize("meta", [
    {"v": 4, "source_type": "article"},
    {"v": 2, "source_type": "youtube_transcript"},
    {"v": 2, "source_type": None},  # an old transcript kept when the video could not be read again
    {"v": 2, "source_type": "browser_selection"},
    None,
])
def test_no_other_source_says_it(meta):
    state = _state(meta=meta)
    assert VIDEO_NOTES_LINE not in _notes(state) and not state.get(VIDEO_NOTES_TOLD_KEY)


def test_a_topic_post_says_it_only_when_its_brief_was_written_from_the_video_this_turn():
    fresh = {VIDEO_READ_KEY: True, HANDOFF_BRIEF_KEY: "five points of the talk"}
    assert VIDEO_NOTES_LINE in _notes(_state(**fresh), sub_mode="CREATE")
    assert VIDEO_NOTES_LINE not in _notes(_state(), sub_mode="CREATE")  # the source is an earlier turn's
    assert VIDEO_NOTES_LINE not in _notes(_state(**{VIDEO_READ_KEY: True}), sub_mode="CREATE")  # no brief: never the notes
    assert VIDEO_NOTES_LINE not in _notes(_state(**fresh), sub_mode="FROM_TEXT")  # the user's own text


@pytest.fixture()
def create_nodes(monkeypatch):
    """The create nodes but the writers: dispatch's notes are the real ones, the finalizer is today's."""
    async def write(ctx, node_input):
        plan = coerce_post_plan(node_input)
        post_id = uuid.uuid4().hex[:6]
        ctx.state[f"_pending_post:{post_id}"] = {"id": post_id, "post": "A post", "created_at": post_id}
        yield Event(output={
            "created": 1, "failed": 0, "failures": [],
            "notes": turn_notes(ctx.state, plan, normalize_plan(ctx.state, plan), 1)})

    async def no_line(_state):
        return ""

    monkeypatch.setattr(dispatch, "create_dispatch_node", write)
    monkeypatch.setattr(create_place, "create_place_node", lambda ctx, out: out)
    monkeypatch.setattr(image_draw, "draw_node", lambda ctx, out: out)
    monkeypatch.setattr(blocker_line, "create_line", no_line)


async def _home_reply(state: dict, actions: list[dict]) -> str:
    state[BATCH_KEY] = {"turn": state["_turn"]["task_id"], "actions": actions, "message": "", "said_beside": True}
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    texts = [adapters._text_of(e) for e in events if getattr(e, "content", None)]
    return "\n\n".join(t for t in texts if t)


async def test_the_home_reply_carries_it_once_with_two_creates_and_again_next_turn(create_nodes):
    create = {"kind": "create", "brief": "a post from the video", "source": "link", "url": WATCH}
    state = _state()
    assert (await _home_reply(state, [create, create])).count(VIDEO_NOTES_LINE) == 1
    state["_turn"] = {"task_id": "t2"}
    assert (await _home_reply(state, [create])).count(VIDEO_NOTES_LINE) == 1


async def test_the_home_reply_of_an_article_post_does_not(create_nodes):
    url = "https://blog.test/a"
    create = {"kind": "create", "brief": "a post from the article", "source": "link", "url": url}
    state = _state(meta={"v": 4, "source_type": "article"}, _parsed_url=url)
    reply = await _home_reply(state, [create])
    assert reply and VIDEO_NOTES_LINE not in reply


async def test_the_older_graphs_finalizer_says_it():
    state = _state()
    event = await create_finalize_node(FakeCtx(state), {"created": 1, "failed": 0, "notes": _notes(state)})
    assert VIDEO_NOTES_LINE in adapters._text_of(event)
