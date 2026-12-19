"""An explicit number of threads writes that many whole threads.

"Write 2 threads" (the chat) and an AI app's ``count: 2`` with a thread format saved one draft: normalize_plan set one thread for every thread plan.
"""

import json

import pytest

from app.agents import model_config
from app.agents.graph.pipeline.dispatch import create_dispatch_node
from app.agents.graph.pipeline.planner import MAX_COUNT, normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from tests.support.fakes.graph import FakeCtx, stub_batch_guard_embeddings, writer_slot

WRITER_SLUG = "sonnet"
THREAD_TYPE = {"name": "Thread", "slug": "thread"}


def _state(message="write 2 threads about tea", **extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "_turn_message": message,
             "social_connection_platform": "x"}
    state.update(extra)
    return state


def _thread_plan(**fields):
    return PostPlan(brief="tea", is_thread=True, **fields)


class TestNormalizePlan:
    def test_an_explicit_count_of_threads_writes_that_many(self):
        state = _state(language=[{"name": "English"}, {"name": "Spanish"}])
        norm = normalize_plan(state, _thread_plan(count=2, count_explicit=True, count_quote="2 threads"))
        assert norm.is_thread is True
        assert norm.total_posts == 2
        assert norm.languages == ["English"]  # threads stay in the first language

    def test_the_count_is_clamped_to_the_most_in_one_go(self):
        norm = normalize_plan(_state("write 25 threads"),
                              _thread_plan(count=25, count_explicit=True, count_quote="25 threads"))
        assert norm.total_posts == MAX_COUNT

    def test_the_thread_post_type_with_a_count_writes_that_many(self):
        """The API's thread format is the session's Thread post type, the count in its message."""
        state = _state("Write 3 different short threads about:\n\ntea", post_type=THREAD_TYPE)
        plan = PostPlan(brief="tea", count=3, count_explicit=True, count_quote="3 different short threads")
        norm = normalize_plan(state, plan)
        assert (norm.is_thread, norm.total_posts) == (True, 3)

    def test_a_part_count_is_still_one_thread(self):
        norm = normalize_plan(_state("write a 4-part thread"), _thread_plan(thread_parts=4))
        assert (norm.total_posts, norm.thread_parts) == (1, 4)

    @pytest.mark.parametrize("count, explicit", [(0, False), (1, True)])
    def test_no_count_or_one_is_one_thread(self, count, explicit):
        norm = normalize_plan(_state("write a thread about tea"),
                              _thread_plan(count=count, count_explicit=explicit, count_quote="a thread"))
        assert (norm.is_thread, norm.total_posts) == (True, 1)

    def test_a_count_from_an_earlier_turn_does_not_make_threads(self):
        """The planner carried "write 3 posts" into this turn's "now a thread": not quoted -> one."""
        norm = normalize_plan(_state("now write a thread about tea"),
                              _thread_plan(count=3, count_explicit=True, count_quote="write 3 posts"))
        assert (norm.is_thread, norm.total_posts) == (True, 1)

    def test_a_refused_thread_is_one_post(self):
        norm = normalize_plan(_state("write a thread", social_connection_platform="linkedin"), _thread_plan())
        assert (norm.is_thread, norm.total_posts) == (False, 1)
        assert norm.thread_refusal_note

    def test_a_refused_thread_count_is_that_many_posts(self):
        norm = normalize_plan(_state(social_connection_platform="linkedin"),
                              _thread_plan(count=2, count_explicit=True, count_quote="2 threads"))
        assert (norm.is_thread, norm.total_posts) == (False, 2)


@pytest.fixture
def _pinned_writer(db, monkeypatch):
    stub_batch_guard_embeddings(monkeypatch)
    model_config.reset_model_configs()
    monkeypatch.setattr(model_config, "_model_configs",
                        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


_THREADS = (
    ["Green tea is picked young.", "Steep it at 80 degrees, never boiling."],
    ["Black tea is fully oxidised.", "It takes boiling water and four minutes."],
    ["Oolong sits between the two.", "Rinse it once, then steep it short."],
)


def _thread_writer(_node=None, _brief=None, *, run_id="post0-try1", **_kw):
    parts = _THREADS[writer_slot(run_id) % len(_THREADS)]
    return json.dumps({"text": parts[0], "parts": parts})


async def test_two_threads_fan_out_to_two_thread_writers(_pinned_writer):
    state = _state(models={"slug": WRITER_SLUG}, post_type=THREAD_TYPE)
    ctx = FakeCtx(state, run_node=_thread_writer)
    plan = {"brief": "tea", "is_thread": True, "count": 2, "count_explicit": True, "count_quote": "2 threads",
            "angles": ["how green tea is picked", "why black tea boils"]}

    events = [ev async for ev in create_dispatch_node(ctx, plan)]

    summary = next(ev.output for ev in reversed(events) if getattr(ev, "output", None))
    assert (summary["created"], summary["failed"]) == (2, 0)
    briefs = [c["node_input"] for c in ctx.run_calls]
    assert len(briefs) == 2
    assert all("option" in b and "different thread" in b for b in briefs)
    saved = [v for k, v in state.items() if k.startswith("_pending_post:")]
    assert sorted(len(p["parts"]) for p in saved) == [2, 2]
    assert len({p["parts"][0] for p in saved}) == 2
