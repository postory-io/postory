"""A delete that names no post is answered from code, never the planner's sentence.

A fresh empty chat, "delete it": the planner returned needs_selection with its own
"Which post would you like to delete? Tell me its number in the list" — there was no
list. manage_apply routes needs_selection like post_not_found: nothing anywhere →
"this chat has no posts yet"; an empty board with an archive → the archived which-one;
several board posts → "which post should I delete?" with the real range.
Round 2: a content reference that matched nothing (post_not_found, no position) →
"I couldn't find that post"; an empty board with an archive and no number → "which
archived post?". A number past the end keeps the count answer on both lists.
Round 3: a remove_archived (or archive into the archive) op with no position whose id
no listing showed the user (none, or the post's own id right after "Moved to archive.")
→ the archived which-one, never "that post isn't in your archive".
"""

from __future__ import annotations

import uuid

import pytest

from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.manage_finalize import _archived_not_found_message, _board_not_found_message
from app.agents.graph.pipeline.manage import manage_apply_node
from app.agents.graph.pipeline.manage_schemas import ManagePlan
from app.agents.shared.constants import ARCHIVE_OFFER_KEY
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.usefixtures("fake_redis")

PLANNER = "Which post would you like to delete? Tell me its number in the list, or say all."
ARCHIVED = [{"id": "a1", "post": "old", "archived_at": "2026-11-22T00:00:00"}]
BOARD = [{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}]


def _state(posts=(), archived=(), message="delete it", prev_archive=False) -> dict:
    state = {"posts": list(posts), "archived_posts": list(archived), "selected_post_id": None,
             "_session_id": "t-125", "_user_id": str(uuid.uuid4()), "_turn_message": message}
    if prev_archive:
        state["_prev_reply_about_archive"] = True
    return state


def _plan(code="needs_selection", action="archive") -> ManagePlan:
    return ManagePlan(error=PLANNER, error_code=code, error_action=action)


async def _reply(state: dict, plan: ManagePlan) -> tuple[dict, str]:
    summary = (await manage_apply_node(FakeCtx(state), plan)).output
    event = await manage_finalize_node(FakeCtx({}), summary)
    return summary, event.content.parts[0].text or ""


@pytest.mark.parametrize("code, action, prev_archive", [
    ("needs_selection", "archive", False), ("post_not_found", "delete_forever", False), ("out_of_range", None, False),
    ("needs_selection", None, True), ("post_not_found", "archive", True), ("out_of_range", "delete_forever", True),
])
async def test_delete_in_an_empty_chat_says_it_has_no_posts(code, action, prev_archive):
    summary, reply = await _reply(_state(prev_archive=prev_archive), _plan(code, action))
    assert summary == {"done": 0, "failed": 1, "board_not_found": {"total": 0, "which": True}}
    assert reply == "There's nothing to delete — this chat has no posts yet."
    assert "number" not in reply and "list" not in reply


FOREVER = "Only you can delete posts permanently — by hand in [your Archive](/calendar?view=list&status=archived)."


@pytest.mark.parametrize("code", ["needs_selection", "post_not_found"])
async def test_delete_on_an_empty_board_with_an_archive_names_the_archive(code):
    # Only archived posts left: a delete is deleting forever, the user's own act.
    summary, reply = await _reply(_state(archived=ARCHIVED), _plan(code))
    assert summary == {"done": 0, "failed": 0, "delete_forever": True}
    assert reply == FOREVER


@pytest.mark.parametrize("op", [
    {"action": "delete_forever", "post_id": "a1", "list": "archived"},
    {"action": "delete_forever"},
    {"action": "archive", "list": "archived"},
    {"action": "archive"},  # an empty board: the only posts to delete are archived
])
async def test_a_delete_aimed_at_the_archive_deletes_nothing(op):
    state = _state(archived=ARCHIVED)
    summary, reply = await _reply(state, ManagePlan(operations=[op]))
    assert summary["delete_forever"] is True and reply == FOREVER
    assert ARCHIVE_OFFER_KEY not in state and state["archived_posts"] == ARCHIVED


@pytest.mark.parametrize("op", [{"action": "delete_forever"}, {"action": "archive", "list": "archived"}])
async def test_a_delete_naming_no_post_after_the_archive_listing_names_the_archive(op):
    state = _state(archived=ARCHIVED, prev_archive=True)
    summary, reply = await _reply(state, ManagePlan(operations=[op]))
    assert reply == FOREVER and state["archived_posts"] == ARCHIVED


async def test_an_archived_number_past_the_end_keeps_the_count_answer():
    summary, reply = await _reply(_state(archived=ARCHIVED), _plan("out_of_range"))
    assert summary["archived_not_found"] == {"total": 1, "listed": 1}
    assert reply.startswith("That post isn't in your archive — you have 1 archived post.")
    plan = ManagePlan(operations=[{"action": "delete_forever", "position": 5, "list": "archived"}])
    summary, reply = await _reply(_state(archived=ARCHIVED, message="delete number 5"), plan)
    assert summary["archived_not_found"] == {"total": 1, "listed": 1}
    assert reply.startswith("That post isn't in your archive")


async def test_delete_with_several_posts_none_selected_asks_which_from_code():
    summary, reply = await _reply(_state(posts=BOARD), _plan())
    assert summary["board_not_found"] == {"total": 2, "which": True}
    assert reply == "Which post should I delete? Tell me its number (1–2)."


async def test_a_content_reference_that_matched_nothing_says_it_was_not_found():
    summary, reply = await _reply(_state(posts=BOARD, message="delete the one about tea"), _plan("post_not_found"))
    assert summary["board_not_found"] == {"total": 2, "missing": True}
    assert reply == "I couldn't find that post — tell me its number (1–2)."
    assert "with that number" not in reply


async def test_a_board_number_past_the_end_keeps_the_count_answer():
    summary, reply = await _reply(_state(posts=BOARD), _plan("out_of_range"))
    assert summary["board_not_found"] == {"total": 2}
    assert reply.startswith("There's no post with that number — you have 2 posts in this chat.")
    plan = ManagePlan(operations=[{"action": "archive", "position": 5, "list": "board"}])
    summary, reply = await _reply(_state(posts=BOARD, message="delete number 5"), plan)
    assert summary["board_not_found"] == {"total": 2}
    assert reply.startswith("There's no post with that number")


async def test_a_needs_selection_after_an_archive_reply_points_into_the_archive():
    summary, reply = await _reply(_state(posts=BOARD, archived=ARCHIVED, prev_archive=True), _plan())
    assert summary["delete_forever"] is True and reply == FOREVER


async def test_other_planner_errors_keep_their_words():
    summary, _ = await _reply(_state(posts=BOARD), ManagePlan(error="thread part edits are handled elsewhere",
                                                              error_code="other"))
    assert summary == {"done": 0, "failed": 0, "error": "thread part edits are handled elsewhere"}


def test_the_delete_answers_are_pinned_in_ukrainian():
    assert _board_not_found_message({"total": 0, "which": True}, uk=True) == (
        "Немає чого видаляти — у чаті ще немає постів.")
    assert _board_not_found_message({"total": 3, "which": True}, uk=True) == (
        "Який пост видалити? Назвіть його номер (1–3).")
    assert _board_not_found_message({"total": 0}, uk=True) == "Такого поста немає — у чаті ще немає постів."
    assert _board_not_found_message({"total": 2, "missing": True}, uk=True) == (
        "Такого поста не знайдено — назвіть його номер (1–2).")
    assert _archived_not_found_message({"total": 3, "listed": 3, "which": True}, uk=True) == (
        "Який архівний пост видалити? Назвіть його номер (1–3).")


@pytest.mark.parametrize("posts", [(), BOARD])
async def test_posts_named_elsewhere_go_to_the_search(posts):
    # "delete the two posts about remote work", none on the board: SCHEDULE finds and offers them;
    # a delete naming nothing ("delete it") keeps the answers above.
    state = _state(posts=posts, archived=ARCHIVED, message="delete the two posts about remote work")
    plan = ManagePlan(error="Not in the list.", error_code="post_not_found", error_action="archive", elsewhere=True)
    event = await manage_apply_node(FakeCtx(state), plan)
    assert event.actions.route == "SCHEDULE"
    assert ARCHIVE_OFFER_KEY not in state and state["archived_posts"] == ARCHIVED
