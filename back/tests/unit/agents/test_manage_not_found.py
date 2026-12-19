"""The manage not-found answer follows what the user asked to do.

On an empty board "save it as a draft for both accounts" came back as "You have no
archived posts — there's nothing there to delete": the planner's post_not_found fell
to the archived answer. The planner names the action it could not run
(``ManagePlan.error_action``), and a save is answered about saving.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.manage_finalize import _board_not_found_message
from app.agents.graph.pipeline.manage import manage_apply_node
from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.usefixtures("fake_redis")

NO_POST_TO_SAVE = "There's no post to save yet. Write one first, then I'll save it to drafts."


def _state(posts=(), archived=(), message="save it as a draft") -> dict:
    return {"posts": list(posts), "archived_posts": list(archived), "selected_post_id": None,
            "_session_id": "t-121", "_user_id": str(uuid.uuid4()), "_turn_message": message}


async def _apply(state: dict, plan: ManagePlan) -> dict:
    return (await manage_apply_node(FakeCtx(state), plan)).output


def _reply(summary: dict) -> str:
    event = asyncio.run(manage_finalize_node(FakeCtx({}), summary))
    return event.content.parts[0].text or ""


async def test_a_save_the_planner_could_not_place_is_answered_about_saving():
    state = _state()
    summary = await _apply(state, ManagePlan(error="There isn't a post to save as a draft yet.",
                                             error_code="post_not_found", error_action="save_to_drafts"))
    assert summary == {"done": 0, "failed": 1,
                       "board_not_found": {"total": 0, "action": "save_to_drafts"}}


async def test_an_empty_save_op_on_an_empty_board_saves_nothing():
    """"for both accounts": the planner may emit the save with no post — nothing to save."""
    state = _state(message="save it as a draft for both accounts")
    op = ManageOperation(action="save_to_drafts", every_account=True, accounts_quote="for both accounts")
    summary = await _apply(state, ManagePlan(operations=[op]))
    assert summary["board_not_found"] == {"total": 0, "action": "save_to_drafts"}
    assert summary["done"] == 0


async def test_delete_on_an_empty_board_is_answered_about_deleting():
    """Never the save answer; with nothing archived either, the chat has no posts."""
    state = _state(message="delete it")
    summary = await _apply(state, ManagePlan(error="No post.", error_code="post_not_found",
                                             error_action="archive"))
    assert summary["board_not_found"] == {"total": 0, "which": True}


async def test_a_save_position_past_the_board_names_the_save():
    state = _state(posts=[{"id": "p1", "post": "x"}], message="save the third to drafts")
    op = ManageOperation(action="save_to_drafts", position=3)
    summary = await _apply(state, ManagePlan(operations=[op]))
    assert summary["board_not_found"] == {"total": 1, "action": "save_to_drafts"}


def test_the_save_reply_says_there_is_no_post_to_save():
    reply = _reply({"done": 0, "failed": 1, "board_not_found": {"total": 0, "action": "save_to_drafts"}})
    assert reply == NO_POST_TO_SAVE
    assert "delete" not in reply and "archive" not in reply


def test_the_save_example_is_a_save():
    msg = _board_not_found_message({"total": 2, "action": "save_to_drafts"}, uk=False)
    assert msg.endswith('e.g. "save number 2 to drafts".')
    assert "збережи номер 2 в чернетки" in _board_not_found_message({"total": 2, "action": "save_to_drafts"}, uk=True)
    assert _board_not_found_message({"total": 0, "action": "save_to_drafts"}, uk=True).startswith(
        "Ще немає поста, який можна зберегти")


def test_other_actions_keep_their_answers():
    assert _board_not_found_message({"total": 0}, uk=False) == (
        "There's no post with that number — this chat has no posts yet.")
    assert _board_not_found_message({"total": 1}, uk=False).endswith('e.g. "delete number 1".')


@pytest.mark.parametrize("raw,want", [("save_to_drafts", "save_to_drafts"), (" Archive ", "archive"),
                                      ("null", ""), ("burn", ""), (None, "")])
def test_error_action_is_cleaned(raw, want):
    assert ManagePlan(error_action=raw).error_action == want


async def test_a_save_with_no_post_on_a_two_post_board_asks_which():
    """Two posts, none selected, the planner's save names no post: ask, save nothing —
    never the core's raw "Provide either post_id or content."."""
    state = _state(posts=[{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}])
    op = ManageOperation(action="save_to_drafts")
    summary = await _apply(state, ManagePlan(operations=[op]))
    assert summary == {"done": 0, "failed": 1,
                       "board_not_found": {"total": 2, "action": "save_to_drafts", "which": True}}
    event = await manage_finalize_node(FakeCtx({}), summary)
    reply = event.content.parts[0].text or ""
    assert reply == "Which post should I save? Tell me its number (1–2)."
    assert "Provide either" not in reply
    assert _board_not_found_message(summary["board_not_found"], uk=True) == (
        "Який пост зберегти? Назвіть його номер (1–2).")


async def test_a_save_with_no_post_on_a_one_post_board_saves_that_post(monkeypatch):
    """One post is the post: the post-less save is attached to it, not asked about."""
    import app.agents.graph.pipeline.manage as manage

    seen = []

    async def fake_save(state, op):
        seen.append(op.post_id)
        return {"success": True}

    monkeypatch.setattr(manage, "save_draft_op", fake_save)
    state = _state(posts=[{"id": "p1", "post": "a"}])
    summary = await _apply(state, ManagePlan(operations=[ManageOperation(action="save_to_drafts")]))
    assert seen == ["p1"] and summary["done"] == 1


async def test_a_save_with_no_post_and_a_selection_saves_the_selected(monkeypatch):
    import app.agents.graph.pipeline.manage as manage

    seen = []

    async def fake_save(state, op):
        seen.append(op.post_id)
        return {"success": True}

    monkeypatch.setattr(manage, "save_draft_op", fake_save)
    state = _state(posts=[{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}])
    state["selected_post_id"] = "p2"
    summary = await _apply(state, ManagePlan(operations=[ManageOperation(action="save_to_drafts")]))
    assert seen == ["p2"] and summary["done"] == 1


@pytest.mark.parametrize("code", ["post_not_found", "needs_selection"])
async def test_a_save_the_planner_could_not_place_on_a_busy_board_asks_which(code):
    """Two posts, none selected, the planner said post_not_found for "save it as a draft":
    ask which post — never "There's no post with that number" when no number was given."""
    state = _state(posts=[{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}])
    summary = await _apply(state, ManagePlan(error="Which post? Or say all.", error_code=code,
                                             error_action="save_to_drafts"))
    assert summary["board_not_found"] == {"total": 2, "action": "save_to_drafts", "which": True}
    assert (await manage_finalize_node(FakeCtx({}), summary)).content.parts[0].text == "Which post should I save? Tell me its number (1–2)."


RESTORE_NONE = "There are no archived posts to restore."


async def test_a_restore_the_planner_could_not_place_is_answered_about_restoring():
    """"restore my archived posts" right after "delete it": never "nothing there to delete"."""
    state = _state(message="restore my archived posts")
    state["_prev_reply_about_archive"] = True
    summary = await _apply(state, ManagePlan(error="Nothing archived.", error_code="post_not_found",
                                             error_action="restore_last"))
    assert summary["restore_not_found"] is True and summary["done"] == 0 and summary["failed"] == 0
    reply = (await manage_finalize_node(FakeCtx({}), summary)).content.parts[0].text
    assert reply == RESTORE_NONE and "delete" not in reply


async def test_a_restore_op_with_nothing_archived_is_no_failure():
    """Fresh empty chat, "restore": never the raw "Failed: There's nothing to restore in this chat."."""
    state = _state(message="restore")
    summary = await _apply(state, ManagePlan(operations=[ManageOperation(action="restore_last")]))
    assert summary["restore_not_found"] is True
    assert summary["done"] == 0 and summary["failed"] == 0
    reply = (await manage_finalize_node(FakeCtx({}), summary)).content.parts[0].text
    assert reply == RESTORE_NONE and not reply.startswith("Failed")


def test_the_restore_reply_is_pinned_in_ukrainian():
    from app.agents.graph.manage_finalize import _restore_not_found_message

    assert _restore_not_found_message(uk=True) == "В архіві немає постів, які можна відновити."


async def test_a_restore_with_archived_posts_still_restores():
    state = _state(archived=[{"id": "a1", "post": "old", "archived_at": "2026-11-22T00:00:00"}],
                   message="restore")
    summary = await _apply(state, ManagePlan(operations=[ManageOperation(action="restore_last")]))
    assert summary["done"] == 1 and "restore_not_found" not in summary
    assert [p["id"] for p in state["posts"]] == ["a1"]


def test_error_action_takes_restore():
    assert ManagePlan(error_action="restore_last").error_action == "restore_last"


async def test_a_restore_the_planner_errored_on_still_restores_what_is_archived():
    state = _state(archived=[{"id": "a1", "post": "old", "archived_at": "2026-11-22T00:00:00"}],
                   message="restore my archived posts")
    summary = await _apply(state, ManagePlan(error="?", error_code="other", error_action="restore_last"))
    assert summary["done"] == 1 and summary["kind"] == "restore_last"
