"""Details sent right after a post was made rewrite that post.

"Write an X post about our candle" → one post → "it smells of lavender, 200 g,
hand-poured" planned the default three NEW posts. A create turn now leaves a
structured fact (its request, the ids it wrote, its count per language) for the
next turn only; when the planner reads the message as details added to those
posts (``adds_details``), code keeps that count and replaces those posts.
"""

import pytest

from app.agents.graph.finalize import _create_message
from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.last_created import (
    LAST_CREATED_KEY,
    PENDING_CREATED_KEY,
    last_created,
    last_created_block,
    remember_created,
    start_turn_created,
)
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.routing import domain_entry_node
from app.agents.tools.in_progress import get_in_progress_archived_ids
from tests.support.fakes.graph import FakeCtx, text_event
from tests.support.fakes.redis import fake_redis  # noqa: F401 — fixture import

# The node module's autouse fixtures (offline batch guard, pinned writer model).
from tests.test_graph_dispatch_node import (  # noqa: F401
    WRITER_SLUG,
    _offline_batch_guard,
    _pinned_model_config,
    _run,
    _state,
    _summary,
)

REQUEST = "Write an X post about our candle"
DETAILS = "it smells of lavender, 200 g, hand-poured"
UK_REQUEST = "Напиши один пост для X про нашу свічку"
UK_DETAILS = "пахне лавандою, 200 г, ручна робота"
CANDLE = {"id": "c1", "post": "Our candle is here.", "model": WRITER_SLUG,
          "content_platform": "x", "requested_char_limit": None}


def _enter(state, message):
    """A new turn: the entry node stashes the message and moves the pending fact."""
    domain_entry_node(FakeCtx(state, [text_event("user", message)]), message)
    return state


def _after_one_post(request=REQUEST, details=DETAILS, posts=None, count=1, **extra):
    """State on the turn after ``request`` wrote ``posts`` (default: one candle post)."""
    posts = posts if posts is not None else [dict(CANDLE)]
    state = _state(posts=[], **extra)
    _enter(state, request)
    state["posts"] = posts
    remember_created(state, [p["id"] for p in posts], count)
    return _enter(state, details)


# --- the fact ---------------------------------------------------------------

def test_the_fact_reaches_the_next_turn_only():
    state = _after_one_post()
    assert not state[PENDING_CREATED_KEY]
    fact = last_created(state)
    assert fact["count"] == 1 and [p["id"] for p in fact["posts"]] == ["c1"]
    assert REQUEST in fact["request"]
    assert "c1" in last_created_block(state) and REQUEST in last_created_block(state)

    _enter(state, "now one about our soap")
    assert state[LAST_CREATED_KEY] is None
    assert last_created(state) is None and last_created_block(state) == ""


def test_posts_gone_from_the_board_leave_no_fact():
    state = _after_one_post()
    state["posts"] = [{"id": "other", "post": "x"}]
    assert last_created(state) is None


def test_a_turn_that_wrote_nothing_leaves_no_fact():
    state = _state()
    remember_created(state, [], 1)
    start_turn_created(state)
    assert last_created(state) is None


# --- the count rule from the fact -------------------------------------------

def _details_plan(**extra):
    return PostPlan(brief="candle: lavender, 200 g, hand-poured", adds_details=True, **extra)


@pytest.mark.parametrize("request_text, details", [(REQUEST, DETAILS), (UK_REQUEST, UK_DETAILS)])
def test_details_rewrite_the_one_post_not_three(request_text, details):
    state = _after_one_post(request_text, details)
    norm = normalize_plan(state, _details_plan())
    assert norm.total_posts == 1
    assert norm.details_rewrite_ids == ["c1"]
    assert norm.revise_source_texts == ["Our candle is here."]


def test_details_keep_the_earlier_requests_count():
    posts = [dict(CANDLE, id=f"c{i}") for i in range(1, 4)]
    state = _after_one_post("write 3 posts about our candle", DETAILS, posts=posts, count=3)
    norm = normalize_plan(state, _details_plan())
    assert norm.total_posts == 3
    assert norm.details_rewrite_ids == ["c1", "c2", "c3"]


def test_a_count_quoted_from_the_earlier_request_yields_to_the_fact():
    posts = [dict(CANDLE, id="c1"), dict(CANDLE, id="c2")]
    state = _after_one_post("write 2 posts about our candle", DETAILS, posts=posts, count=2)
    plan = _details_plan(count=1, count_explicit=True, count_quote="our candle")
    assert normalize_plan(state, plan).total_posts == 2


def test_a_count_this_message_names_stands():
    state = _after_one_post(details="lavender, 200 g — make it 2 posts")
    plan = _details_plan(count=2, count_explicit=True, count_quote="2 posts")
    assert normalize_plan(state, plan).total_posts == 2


def test_the_rewrite_keeps_the_earlier_requests_destination():
    state = _after_one_post()
    plan = _details_plan(count=1, count_explicit=True, count_quote="an X post",
                         destination_platform="x", destination_quote="an X post")
    normalize_plan(state, plan)
    assert state["_turn_destination_platform"] == "x"


@pytest.mark.parametrize("plan", [
    PostPlan(brief="soap"),  # the planner read a new request
    PostPlan(brief="candle", adds_details=True, archive_first="selected", count=1,
             count_explicit=True),  # a recreate of the selected post is its own path
])
def test_no_rewrite_without_the_planners_reading_or_on_another_path(plan):
    state = _after_one_post(selected_post_id="c1")
    norm = normalize_plan(state, plan)
    assert norm.details_rewrite_ids == []


def test_a_fresh_request_with_no_prior_post_still_gets_the_default():
    state = _enter(_state(), "write about our candle")
    norm = normalize_plan(state, _details_plan())
    assert norm.total_posts == DEFAULT_COUNT and norm.details_rewrite_ids == []
    assert not state["_turn_destination_platform"]


def test_a_thread_rewritten_with_details_stays_a_thread():
    thread = dict(CANDLE, post="a", parts=["a", "b", "c"], is_thread=True)
    state = _after_one_post("write a thread about our candle", DETAILS, posts=[thread])
    norm = normalize_plan(state, _details_plan())
    assert norm.is_thread and norm.thread_parts == 3 and norm.total_posts == 1


# --- the turn ---------------------------------------------------------------

async def test_the_turn_replaces_the_earlier_post_and_records_itself(monkeypatch):
    briefs = []

    async def _writer(ctx, slug, brief, norm, index, guard):
        briefs.append(brief)
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", _writer)
    state = _after_one_post(_session_id="t033-rewrite")

    summary = _summary(await _run(FakeCtx(state), {
        "brief": "candle: lavender, 200 g, hand-poured", "adds_details": True,
    }))

    assert summary["created"] == 1 and len(briefs) == 1
    assert state["posts"] == [] and [p["id"] for p in state["archived_posts"]] == ["c1"]
    assert "Our candle is here." in briefs[0] and "Earlier version" in briefs[0]
    assert any("Replaced 1 earlier post" in n for n in summary["notes"])
    # This rewrite is itself the last turn's post for one more detail.
    assert state[PENDING_CREATED_KEY]["post_ids"] == ["new0"]
    assert state[PENDING_CREATED_KEY]["count"] == 1


async def test_details_rewrite_restores_the_selected_post_when_every_writer_fails(monkeypatch, fake_redis):
    original = dict(CANDLE, archived_at=None)
    old_archive = dict(
        CANDLE, id="old", post="an older archived post", archived_at="2026-01-01T00:00:00+00:00",
    )
    session_id = "t033-failed-details-rewrite"
    state = _after_one_post(
        posts=[dict(original)], selected_post_id="c1", archived_posts=[dict(old_archive)],
        _session_id=session_id,
    )
    writer_calls, restored_counts = [], []
    restore = dispatch.restore_turn_archive_core

    async def _failed_writer(ctx, slug, brief, norm, index, guard):
        # The actual adds_details path archived the prior version before writing.
        assert norm.details_rewrite_ids == ["c1"]
        assert ctx.state["posts"] == []
        assert "c1" in get_in_progress_archived_ids(session_id)
        writer_calls.append(index)
        return {"success": False, "reason": "the writer timed out."}

    def _restore(state, ids, selected):
        count = restore(state, ids, selected)
        restored_counts.append(count)
        return count

    monkeypatch.setattr(dispatch, "run_one_post", _failed_writer)
    monkeypatch.setattr(dispatch, "restore_turn_archive_core", _restore)
    summary = _summary(await _run(FakeCtx(state), {
        "brief": "candle: lavender, 200 g, hand-poured", "adds_details": True,
    }))

    assert writer_calls == [0]
    assert summary["created"] == 0 and summary["failed"] == 1
    assert restored_counts == [1]
    assert state["posts"] == [original]
    assert state["selected_post_id"] == "c1"
    assert state["archived_posts"] == [old_archive]
    assert state["_selection_replace_pending"] is False
    assert state["_turn_archived_count"] == 0
    assert state["_turn_archive_offered"] == 0
    assert get_in_progress_archived_ids(session_id) == set()
    assert state[PENDING_CREATED_KEY] is None
    assert not any(key.startswith("_pending_post:") for key in state)
    assert not state.get("_noop")

    reply, _ = _create_message(FakeCtx(state), summary)
    assert reply.startswith("Failed: the writer timed out.")
    assert "Your earlier post is unchanged." in reply
    assert "Replaced" not in reply
    assert state["_noop"] is True  # finalization marks the failed rewrite as not billable


async def test_a_plain_create_records_its_count_per_language(monkeypatch):
    async def _writer(ctx, slug, brief, norm, index, guard):
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", _writer)
    state = _enter(_state(language=[{"name": "English"}, {"name": "Ukrainian"}]), "write about tea")
    await _run(FakeCtx(state), {"brief": "tea"})
    assert state[PENDING_CREATED_KEY]["count"] == 1
    assert len(state[PENDING_CREATED_KEY]["post_ids"]) == 2
