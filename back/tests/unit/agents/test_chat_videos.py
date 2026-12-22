"""The chat watches a video when a request needs it: the tool, the note every model gets, a video
sent with no words, and the whole speech for the writers. The read itself is ``videos.notes`` (its own tests)."""

from __future__ import annotations

import uuid

import pytest

from app.agents.graph.agent_v2 import nodes as v2_nodes, tools
from app.agents.graph.pipeline import chat_videos, photo_notes
from app.agents.shared.constants import TURN_RECORD_KEY
from app.agents.shared.state_helpers import AGENT_V2_TURN_KEY
from app.services.plan_limits.shortfall import CreditShortfall
from app.services.videos import notes, read
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

ASSET, USER = uuid.uuid4(), uuid.uuid4()


def _state(message="caption for it", seconds=20.0, **extra) -> dict:
    video = {"id": "v1", "n": 1, "r2_key": "k", "mime": "video/mp4", "url": "https://cdn/v.mp4",
             "source_asset_id": str(ASSET), "seconds": seconds}
    return {"posts": [], "_session_id": "s1", "_user_id": str(USER), "_turn_message": message, "chat_photos": [video],
            "_turn_meta": {"photos": ["v1"]}, TURN_RECORD_KEY: {"task_id": "t1"}, AGENT_V2_TURN_KEY: True, **extra}


def _reading(said="Pour slowly.", status=notes.READY, credits=3.0):
    return notes.Reading(ASSET, status, 20.0, credits, "latte art", "a cafe", "STEP 1", said, "en", True)


@pytest.fixture()
def reads(monkeypatch):
    """``notes.start`` answered by ``reads.answer`` (an exception is raised); ``reads.asked`` counts."""
    class Box:
        answer: object = _reading()
        asked = 0

    box = Box()

    def start(db, user, asset_id, *, beside=0.0):
        box.asked += 1
        assert asset_id == ASSET
        if isinstance(box.answer, BaseException):
            raise box.answer
        return box.answer

    class Db:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

        def get(self, model, key):
            return object()

    monkeypatch.setattr(notes, "start", start)
    monkeypatch.setattr("app.database.SessionLocal", Db)
    monkeypatch.setattr(v2_nodes, "apply_router_skills", lambda *a: None)
    return box


async def test_watching_gives_the_agent_the_words_and_keeps_the_note(reads):
    ctx = FakeCtx(_state(), invocation_id="i")
    out = await tools.watch_video(ctx, 1)
    assert out["success"] and out["said"] == "Pour slowly." and out["credits_charged"] == 3
    facts = photo_notes.photos_facts(ctx.state)
    assert "Said in it (en, word for word): Pour slowly." in facts and "NOT watched" not in facts
    assert photo_notes.WATCH_RULE not in facts


async def test_the_same_file_sent_again_is_known(reads):
    ctx = FakeCtx(_state(), invocation_id="i")
    await tools.watch_video(ctx, 1)
    again = {**ctx.state["chat_photos"][0], "id": "v2", "n": 2}
    ctx.state["chat_photos"] = [*ctx.state["chat_photos"], again]
    assert photo_notes.notes(ctx.state)["v2"]["said"] == "Pour slowly."


@pytest.mark.parametrize("answer, error", [
    (notes.VideoNotReadable(notes.TOO_LONG), notes.TOO_LONG),
    (read.VideoReadError(read.UNREADABLE), "read_failed"),
    (_reading(status=notes.FAILED), "read_failed"),
])
async def test_a_video_not_read_says_why_and_keeps_it_unwatched(reads, answer, error):
    reads.answer = answer
    ctx = FakeCtx(_state(), invocation_id="i")
    out = await tools.watch_video(ctx, 1)
    assert (out["success"], out["error"]) == (False, error) and out["message"]
    assert "Pour" not in photo_notes.photos_facts(ctx.state)


async def test_credits_that_do_not_cover_it_are_said_with_their_numbers(reads):
    reads.answer = CreditShortfall(reason="video_read", cost=8, balance=6, current=0, limit=None, plan="free")
    out = await tools.watch_video(FakeCtx(_state(), invocation_id="i"), 1)
    assert out["error"] == "credit_limit" and "8" in out["message"] and "6" in out["message"]


async def test_a_number_that_is_no_video(reads):
    assert (await tools.watch_video(FakeCtx(_state(), invocation_id="i"), 4))["error"] == "no_such_video"
    assert reads.asked == 0


# --- a video sent with no words -------------------------------------------------------------------------- #
async def _source(state):
    ctx = FakeCtx(state, invocation_id="i")
    events = [e async for e in v2_nodes.agent_source_node(ctx, None)]
    chips = [p.text for e in events if e.content is not None for p in e.content.parts or [] if p.text]
    return ctx, chips


async def test_a_short_video_with_no_words_is_watched_and_a_caption_offered(reads):
    ctx, chips = await _source(_state(message=""))
    assert reads.asked == 1 and "[progress:read_videos]" in chips
    facts = photo_notes.photos_facts(ctx.state)
    assert "it was watched" in facts and "offer to write a caption" in facts


async def test_one_longer_than_an_hour_is_not_offered(reads):
    ctx, _ = await _source(_state(message="", seconds=4000.0))
    assert reads.asked == 0 and "longer than 60 minutes" in photo_notes.photos_facts(ctx.state)


async def test_a_video_with_words_is_never_watched_before_the_agent(reads):
    ctx, _ = await _source(_state(message="add it to post 1"))
    assert reads.asked == 0 and photo_notes.WATCH_RULE in photo_notes.photos_facts(ctx.state)


# --- the writers get a long video's whole speech ---------------------------------------------------------- #
async def test_the_writers_get_the_whole_speech_when_the_note_holds_its_start(reads, monkeypatch):
    long = "word " * 1000
    reads.answer = _reading(said=long)
    ctx = FakeCtx(_state(), invocation_id="i")
    await tools.watch_video(ctx, 1)
    note = ctx.state[photo_notes.NOTES_KEY]["v1"]
    assert note["said_cut"] and len(note["said"]) == photo_notes.FIELD_CHARS
    monkeypatch.setattr(notes, "current", lambda db, user_id, asset_id: _reading(said=long))
    block = await chat_videos.writer_videos(ctx.state)
    assert long.strip() in block and "Video 1" in block
    ctx.state[chat_videos.CREATE_VIDEOS_KEY] = [7]  # a create about something else
    assert await chat_videos.writer_videos(ctx.state) == ""


async def test_a_short_speech_is_in_the_note_alone(reads):
    ctx = FakeCtx(_state(), invocation_id="i")
    await tools.watch_video(ctx, 1)
    assert await chat_videos.writer_videos(ctx.state) == ""


# --- a caption for a watched video never retells it ------------------------------------------ #
async def test_writers_of_a_watched_video_get_the_caption_rule_and_others_do_not(reads):
    ctx = FakeCtx(_state(), invocation_id="i")
    assert photo_notes.CAPTION_RULE not in photo_notes.photos_block(ctx.state, writes=True)  # not watched yet
    await tools.watch_video(ctx, 1)
    assert photo_notes.CAPTION_RULE in photo_notes.photos_block(ctx.state, writes=True)
    from app.agents.graph.pipeline.chat_source import chat_source_block

    assert photo_notes.CAPTION_RULE in chat_source_block(ctx.state)  # an edit's writer
    assert photo_notes.CAPTION_RULE not in photo_notes.photos_block(ctx.state)  # a planner
    assert photo_notes.CAPTION_RULE not in photo_notes.photos_facts(ctx.state)  # the agent that answers
