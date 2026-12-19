"""Graph engine: a Recreate whose writers ALL fail keeps the user's posts.

`create_dispatch_node` archives (the selected post, or the whole board on the
Recreate button) BEFORE the writers fan out, because the writers must know what
they replace. When every writer then fails (an OpenRouter 402, a timeout, a model
error) the board was left without the post and finalize said it had replaced it.
The node now puts exactly this turn's batch back, with the selection, and the
reply says the post is unchanged. A partial success keeps the replace.
"""

import pytest

from app.agents.graph.finalize import _create_message
from app.agents.graph.pipeline import dispatch
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.tools.in_progress import (
    clear_in_progress_archived_ids,
    get_in_progress_archived_ids,
)
from tests.support.fakes.graph import FakeCtx, slot_run_node
from tests.support.fakes.redis import fake_redis  # noqa: F401 — fixture import

# The node module's autouse fixtures (offline batch guard, pinned writer model)
# apply here too once imported into this module.
from tests.test_graph_dispatch_node import (  # noqa: F401
    WRITER_SLUG,
    _offline_batch_guard,
    _pinned_model_config,
    _run,
    _state,
    _summary,
)

SESSION = "t025-failed-replace"
OLD_ARCHIVE = {
    "id": "old1", "post": "archived long ago", "model": WRITER_SLUG,
    "archived_at": "2026-01-01T00:00:00+00:00",
}


def _board():
    return [
        {"id": "p1", "post": "first post", "model": WRITER_SLUG},
        {"id": "p2", "post": "hand-edited second post", "model": WRITER_SLUG,
         "db_post_id": "11111111-1111-1111-1111-111111111111"},
        {"id": "p3", "post": "third post", "model": WRITER_SLUG},
    ]


async def _all_writers_fail(*_a, **_kw):
    return {"success": False, "reason": "the AI service is out of credits right now."}


@pytest.fixture(autouse=True)
def _clean_in_progress(fake_redis):  # noqa: F811 — pytest fixture dependency
    # Every test gets its own keyspace: xdist workers share SESSION, so a real
    # Redis teardown could erase another worker's active replacement state.
    clear_in_progress_archived_ids(SESSION)
    yield
    clear_in_progress_archived_ids(SESSION)


def _reply(state, summary):
    message, _ = _create_message(FakeCtx(state), summary)
    return message


class TestEveryWriterFails:
    async def test_selected_recreate_puts_the_post_back_in_its_place_and_selected(self, monkeypatch):
        monkeypatch.setattr(dispatch, "run_one_post", _all_writers_fail)
        state = _state(
            posts=_board(), selected_post_id="p2", archived_posts=[dict(OLD_ARCHIVE)],
            _session_id=SESSION, _turn_message="Recreate",
            **{TURN_INTENT_KEY: RECREATE_INTENT},
        )

        summary = _summary(await _run(FakeCtx(state), {"brief": "x", "archive_first": "selected"}))

        assert summary["created"] == 0 and summary["failed"] == 1
        assert [p["id"] for p in state["posts"]] == ["p1", "p2", "p3"]
        restored = state["posts"][1]
        assert restored["archived_at"] is None
        assert restored["db_post_id"] == "11111111-1111-1111-1111-111111111111"
        assert "restore_index" not in restored and "restore_before_id" not in restored
        assert state["selected_post_id"] == "p2"
        assert state["_selection_replace_pending"] is False
        assert state["archived_posts"] == [OLD_ARCHIVE]
        assert state["_turn_archived_count"] == 0
        # The GET endpoint and the dead-run rescue read this set: p2 must not stay in it.
        assert "p2" not in get_in_progress_archived_ids(SESSION)

        reply = _reply(state, summary)
        assert reply.startswith("Failed: the AI service is out of credits")
        assert "Replaced" not in reply and "restore" not in reply
        assert "Your earlier post is unchanged." in reply
        assert state.get("_noop") is True  # nothing made → not billed

    async def test_recreate_button_wipe_puts_the_whole_board_back_in_order(self, monkeypatch):
        monkeypatch.setattr(dispatch, "run_one_post", _all_writers_fail)
        state = _state(
            posts=_board(), archived_posts=[dict(OLD_ARCHIVE)],
            _session_id=SESSION, _turn_message="Recreate",
            **{TURN_INTENT_KEY: RECREATE_INTENT},
        )

        summary = _summary(await _run(FakeCtx(state), {"brief": "x", "archive_first": "all"}))

        assert summary["created"] == 0 and summary["failed"] >= 1
        assert [p["id"] for p in state["posts"]] == ["p1", "p2", "p3"]
        assert all(p["archived_at"] is None for p in state["posts"])
        assert state["archived_posts"] == [OLD_ARCHIVE]
        assert state["selected_post_id"] is None
        assert state["_turn_archived_count"] == 0
        assert not {"p1", "p2", "p3"} & get_in_progress_archived_ids(SESSION)

        reply = _reply(state, summary)
        assert "Replaced" not in reply and "restore" not in reply
        assert "Your earlier posts are unchanged." in reply

    async def test_writers_failing_on_invalid_output_restore_too(self):
        """The real retry loop, not a patched run_one_post: every attempt returns
        broken JSON, so the one replacement never lands."""
        state = _state(posts=_board(), selected_post_id="p1", _session_id=SESSION)
        ctx = FakeCtx(state, run_node=slot_run_node({0: "{ broken"}))

        summary = _summary(await _run(ctx, {"brief": "x", "archive_first": "selected"}))

        assert summary["created"] == 0
        assert [p["id"] for p in state["posts"]] == ["p1", "p2", "p3"]
        assert state["selected_post_id"] == "p1"
        assert state.get("archived_posts", []) == []


class TestPartialSuccessStillReplaces:
    async def test_one_writer_lands_so_only_its_post_is_replaced(self):
        """(was: the whole wipe stood): a post whose own writer failed stays on the board."""
        state = _state(
            posts=_board(), _session_id=SESSION, _turn_message="Recreate",
            **{TURN_INTENT_KEY: RECREATE_INTENT},
        )
        # One writer per board post; two of the three fail.
        ctx = FakeCtx(state, run_node=slot_run_node({1: "{ broken", 2: "{ broken"}))

        summary = _summary(await _run(ctx, {"brief": "x", "archive_first": "all"}))

        assert summary["created"] == 1 and summary["failed"] == 2
        assert [p["id"] for p in state["posts"]] == ["p2", "p3"]
        assert [p["id"] for p in state["archived_posts"]] == ["p1"]
        assert state["_turn_archived_count"] == 1
        reply = _reply(state, summary)
        assert "Replaced 1 earlier post" in reply
        assert "unchanged" not in reply

    async def test_selected_recreate_that_succeeds_replaces(self):
        state = _state(posts=_board(), selected_post_id="p2", _session_id=SESSION)
        ctx = FakeCtx(state, run_node=slot_run_node())

        summary = _summary(await _run(ctx, {"brief": "x", "archive_first": "selected"}))

        assert summary["created"] == 1
        assert [p["id"] for p in state["posts"]] == ["p1", "p3"]
        assert [p["id"] for p in state["archived_posts"]] == ["p2"]
        assert state["_selection_replace_pending"] is True
        assert "p2" in get_in_progress_archived_ids(SESSION)
