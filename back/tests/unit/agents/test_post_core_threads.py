"""Thread edit primitives in `app.agents.tools.post_core`.

These are the functions the chat agent's thread tools delegate to: add / remove / edit /
reorder a part, and stage an update. They mutate the agent's in-memory state dict — no
session, no LLM — so the contract worth pinning is entirely structural: the `is_thread` flag
and `parts` list stay consistent with `post` (part 1), the per-part character limit is
enforced on *new* text only (never on a pre-existing over-limit part, which would make a
thread unfixable), and every structural edit archives the whole prior thread so it can be
restored.
"""

from app.agents.tools.post_core import (
    persist_post_update,
    thread_add_part_core,
    thread_edit_part_core,
    thread_remove_part_core,
    thread_reorder_parts_core,
)


# ─── Thread edit core functions ─────────────────────────────────────────────


def _state_with_post(post_id="p1", post="hook", parts=None, is_thread=False, platform="x"):
    return {
        "_session_id": None,  # skip in-progress store
        "social_connection_platform": platform,
        "posts": [
            {
                "id": post_id,
                "post": post,
                "parts": parts,
                "is_thread": is_thread,
                "model": "opus",
            }
        ],
    }


def test_add_thread_part_appends():
    state = _state_with_post(post="hook", parts=None, is_thread=False)
    res = thread_add_part_core(state, "p1", "second")
    assert res["success"] is True
    assert res["total_parts"] == 2
    assert state["posts"][0]["parts"] == ["hook", "second"]
    assert state["posts"][0]["is_thread"] is True


def test_add_thread_part_at_position():
    state = _state_with_post(parts=["a", "b", "c"], is_thread=True)
    res = thread_add_part_core(state, "p1", "X", position=2)
    assert res["post"]["parts"] == ["a", "X", "b", "c"]


def test_remove_thread_part():
    state = _state_with_post(parts=["a", "b", "c"], is_thread=True)
    res = thread_remove_part_core(state, "p1", 2)
    assert res["success"] is True
    assert state["posts"][0]["parts"] == ["a", "c"]


def test_remove_last_part_rejected():
    state = _state_with_post(post="solo", parts=None, is_thread=False)
    res = thread_remove_part_core(state, "p1", 1)
    assert res["success"] is False
    assert "archive" in res["error"].lower()


def test_remove_down_to_one_clears_thread_flag():
    state = _state_with_post(parts=["a", "b"], is_thread=True)
    res = thread_remove_part_core(state, "p1", 2)
    assert res["success"] is True
    assert state["posts"][0]["is_thread"] is False
    assert state["posts"][0]["parts"] is None
    assert state["posts"][0]["post"] == "a"


def test_edit_thread_part():
    state = _state_with_post(parts=["a", "b", "c"], is_thread=True)
    res = thread_edit_part_core(state, "p1", 2, "B!")
    assert res["success"] is True
    assert state["posts"][0]["parts"] == ["a", "B!", "c"]


def test_reorder_thread_parts():
    state = _state_with_post(parts=["a", "b", "c"], is_thread=True)
    res = thread_reorder_parts_core(state, "p1", [3, 1, 2])
    assert res["success"] is True
    assert state["posts"][0]["parts"] == ["c", "a", "b"]
    assert state["posts"][0]["post"] == "c"


def test_reorder_invalid_permutation_rejected():
    state = _state_with_post(parts=["a", "b", "c"], is_thread=True)
    res = thread_reorder_parts_core(state, "p1", [1, 2])
    assert res["success"] is False


def test_thread_part_over_limit_rejected():
    state = _state_with_post(post="hook", platform="x")  # X limit = 280
    res = thread_add_part_core(state, "p1", "z" * 281)
    assert res["success"] is False
    assert "280" in res["error"]


def test_remove_part_allowed_when_other_part_over_limit():
    """Removing a part must not be blocked by a pre-existing over-limit part."""
    long_part = "z" * 300  # exceeds X's 280 per-part limit
    state = _state_with_post(parts=["a", "b", long_part], is_thread=True, platform="x")
    res = thread_remove_part_core(state, "p1", 2)
    assert res["success"] is True
    assert state["posts"][0]["parts"] == ["a", long_part]


def test_reorder_allowed_when_part_over_limit():
    long_part = "z" * 300
    state = _state_with_post(parts=["a", "b", long_part], is_thread=True, platform="x")
    res = thread_reorder_parts_core(state, "p1", [3, 1, 2])
    assert res["success"] is True
    assert state["posts"][0]["parts"] == [long_part, "a", "b"]


def test_edit_part_still_rejects_over_limit_new_text():
    state = _state_with_post(parts=["a", "b"], is_thread=True, platform="x")
    res = thread_edit_part_core(state, "p1", 1, "z" * 300)
    assert res["success"] is False
    assert "280" in res["error"]


def test_structural_edit_snapshots_prior_thread_to_history():
    """A structural edit must archive the whole prior thread so it can be restored."""
    state = _state_with_post(parts=["a", "b", "c"], is_thread=True)
    res = thread_edit_part_core(state, "p1", 2, "B!")
    assert res["success"] is True

    archived = state["archived_posts"]
    assert len(archived) == 1
    snap = archived[0]
    # Snapshot holds the WHOLE prior thread in its old state
    assert snap["parts"] == ["a", "b", "c"]
    assert snap["is_thread"] is True
    assert snap["original_post_id"] == "p1"
    assert snap["id"] != "p1"  # distinct id so it doesn't collide with the live post
    # Live post reflects the edit
    assert state["posts"][0]["parts"] == ["a", "B!", "c"]


def test_remove_part_snapshots_prior_thread():
    state = _state_with_post(parts=["a", "b", "c"], is_thread=True)
    thread_remove_part_core(state, "p1", 3)
    assert state["archived_posts"][0]["parts"] == ["a", "b", "c"]


def test_persist_update_on_thread_keeps_parts_consistent():
    """A staged update on a thread targets part 1 and keeps content == parts[0]."""
    state = _state_with_post(parts=["a", "b", "c"], is_thread=True)
    update = persist_post_update(state, "p1", "A-new", ["a", "b", "c"])
    assert update["content"] == "A-new"
    assert update["parts"] == ["A-new", "b", "c"]
    assert state["_pending_update:p1"] is update


def test_persist_update_on_single_has_no_parts():
    state = _state_with_post(post="solo", parts=None, is_thread=False)
    persist_post_update(state, "p1", "solo v2", None)
    assert "parts" not in state["_pending_update:p1"]
