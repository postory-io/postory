"""Agent v2 looks at a chat photo only when the request needs it (the rule, for photos).

Chat: a message that only asked to put a video and a cover on a YouTube post spent ~4.3 s
reading the cover photo before the agent ran (``agent_source`` read every new photo). Pinned here: the
source node reads no photo and bills nothing; ``look_at_photo`` is the first look (no question: what the
photo shows) and bills as the old read did; every model that lists an unseen photo is told it was not
seen; a photo sent with no words is looked at by the agent first.
"""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import nodes as v2_nodes, tools
from app.agents.graph.pipeline import photo_notes
from app.agents.shared.constants import TURN_RECORD_KEY
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

PHOTO = {"id": "ph1", "n": 1, "r2_key": "k1", "mime": "image/jpeg", "url": "https://cdn/1.jpg"}
VIDEO = {"id": "v1", "n": 2, "r2_key": "k2", "mime": "video/mp4", "url": "https://cdn/2.mp4"}
NOTE = {"summary": "a white cup on a desk", "details": "morning light", "text": "", "v": 1, "failed": False}


def _state(message: str = "add it to post 1", **extra) -> dict:
    return {"posts": [], "_session_id": "s1", "_turn_message": message, "chat_photos": [PHOTO, VIDEO],
            "_turn_meta": {"photos": ["ph1", "v1"]}, TURN_RECORD_KEY: {"task_id": "task-1"}, **extra}


async def test_the_source_node_reads_no_photo_and_bills_nothing(monkeypatch):
    async def no_read(*a, **k):
        pytest.fail("no photo is read before the agent")

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.read_photo", no_read)
    monkeypatch.setattr(v2_nodes, "apply_router_skills", lambda *a: None)
    ctx = FakeCtx(_state(), invocation_id="inv1")
    events = [e async for e in v2_nodes.agent_source_node(ctx, None)]
    chips = [p.text for e in events if e.content is not None for p in e.content.parts or [] if p.text]
    assert "[progress:read_photos]" not in chips
    assert photo_notes.NOTES_KEY not in ctx.state
    assert not photo_notes.photos_read_this_turn(ctx.state)


async def test_a_first_look_with_no_question_keeps_the_note_and_bills(monkeypatch):
    seen = {}

    async def fake_read(entry, focus):
        seen["focus"] = focus
        return dict(NOTE)

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.read_photo", fake_read)
    ctx = FakeCtx(_state("write a post about this photo"), invocation_id="inv1")
    out = await tools.look_at_photo(ctx, 1)
    assert out["success"] and out["summary"] == NOTE["summary"] and seen["focus"] is None
    assert ctx.state[photo_notes.NOTES_KEY]["ph1"]["summary"] == NOTE["summary"]
    assert photo_notes.photos_read_this_turn(ctx.state)


async def test_a_video_is_never_looked_at(monkeypatch):
    async def no_read(*a, **k):
        pytest.fail("a video is never sent to the vision reader")

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.read_photo", no_read)
    ctx = FakeCtx(_state(), invocation_id="inv1")
    out = await tools.look_at_photo(ctx, 2)
    assert out["error"] == "video" and not photo_notes.photos_read_this_turn(ctx.state)


def test_an_unseen_photo_is_listed_as_unseen_with_its_rule():
    state = _state()
    block = photo_notes.photos_block(state)
    assert f"Photo 1 (SENT NOW with this message) (newest): {photo_notes.UNSEEN}." in block
    assert photo_notes.UNSEEN_RULE in block
    state[photo_notes.NOTES_KEY] = {"ph1": dict(NOTE)}
    block = photo_notes.photos_block(state)
    assert photo_notes.UNSEEN_RULE not in block and NOTE["summary"] in block


def test_a_photo_sent_with_no_words_is_looked_at_first():
    state = _state(message="")
    facts = photo_notes.photos_facts(state)
    assert "with no words. Look at it first (look_at_photo), then in two" in facts
    state[photo_notes.NOTES_KEY] = {"ph1": dict(NOTE)}  # read already (today's v1 read): no look asked
    assert "with no words. In two" in photo_notes.photos_facts(state)


# --- a photo sent with no words is read before the agent ------------------------------------ #
# Chat: the rule said "Look at it first (look_at_photo)", the agent called no tool and replied with a
# non-answer. agent_source now reads such a photo by look_at_photo's own read and charge; every turn with words
# still reads nothing.


def _source_ctx(monkeypatch, state: dict, reads: list) -> FakeCtx:
    async def fake_read(entry, focus):
        reads.append((entry["id"], focus))
        return dict(NOTE)

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.read_photo", fake_read)
    monkeypatch.setattr(v2_nodes, "apply_router_skills", lambda *a: None)
    return FakeCtx(state, invocation_id="inv1")


def _chips(events) -> list[str]:
    return [p.text for e in events if e.content is not None for p in e.content.parts or [] if p.text]


async def test_a_photo_sent_with_no_words_is_read_once_and_bills_as_look_at_photo(monkeypatch):
    from app.services.turn_credits import TURN_CHARGES_KEY

    reads: list = []
    ctx = _source_ctx(monkeypatch, _state(message="  "), reads)
    events = [e async for e in v2_nodes.agent_source_node(ctx, None)]
    assert reads == [("ph1", None)]  # the photo only: never the video sent with it
    assert "[progress:read_photos]" in _chips(events)
    assert ctx.state[photo_notes.NOTES_KEY]["ph1"]["summary"] == NOTE["summary"]
    assert ctx.state[photo_notes.PHOTOS_READ_KEY] == {"turn": "task-1"}
    assert photo_notes.turn_status(ctx.state)["read"] == [1]
    # The same charge a look_at_photo of it makes.
    looked = FakeCtx(_state(message="what is this?"), invocation_id="inv1")
    await tools.look_at_photo(looked, 1)
    assert ctx.state[TURN_CHARGES_KEY] == looked.state[TURN_CHARGES_KEY] and ctx.state[TURN_CHARGES_KEY]
    # The rule now says what to say, with no look asked.
    assert "with no words. In two" in photo_notes.photos_facts(ctx.state)


@pytest.mark.parametrize("posts, sent, words, by_code", [
    ([], ["ph1"], "", True),
    ([], ["ph1", "v1"], "", False),                      # a video came with it: the agent says what it can do with that
    ([{"id": "p1", "post": "x"}], ["ph1"], "", False),   # it may be the photo the agent asked for, to attach
    ([], ["ph1"], "write about it", False),              # words: never read before the agent
])
async def test_a_photo_with_no_words_the_credits_did_not_cover_is_answered_with_its_price(
        monkeypatch, posts, sent, words, by_code):
    """Chat: the agent, given an empty message, answered that nothing was needed and dropped the price."""
    from types import SimpleNamespace

    async def short(*a):
        return None, SimpleNamespace(cost=7.0, balance=6.0)

    async def same(_state, text):
        return text

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.look", short)
    monkeypatch.setattr(v2_nodes, "localize_reply", same)
    monkeypatch.setattr(v2_nodes, "read_post_media", _nothing)
    monkeypatch.setattr(v2_nodes, "read_board_locks", _nothing)
    ctx = _source_ctx(monkeypatch, _state(message=words, posts=posts, _turn_meta={"photos": sent}), [])
    events = [e async for e in v2_nodes.agent_source_node(ctx, None)]
    said = [c for c in _chips(events) if not c.startswith("[progress:")]
    routes = [e.actions.route for e in events if e.actions.route]
    if not by_code:
        assert said == [] and routes == [v2_nodes.AGENT_ROUTE]
        return
    assert routes == [] and ctx.state["_noop"] is True
    assert said == ["Photo 1 not looked at: your credits did not cover it. This needs 7 credits and you have 6. Buy "
                    "credits and send it again.\n\n[Buy credits](/settings/billing?buy=credits&need=1)"]


async def _nothing(_state):
    return None


@pytest.mark.parametrize("message", ["add this to the post", "what's on this photo?"])
async def test_a_photo_sent_with_words_is_not_read_before_the_agent(monkeypatch, message):
    reads: list = []
    ctx = _source_ctx(monkeypatch, _state(message=message), reads)
    events = [e async for e in v2_nodes.agent_source_node(ctx, None)]
    assert reads == [] and "[progress:read_photos]" not in _chips(events)
    assert not photo_notes.photos_read_this_turn(ctx.state) and photo_notes.TURN_STATUS_KEY not in ctx.state


async def test_a_video_or_elements_photo_with_no_words_is_not_read(monkeypatch):
    reads: list = []
    brand = {"id": "bk1", "n": 3, "r2_key": "k3", "mime": "image/png", "brand": {"name": "logo"}}
    ctx = _source_ctx(monkeypatch, _state(
        message="", chat_photos=[PHOTO, VIDEO, brand],
        _turn_meta={"photos": ["v1"], "element_photos": [{"id": "bk1", "by": "message"}]}), reads)
    [e async for e in v2_nodes.agent_source_node(ctx, None)]
    assert reads == [] and not photo_notes.photos_read_this_turn(ctx.state)


async def test_a_photo_already_seen_is_not_read_again(monkeypatch):
    reads: list = []
    ctx = _source_ctx(monkeypatch, _state(message="", **{photo_notes.NOTES_KEY: {"ph1": dict(NOTE)}}), reads)
    [e async for e in v2_nodes.agent_source_node(ctx, None)]
    assert reads == [] and not photo_notes.photos_read_this_turn(ctx.state)


async def test_a_failed_read_with_no_words_is_said_and_bills_nothing(monkeypatch):
    async def fail(entry, focus):
        raise TimeoutError("slow")

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.read_photo", fail)
    monkeypatch.setattr(v2_nodes, "apply_router_skills", lambda *a: None)
    ctx = FakeCtx(_state(message=""), invocation_id="inv1")
    [e async for e in v2_nodes.agent_source_node(ctx, None)]
    assert not photo_notes.photos_read_this_turn(ctx.state)
    assert photo_notes.turn_status(ctx.state)["failed"] == [1]
    assert "could not be read this turn" in photo_notes.photos_facts(ctx.state)
