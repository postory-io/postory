"""A change or topic post that takes facts from a video the chat holds says its notes line: the action's
typed ``from_source``, the stored source's type and what was really written decide, once a turn. The Home agent's
executor with today's edit and thread nodes and finalizers; the writer's answer is given, no model."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from google.adk.events import Event

from app.agents.graph import routing
from app.agents.graph.agent_v2 import adapters, executor
from app.agents.graph.agent_v2.actions import Batch, batch_schema
from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.agent_v2.tools import read_link
from app.agents.graph.pipeline import blocker_line, context, create_place, dispatch, edits, image_draw, post_media
from app.agents.graph.pipeline.last_created import TURN_LOST_KEY
from app.agents.graph.pipeline.planner import coerce_post_plan, normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.graph.pipeline.turn_notes import turn_notes, with_video_note
from app.agents.shared.constants import VIDEO_NOTES_LINE, VIDEO_NOTES_TOLD_KEY, VIDEO_READ_KEY
from app.agents.tools.link_tools.extract import SOURCE_READER_VERSION, YOUTUBE_READER_VERSION
from tests.support.fakes.graph import FakeCtx, text_event

WATCH = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
PAGE = "https://blog.test/a"
VIDEO = {"v": YOUTUBE_READER_VERSION, "source_type": "youtube_video"}
ARTICLE = {"v": SOURCE_READER_VERSION, "source_type": "article"}
OLD = [ARTICLE, {"v": 2, "source_type": "youtube_transcript"}, {"v": 2, "source_type": None},
       {"v": 4, "source_type": "browser_selection"}, None]
TEXT = "Queues hide the slow step. Watch the age of the oldest job instead."
PARTS = ["The first part of it.", "The second part of it."]
EDIT = {"kind": "edit", "targets": ["1"], "mode": "polish", "instruction": "Add the video's third point.",
        "from_source": True}
ADD = {"kind": "thread", "target": "2", "from_source": True,
       "ops": [{"op": "add", "text": "The third point: retry with jitter."}]}
CREATE = {"kind": "create", "brief": "The video's third point.", "from_source": True}

pytestmark = pytest.mark.db


def _state(meta=VIDEO, turn="t1", **extra) -> dict:
    return {"posts": [{"id": "p1", "post": TEXT, "parts": None, "model": "sonnet", "updated_at": "u0"},
                      {"id": "p2", "post": PARTS[0], "parts": PARTS, "is_thread": True, "model": "sonnet",
                       "updated_at": "u0"}],
            "archived_posts": [], "_reply_language": "English", "_parsed_url": WATCH, "_parsed_content": "notes",
            "_parsed_meta": meta, "_turn": {"task_id": turn}, "_turn_message": "do it", **extra}


@pytest.fixture(autouse=True)
def world(db, monkeypatch):
    """What the writer answers (``said``); the steps that need an account, credits or the database's posts stubbed."""
    said = {"text": f"{TEXT} Third: retry with jitter."}

    async def write(*_a, **_k):
        if said["text"] is None:
            raise RuntimeError("no model")
        return WriterOutput(text=said["text"])

    async def nothing(*_a, **_k):
        return []

    async def no_line(*_a, **_k):
        return ""

    async def create(ctx, node_input):
        plan = coerce_post_plan(node_input)
        post_id = uuid.uuid4().hex[:6]
        ctx.state[f"_pending_post:{post_id}"] = {"id": post_id, "post": "A post", "created_at": post_id}
        yield Event(output={"created": 1, "failed": 0, "failures": [], "notes": turn_notes(
            ctx.state, plan, normalize_plan(ctx.state, plan), 1)})

    monkeypatch.setattr(edits, "run_writer_attempt", write)
    monkeypatch.setattr(edits, "_writer_slug_for_post", lambda *_a: "sonnet")
    monkeypatch.setattr(edits, "refresh_edited_versions", nothing)
    monkeypatch.setattr(edits, "write_saved_drafts", nothing)
    monkeypatch.setattr("app.agents.graph.pipeline.thread_edits.refresh_edited_versions", nothing)
    monkeypatch.setattr("app.agents.graph.pipeline.thread_edits.write_saved_drafts", nothing)
    monkeypatch.setattr(post_media, "load", nothing)
    monkeypatch.setattr(dispatch, "create_dispatch_node", create)
    monkeypatch.setattr(create_place, "create_place_node", lambda ctx, out: out)
    monkeypatch.setattr(image_draw, "draw_node", lambda ctx, out: out)
    for line in ("create_line", "edit_line", "batch_line"):
        monkeypatch.setattr(blocker_line, line, no_line)
    return said


async def _reply(state: dict, *actions: dict) -> str:
    dumped = [a.model_dump() for a in Batch.model_validate({"actions": list(actions)}).actions]
    state[BATCH_KEY] = {"turn": state["_turn"]["task_id"], "actions": dumped, "message": "", "said_beside": True}
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    return "\n\n".join(t for e in events if getattr(e, "content", None) and (t := adapters._text_of(e)))


@pytest.mark.parametrize("action", [EDIT, {**EDIT, "mode": "rewrite"}, ADD, CREATE, {
    **ADD, "ops": [{"op": "edit", "part": 1, "fragment": "first part", "text": "retry with jitter"}]}])
async def test_a_change_or_topic_post_with_facts_of_the_chats_video_says_it_once(action):
    state = _state()
    reply = await _reply(state, action)
    assert reply.count(VIDEO_NOTES_LINE) == 1 and state[VIDEO_NOTES_TOLD_KEY] == "t1"


@pytest.mark.parametrize("action", [EDIT, ADD, CREATE])
@pytest.mark.parametrize("meta", OLD)
async def test_no_other_source_says_it(action, meta):
    state = _state(meta=meta)
    reply = await _reply(state, action)
    assert reply and VIDEO_NOTES_LINE not in reply and not state.get(VIDEO_NOTES_TOLD_KEY)


@pytest.mark.parametrize("action", [
    {**EDIT, "from_source": False, "instruction": "Make it shorter."},  # shorten, tone
    {**EDIT, "mode": "translate", "language": "Spanish", "instruction": "Translate it."},  # its writer reads no source
    {**ADD, "from_source": False},
    {**ADD, "ops": [{"op": "add", "text": "My own words.", "their_words": True}]},
    {**ADD, "ops": [{"op": "reorder", "order": [2, 1]}]},
    {**ADD, "ops": [{"op": "merge", "part": 1}]},
    {**CREATE, "from_source": False},
    {"kind": "create", "brief": "b", "source": "my_text", "my_text": "Mine.", "keep_wording": True,
     "from_source": True},
])
async def test_a_change_with_no_facts_of_the_source_does_not(action):
    reply = await _reply(_state(), action)
    assert reply and VIDEO_NOTES_LINE not in reply


async def test_a_text_of_the_users_own_says_it_only_with_facts_added():
    mine = {"kind": "create", "brief": "Add the video's third point.", "source": "my_text", "my_text": "Mine."}
    assert VIDEO_NOTES_LINE in await _reply(_state(), {**mine, "from_source": True})
    assert VIDEO_NOTES_LINE not in await _reply(_state(), mine)


async def test_replace_format_and_media_alone_do_not(monkeypatch):
    async def formatted(*_a, **_k):
        return "formatted", 0

    async def ok(*_a, **_k):
        return None

    monkeypatch.setattr("app.agents.graph.format_turn.open_bill", ok)
    monkeypatch.setattr("app.agents.graph.format_turn.close_bill", ok)
    monkeypatch.setattr("app.agents.graph.format_post.format_board_post", formatted)
    state = _state(_turn_message="Third: my own new text", _user_id="u1")
    for action in ({**EDIT, "mode": "replace", "instruction": "Third: my own new text"},
                   {**EDIT, "mode": "format", "instruction": ""},
                   {**EDIT, "instruction": "", "photos": [1]}):
        reply = await _reply(state, action)
        assert reply and VIDEO_NOTES_LINE not in reply
        assert action["mode"] == "polish" or "Updated" in reply or "ormatted" in reply, reply  # it did change
        state["_v2_ledger"] = None


@pytest.mark.parametrize("text", [None, TEXT])
async def test_a_failed_or_unchanged_edit_says_nothing_and_leaves_it_to_the_next(world, text):
    world["text"] = text
    state = _state()
    reply = await _reply(state, EDIT)
    assert reply and VIDEO_NOTES_LINE not in reply and not state.get(VIDEO_NOTES_TOLD_KEY)
    assert (await _reply({**state, "_v2_ledger": None}, ADD)).count(VIDEO_NOTES_LINE) == 1


def test_an_edit_lost_to_a_save_made_elsewhere_says_nothing():
    state = {**_state(), "_turn_done": [{"kind": "updated", "post_id": "p1"}], TURN_LOST_KEY: ["p1"]}
    summary = {"updated": 1, "notes": ["kept yours"]}
    assert with_video_note(state, summary, True) == summary and not state.get(VIDEO_NOTES_TOLD_KEY)
    state[TURN_LOST_KEY] = None
    assert with_video_note(state, summary, True)["notes"] == [VIDEO_NOTES_LINE, "kept yours"]


async def test_a_mixed_batch_says_it_once_and_the_next_turn_again():
    state = _state()
    assert (await _reply(state, EDIT, CREATE, ADD)).count(VIDEO_NOTES_LINE) == 1
    state["_turn"] = {"task_id": "t2"}
    assert (await _reply(state, ADD, EDIT)).count(VIDEO_NOTES_LINE) == 1


@pytest.fixture()
def links(monkeypatch):
    async def read(url, state, **_k):
        meta = VIDEO if url == WATCH else ARTICLE
        await asyncio.sleep(0)
        text = "Notes of it, " * 20
        state.update({"_parsed_content": text, "_parsed_url": url, "_parsed_meta": dict(meta)})
        return {"success": True, "source_type": meta["source_type"], "cleaned_length": len(text)}

    async def seconds(_video_id):
        return 60

    monkeypatch.setattr(context, "extract_link_content_impl", read)
    monkeypatch.setattr("app.agents.tools.link_tools.youtube.readable_seconds", seconds)


async def test_a_video_read_before_a_page_in_one_turn_still_counts(links):
    for first, second, told in ((WATCH, PAGE, True), (PAGE, WATCH, True), (PAGE, "https://blog.test/b", False)):
        for action in (EDIT, ADD, CREATE, {**CREATE, "from_source": False}):
            state = _state(meta=None, _parsed_url=None, _parsed_content=None, _session_id="s1",
                           _turn_message=f"{first} and {second}")
            ctx = FakeCtx(state, invocation_id="i1")
            assert (await read_link(ctx, first))["success"] and (await read_link(ctx, second))["success"]
            assert bool(state.get(VIDEO_READ_KEY)) is told and state["_parsed_url"] == second
            assert (VIDEO_NOTES_LINE in await _reply(state, action)) is told
        # The page alone is written from its link: not the video's notes.
        if first == WATCH:
            state[VIDEO_NOTES_TOLD_KEY], state["_v2_ledger"] = None, None
            reply = await _reply(state, {"kind": "create", "brief": "b", "source": "link", "url": second})
            assert VIDEO_NOTES_LINE not in reply


async def test_a_stored_video_taken_again_counts_and_the_next_turn_starts_clean(links):
    state = _state(_session_id="s1")
    assert (await read_link(FakeCtx(state, invocation_id="i1"), WATCH))["success"] and state[VIDEO_READ_KEY] is True
    state["posts"] = []
    routing.domain_entry_node(FakeCtx(state, [text_event("user", "hi")]), None)
    assert state[VIDEO_READ_KEY] is False and state["_parsed_fresh"] is False


def test_the_field_is_the_home_agents_alone():
    kinds = {k["properties"]["kind"]["enum"][0]: k["properties"] for k in batch_schema()["items"]["anyOf"]}
    assert [k for k, fields in kinds.items() if "from_source" in fields] == ["create", "edit", "thread"]
    assert "from_source" not in PostPlan.model_json_schema()["properties"]  # the older planner's schema as it was
    action = Batch.model_validate({"actions": [CREATE]}).actions[0]
    assert post_plan(_state(), action)["from_source"] is True
