"""A single post's text is its ``post`` alone: no one-entry ``parts`` list lives beside it, so a text
update leaves nothing old for a reader that takes parts first — the card, a save, the delivery made from it.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.media_undo import _staged_texts
from app.agents.tools.post_core import persist_new_post
from app.agents.tools.post_undo import stage_revert
from app.models.post import Post
from app.services.agent_run_rescue import merge_post_update as rescue_merge
from app.services.sessions import draft_pull
from app.services.sessions import state as session_state
from app.services.sessions.card_issues import card_post
from app.services.sessions.post_updates import merge_post_update, thread_parts
from app.services.studio_drafts import save_session_post, update_session_draft

STAMP = "2026-11-30T23:21:10+00:00"


def _board(**over) -> dict:
    return {"id": "p1", "post": "Old text.", "parts": ["Old text."], "is_thread": False,
            "created_at": STAMP, "updated_at": STAMP, **over}


@pytest.mark.parametrize("parts,kept", [(None, None), ([], None), (["a"], None), (["a", "b"], ["a", "b"])])
def test_only_a_thread_holds_parts(parts, kept):
    assert thread_parts(parts) == kept


@pytest.mark.parametrize("update", [{}, {"parts": ["New text."]}, {"parts": None}, {"parts": []}])
def test_the_merge_and_the_overlay_leave_a_single_post_no_parts(monkeypatch, update):
    update = {"post_id": "p1", "content": "New text.", "updated_at": STAMP, **update}
    merged = merge_post_update(_board(), update, STAMP)
    assert (merged["post"], merged["parts"], merged["is_thread"]) == ("New text.", None, False)
    assert rescue_merge is merge_post_update

    for name, value in (("posts", []), ("updates", [update]), ("archived_ids", set())):
        monkeypatch.setattr(session_state, f"get_in_progress_{name}", lambda _sid, v=value: v)
    shown = session_state.get_posts_from_state({"posts": [_board()]}, session_id="s1")[0][0]
    assert (shown.post, shown.parts, shown.is_thread) == ("New text.", None, False)


def test_a_text_update_of_a_thread_keeps_its_parts_and_a_single_post_gains_no_key():
    thread = _board(parts=["Old text.", "Two."], is_thread=True)
    merged = merge_post_update(thread, {"content": "Old text."}, STAMP)
    assert merged["parts"] == ["Old text.", "Two."] and merged["is_thread"] is True
    assert "parts" not in merge_post_update({"id": "p1", "post": "a"}, {"content": "b"}, STAMP)


def test_a_board_with_an_old_one_entry_list_shows_its_text_alone():
    shown = session_state.get_posts_from_state({"posts": [_board(post="New text.")]})[0][0]
    assert (shown.post, shown.parts) == ("New text.", None)


def test_an_undo_of_a_thread_edit_back_to_one_post_stages_no_one_entry_list():
    """Where a product turn wrote one; the media half still lays the card out by that one text."""
    state = {"posts": [_board(parts=["Old text.", "Two."], is_thread=True)]}
    assert stage_revert(state, "p1", {"post": "Was single.", "parts": None})
    update = state["_pending_update:p1"]
    assert update["parts"] is None and _staged_texts(state, "p1") == ["Was single."]
    merged = merge_post_update(state["posts"][0], update, STAMP)
    assert (merged["post"], merged["parts"], merged["is_thread"]) == ("Was single.", None, False)
    assert _staged_texts(state, "p2") == [] and _staged_texts({"_pending_update:p1": {"content": "x"}}, "p1") == []


def test_a_new_post_of_one_part_holds_none():
    post = persist_new_post({"posts": []}, "One.", ["One."], None)
    assert post["parts"] is None and post["is_thread"] is False


def test_a_card_is_level_with_its_draft_by_its_text():
    assert draft_pull._parts(["Old text."], "New text. ") == ["New text."]
    assert draft_pull._parts(["Draft text."], None) == ["Draft text."]
    assert draft_pull._parts(["One.", "Two."], "One.") == ["One.", "Two."]
    assert draft_pull._parts(["", "Two."], "") == ["Two."]


@pytest.mark.db
def test_a_save_and_a_resave_write_the_new_text_never_the_old_one_entry_part(db, user, x_connection):
    """What publishes is the draft: an edit after such an undo saved, and so sent, the text before the edit."""
    board = _board(post="New text.", model=None, social_connection_id=str(x_connection.id))
    assert card_post(db, user, {}, board).content == "New text."
    draft = save_session_post(db, user, {}, board).post
    assert (draft.content, draft.is_thread) == ("New text.", False)
    update_session_draft(db, user, {}, {**board, "post": "Newer text."}, draft)
    db.expire_all()
    saved = db.query(Post).filter(Post.id == draft.id).one()
    assert (saved.content, saved.segments) == ("Newer text.", [])
