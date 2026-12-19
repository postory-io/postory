"""A redo of ONE thread with this turn's number of threads writes that many.

"Redo it as 2 threads" on one selected (or one numbered) thread wrote one thread and said
nothing of the count: normalize_plan kept one thread for every redo. A plain post's redo with
a count already writes N in its place; a thread's now does the same (the fan-out).
"""

import pytest

from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.planner import MAX_COUNT, normalize_plan
from app.agents.graph.pipeline.regeneration import COMBINE_KEY, REGENERATE_IDS_KEY
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.tools.post_order import SLOT_BEFORE_KEY, SLOT_INDEX_KEY
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_dispatch_node import (  # noqa: F401
    _offline_batch_guard, _pinned_model_config, _run, _state, _summary,
)

THREAD = {"id": "p1", "post": "Tea one.", "parts": ["Tea one.", "Tea two.", "Tea three."], "is_thread": True}


def _board(message="redo it as 2 threads", selected="p1", **extra):
    posts = [{"id": "p0", "post": "Coffee post."}, dict(THREAD), {"id": "p2", "post": "Water post."}]
    extra.setdefault("social_connection_platform", "x")
    state = _state(posts=posts, _turn_message=message, language=[{"name": "English"}], **extra)
    state["post_type"] = {"name": "Post", "slug": "post"}
    if selected:
        state["selected_post_id"] = selected
    return state


def _redo(count=2, quote="2 threads", **fields):
    fields.setdefault("redo_kind", "new_versions")
    return PostPlan(brief="new versions of the thread", count=count, count_explicit=count > 0,
                    count_quote=quote, is_thread=True, **fields)


class TestNormalizePlan:
    def test_a_selected_threads_redo_with_a_count_writes_that_many_threads(self):
        state = _board()
        state[REGENERATE_IDS_KEY] = ["p1"]
        norm = normalize_plan(state, _redo())
        assert (norm.is_thread, norm.total_posts) == (True, 2)
        assert norm.regeneration_ids == ["p1"] and norm.languages == ["English"]
        assert "Tea three." in norm.recreate_source_text  # each written from the whole thread

    def test_the_planners_selected_archive_takes_the_count_too(self):
        norm = normalize_plan(_board(), _redo(archive_first="selected"))
        assert (norm.is_thread, norm.total_posts) == (True, 2)
        # Archived after the writers, as the router id's redo: never before them.
        assert norm.plan.archive_first == "none" and norm.regeneration_ids == ["p1"]

    def test_one_new_version_of_the_selected_keeps_its_archive(self):
        norm = normalize_plan(_board("redo it"), _redo(count=0, quote="", archive_first="selected"))
        assert norm.total_posts == 1
        assert norm.plan.archive_first == "selected" and norm.regeneration_ids == []

    def test_a_numbered_thread_none_selected_writes_that_many(self):
        state = _board("redo post 2 as 3 threads", selected=None)
        state[REGENERATE_IDS_KEY] = ["p1"]
        norm = normalize_plan(state, _redo(count=3, quote="as 3 threads"))
        assert (norm.is_thread, norm.total_posts, norm.thread_parts) == (True, 3, 3)

    def test_the_count_is_clamped_to_the_most_in_one_go(self):
        state = _board("redo it as 25 threads")
        state[REGENERATE_IDS_KEY] = ["p1"]
        norm = normalize_plan(state, _redo(count=25, quote="25 threads"))
        assert norm.total_posts == MAX_COUNT

    @pytest.mark.parametrize("message, count, quote", [
        ("redo it", 0, ""),
        ("redo it as one thread", 1, "one thread"),
    ])
    def test_no_count_or_one_is_one_thread(self, message, count, quote):
        state = _board(message)
        state[REGENERATE_IDS_KEY] = ["p1"]
        norm = normalize_plan(state, _redo(count=count, quote=quote))
        assert (norm.is_thread, norm.total_posts) == (True, 1)

    def test_a_count_from_an_earlier_turn_is_one_thread(self):
        """"write 2 threads" carried into this turn's "redo it": not this turn's words."""
        state = _board("redo it")
        norm = normalize_plan(state, _redo(archive_first="selected", quote="write 2 threads"))
        assert (norm.is_thread, norm.total_posts) == (True, 1)

    def test_a_part_count_is_one_thread_of_that_many_parts(self):
        state = _board("redo it as a 4-part thread")
        state[REGENERATE_IDS_KEY] = ["p1"]
        norm = normalize_plan(state, _redo(count=0, quote="", thread_parts=4))
        assert (norm.total_posts, norm.thread_parts) == (1, 4)

    def test_several_threads_redone_keep_one_thread(self):
        state = _board("redo posts 2 and 3 as 4 threads", selected=None)
        state["posts"][2].update(parts=["Water one.", "Water two."], is_thread=True)
        state[REGENERATE_IDS_KEY] = ["p1", "p2"]
        norm = normalize_plan(state, _redo(count=4, quote="4 threads"))
        assert (norm.is_thread, norm.total_posts) == (True, 1)

    def test_a_combine_is_one_thread(self):
        state = _board("combine posts 2 and 3 into 2 threads", selected=None)
        state[REGENERATE_IDS_KEY] = ["p1", "p2"]
        state[COMBINE_KEY] = True
        norm = normalize_plan(state, _redo(quote="2 threads"))
        assert norm.total_posts == 1

    def test_a_refused_thread_is_that_many_posts(self):
        state = _board(social_connection_platform="linkedin")
        state[REGENERATE_IDS_KEY] = ["p1"]
        norm = normalize_plan(state, _redo())
        assert (norm.is_thread, norm.total_posts) == (False, 2)
        assert norm.thread_refusal_note

    def test_a_plain_posts_redo_with_a_count_is_unchanged(self):
        state = _board("redo it as 2 posts", selected="p0")
        state[REGENERATE_IDS_KEY] = ["p0"]
        norm = normalize_plan(state, PostPlan(brief="new versions", count=2, count_explicit=True,
                                              count_quote="2 posts", redo_kind="new_versions"))
        assert (norm.is_thread, norm.total_posts) == (False, 2)


def _writer(fail=()):
    async def writer(ctx, slug, brief, norm, index, guard):
        if index in fail:
            return {"success": False, "reason": "timeout"}
        pid = f"new{index}"
        ctx.state[f"_pending_post:{pid}"] = {"id": pid, "post": "a", "parts": ["a", "b", "c"], "is_thread": True}
        return {"success": True, "post_id": pid}
    return writer


REDO = {"brief": "new versions", "is_thread": True, "count": 2, "count_explicit": True,
        "count_quote": "2 threads", "redo_kind": "new_versions"}
#: The planner's archive of the selected post, no router id; a plain post's "as 2 posts" too.
NO_ID = {**REDO, "archive_first": "selected"}
PLAIN = {"brief": "new versions", "count": 2, "count_explicit": True, "count_quote": "2 posts",
         "redo_kind": "new_versions", "archive_first": "selected"}


@pytest.mark.parametrize("router_id", [True, False])
async def test_two_threads_replace_the_selected_one_in_its_slot(monkeypatch, router_id):
    state = _board(_session_id="t247-redo")
    if router_id:
        state[REGENERATE_IDS_KEY] = ["p1"]
    monkeypatch.setattr(dispatch, "run_one_post", _writer())
    plan = REDO if router_id else NO_ID
    summary = _summary(await _run(FakeCtx(state), plan))
    assert summary["created"] == 2
    assert [p["id"] for p in state["posts"]] == ["p0", "p2"]
    assert [p["id"] for p in state["archived_posts"]] == ["p1"]
    for pid in ("new0", "new1"):  # both in the thread's place: after post 1, before post 3
        assert state[f"_pending_post:{pid}"][SLOT_BEFORE_KEY] == "p2"
        assert state[f"_pending_post:{pid}"][SLOT_INDEX_KEY] == 1


@pytest.mark.parametrize("router_id, plan, selected", [
    (True, REDO, "p1"), (False, NO_ID, "p1"), (False, PLAIN, "p0")])
async def test_one_failed_writer_keeps_the_original(monkeypatch, router_id, plan, selected):
    state = _board(f"redo it as {plan['count_quote']}", selected=selected, _session_id="t247-fail")
    if router_id:
        state[REGENERATE_IDS_KEY] = [selected]
    monkeypatch.setattr(dispatch, "run_one_post", _writer(fail={1}))
    summary = _summary(await _run(FakeCtx(state), plan))
    assert summary["created"] == 1
    assert [p["id"] for p in state["posts"]] == ["p0", "p1", "p2"]
    assert not state.get("archived_posts") and not state["_turn_archived_count"]
    assert any("unchanged" in note for note in summary["notes"])  # never "Replaced"
    assert not any("Replaced" in note for note in summary["notes"])


async def test_a_plain_posts_two_new_versions_replace_it_after_the_writers(monkeypatch):
    state = _board("redo it as 2 posts", selected="p0", _session_id="t247-plain")
    monkeypatch.setattr(dispatch, "run_one_post", _writer())
    summary = _summary(await _run(FakeCtx(state), PLAIN))
    assert summary["created"] == 2
    assert [p["id"] for p in state["posts"]] == ["p1", "p2"]
    assert [p["id"] for p in state["archived_posts"]] == ["p0"]
    for pid in ("new0", "new1"):  # both in its place: first on the board
        assert state[f"_pending_post:{pid}"][SLOT_BEFORE_KEY] == "p1"
        assert state[f"_pending_post:{pid}"][SLOT_INDEX_KEY] == 0
