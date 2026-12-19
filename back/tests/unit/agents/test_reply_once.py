"""H, i: two reply defects a user saw.

h — "write a post for Threads … and schedule it tomorrow at 9" with two Threads
accounts said it twice: the destination note ("You have 2 Threads accounts …, so
it is on no account yet — pick one …") and the placement's "This post has no
account — tell me where it goes …". The placement line now stays out when this
turn's destination pick (a structured fact) already said it.

i — "save this as a draft for my Bluesky account" with two Bluesky accounts got
"Failed: you have 2 Bluesky accounts … — say which one": a question is no
failure. ``save_on_named_account`` marks it ``ask``; manage puts it in ``asks``
and finalize says it as the question it is.
"""

from __future__ import annotations

import pytest

from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.pipeline.create_place import placement_lines
from app.agents.graph.pipeline.op_accounts import save_on_named_account
from app.agents.graph.pipeline.manage_schemas import ManageOperation
from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY
from tests.support.fakes.graph import FakeCtx
from tests.unit.agents.test_followups import BLUESKY, _save_state, saved  # noqa: F401  (fixture)

NEEDS = [{"op": "schedule", "code": "needs_account", "post_id": "p1"}]
THREADS = [{"id": "th-1", "platform": "threads", "username": "a"}, {"id": "th-2", "platform": "threads", "username": "b"}]


def _pick(status: str, **extra) -> dict:
    return {TURN_DESTINATION_ACCOUNT_KEY: {"status": status, "platform": "threads", "id": None, **extra},
            "_connected_accounts": THREADS}


@pytest.mark.parametrize("status", ["several", "none"])
def test_a_post_on_no_account_is_said_once(status):
    assert placement_lines(_pick(status, handles=["a", "b"]), NEEDS) == []


def test_without_a_destination_note_the_placement_still_says_it():
    lines = placement_lines({"_connected_accounts": THREADS}, NEEDS)
    assert lines == ["This post has no account — tell me where it goes, or pick an account on its card."]
    # a redo that stays on its account gave no note either
    assert placement_lines(_pick("several", kept=True), NEEDS) == lines


def _text(event) -> str:
    return "".join(part.text or "" for part in event.message.parts)


@pytest.mark.asyncio
async def test_which_account_is_a_question_not_a_failure(saved):
    state = _save_state("save this as a draft for my Bluesky account",
                        accounts=[BLUESKY, {"id": "bs-8", "platform": "bluesky", "username": "work.bsky.social"}])
    op = ManageOperation(action="save_to_drafts", post_id="p1", network="bluesky",
                         network_quote="for my Bluesky account")
    result = await save_on_named_account(state, op)
    assert result["ask"] and not result["success"]
    summary = {"done": 0, "failed": 0, "failures": [], "asks": [result["error"]], "kind": "save_to_drafts"}
    text = _text(await manage_finalize_node(FakeCtx({"posts": [], "_session_id": "t"}), summary))
    assert text.startswith("You have 2 Bluesky accounts") and "Failed" not in text


@pytest.mark.asyncio
async def test_a_question_beside_what_ran_is_still_asked():
    summary = {"done": 1, "failed": 0, "failures": [], "asks": ["you have 2 Bluesky accounts — say which one."],
               "kind": "archive"}
    text = _text(await manage_finalize_node(FakeCtx({"posts": [], "_session_id": "t"}), summary))
    assert text.endswith("\n\nYou have 2 Bluesky accounts — say which one.") and "Failed" not in text
