"""Phase-1 extraction guards: post_core functions behave like the classic tools."""

import uuid

from app.services.post_formats import resolve_format
from app.agents.tools.post_core import (
    apply_thread_edit_core,
    archive_all_posts_core,
    archive_post_core,
    check_char_violation,
    format_char_final_rejection,
    format_char_rejection,
    persist_new_post,
    persist_post_update,
    resolve_char_limit,
    thread_add_part_core,
    thread_remove_part_core,
)
from app.agents.tools.in_progress import (
    clear_in_progress_archived_ids,
    clear_in_progress_posts,
    clear_in_progress_updates,
    get_in_progress_posts,
    get_in_progress_updates,
)


def _session_state(**extra):
    sid = f"test-{uuid.uuid4().hex[:8]}"
    state = {"_session_id": sid, "posts": [], "archived_posts": [], "selected_post_id": None}
    state.update(extra)
    return sid, state


class TestCharLimit:
    def test_resolve_picks_lowest(self):
        state = {"char_limit": 300, "post_type": {"slug": "one_liner"}}
        limit, desc = resolve_char_limit(state, user_limit=100)
        assert limit == 100 and "user-requested" in desc

    def test_resolve_post_type_limit(self):
        limit, desc = resolve_char_limit({}, card=resolve_format("one_liner"))
        assert limit == 150 and "One-Liner" in desc

    def test_no_limit(self):
        assert resolve_char_limit({}) == (None, None)

    def test_violation(self):
        v = check_char_violation("x" * 120, 100)
        assert v == {"length": 120, "over_by": 20}
        assert check_char_violation("x" * 100, 100) is None

    def test_rejection_wording_matches_classic(self):
        msg = format_char_rejection(120, 20, 100, "config limit (100 chars)", 1)
        assert msg == (
            "Post is 120 characters (20 over the limit). "
            "The restriction for config limit (100 chars) is 100 characters. "
            "You MUST remove at least 20 characters. "
            "Aim for under 80 to be safe. "
            "(attempt 1/5)"
        )
        final = format_char_final_rejection(120, 100, "config limit (100 chars)")
        assert "Maximum 5 attempts reached. Stop trying." in final


class TestPersistence:
    def test_persist_new_post_stages_pending(self):
        sid, state = _session_state()
        try:
            post = persist_new_post(state, "hello", None, "sonnet")
            assert state[f"_pending_post:{post['id']}"] == post
            assert state["_pending_post_count"] == 1
            assert post["is_thread"] is False
            assert get_in_progress_posts(sid) == [post]
        finally:
            clear_in_progress_posts(sid)

    def test_persist_thread_post(self):
        sid, state = _session_state()
        try:
            post = persist_new_post(state, "p1", ["p1", "p2"], "sonnet")
            assert post["is_thread"] is True and post["parts"] == ["p1", "p2"]
        finally:
            clear_in_progress_posts(sid)

    def test_persist_update_keeps_thread_parts_consistent(self):
        sid, state = _session_state()
        try:
            update = persist_post_update(state, "pid1", "new part 1", ["old1", "old2", "old3"])
            assert update["parts"] == ["new part 1", "old2", "old3"]
            assert state["_has_pending_update"] is True
            assert state["_pending_update:pid1"] == update
            assert get_in_progress_updates(sid) == [update]
        finally:
            clear_in_progress_updates(sid)


class TestArchiving:
    def test_archive_post_moves_and_flags_selection(self):
        sid, state = _session_state()
        try:
            post = {"id": "p1", "post": "text", "model": "sonnet"}
            state["posts"] = [post]
            state["selected_post_id"] = "p1"
            result = archive_post_core(state, "p1")
            assert result["success"] is True
            assert state["posts"] == []
            assert state["archived_posts"][0]["id"] == "p1"
            assert state["selected_post_id"] is None
            assert state["_selection_replace_pending"] is True
        finally:
            clear_in_progress_archived_ids(sid)

    def test_archive_all(self):
        sid, state = _session_state()
        try:
            state["posts"] = [{"id": "a", "post": "1"}, {"id": "b", "post": "2"}]
            result = archive_all_posts_core(state)
            assert result["archived_count"] == 2
            assert state["posts"] == []
            assert len(state["archived_posts"]) == 2
        finally:
            clear_in_progress_archived_ids(sid)

    def test_archive_missing_post(self):
        _, state = _session_state()
        assert archive_post_core(state, "nope")["success"] is False


class TestThreadEdits:
    def _thread_state(self):
        sid, state = _session_state(social_connection_platform="x")
        state["posts"] = [{
            "id": "t1", "post": "part1", "parts": ["part1", "part2"],
            "is_thread": True, "model": "sonnet",
        }]
        return sid, state

    def test_add_part_appends_and_archives_snapshot(self):
        sid, state = self._thread_state()
        try:
            result = thread_add_part_core(state, "t1", "part3")
            assert result["success"] is True
            assert state["posts"][0]["parts"] == ["part1", "part2", "part3"]
            # Prior state snapshotted into history
            assert state["archived_posts"][0]["parts"] == ["part1", "part2"]
        finally:
            clear_in_progress_updates(sid)

    def test_add_part_at_position(self):
        sid, state = self._thread_state()
        try:
            thread_add_part_core(state, "t1", "newpart", position=1)
            assert state["posts"][0]["parts"][0] == "newpart"
        finally:
            clear_in_progress_updates(sid)

    def test_remove_down_to_single_clears_thread(self):
        sid, state = self._thread_state()
        try:
            result = thread_remove_part_core(state, "t1", 2)
            assert result["success"] is True
            post = state["posts"][0]
            assert post["parts"] is None and post["is_thread"] is False
        finally:
            clear_in_progress_updates(sid)

    def test_remove_only_part_refused(self):
        sid, state = _session_state()
        state["posts"] = [{"id": "s1", "post": "solo"}]
        result = thread_remove_part_core(state, "s1", 1)
        assert result["success"] is False

    def test_per_part_limit_enforced_on_new_text_only(self):
        sid, state = self._thread_state()
        try:
            # X limit is 280 — new text over it is rejected
            result = apply_thread_edit_core(state, "t1", ["part1", "x" * 300], "edit", validate_texts=["x" * 300])
            assert result["success"] is False
            # but untouched long text doesn't block unrelated ops
            state["posts"][0]["parts"] = ["part1", "x" * 300]
            result = apply_thread_edit_core(state, "t1", ["x" * 300, "part1"], "reorder", validate_texts=[])
            assert result["success"] is True
        finally:
            clear_in_progress_updates(sid)
