"""Round 7: a day-named cancel, retry or move with nothing on the named network that day is said plainly.

- "Move my Friday Bluesky post" asked by the planner with only an X post that Friday: code's "No Bluesky post is
  scheduled on Fri Nov 27." (``widened`` → ``_no_move_on_day``), as a cancel's and a retry's are (r6).
- The planner's own line with no op (``error_code=other``) is the reply's answer: the rewrite read the empty results
  as a failed cancel ("I couldn't cancel it because the results don't confirm…", ``schedule_facts``).
- A search on a day and a network that finds nothing names both, never "on any of your accounts" (``not_found_line``).

From the plan's fields, the calendar rows and the search's fields only. Pinned here, no model called.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from freezegun import freeze_time

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, SCHEDULE_LIST_KEY, TURN_ACTIONS_KEY
from app.agents.graph.pipeline.schedule_schemas import PostSearch, SchedulePlan
from app.agents.graph.pipeline.schedule_search import NOT_FOUND_ANYWHERE, not_found_line
from app.agents.graph.pipeline.schedule_which_post import widened
from app.agents.graph.schedule_reply import schedule_facts
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, CHAT_USER_MESSAGES_KEY
from app.agents.graph.reply_language import unmark  # code's quote marks

FRIDAY = "2026-11-27"
X, BSKY = "conn-x", "conn-bsky"
X_ONLY = {"kind": "scheduled", "post_id": "p15", "at": "2026-11-27T15:00:00+00:00", "connection_id": X,
          "connection_ids": [X], "scheduled_post_id": "sp-x15", "preview": "Three",
          "deliveries": [{"scheduled_post_id": "sp-x15", "connection_id": X}]}
BSKY_FRI = {"kind": "scheduled", "post_id": "b10", "at": "2026-11-27T10:00:00+00:00", "connection_id": BSKY,
            "connection_ids": [BSKY], "scheduled_post_id": "sp-b10", "preview": "Ten",
            "deliveries": [{"scheduled_post_id": "sp-b10", "connection_id": BSKY}]}
BSKY_SAT = {"kind": "scheduled", "post_id": "s1", "at": "2026-11-28T10:00:00+00:00", "connection_id": BSKY,
            "connection_ids": [BSKY], "scheduled_post_id": "sp-bs", "preview": "Sat",
            "deliveries": [{"scheduled_post_id": "sp-bs", "connection_id": BSKY}]}


@pytest.fixture(autouse=True)
def _today():
    with freeze_time("2026-11-26 12:00:00"):
        yield


def _state(*items: dict, message: str = "Move my Friday Bluesky post to Saturday 10:00") -> dict:
    return {"_turn_message": message, ASKED_REQUEST_KEY: "", CHAT_USER_MESSAGES_KEY: [message], "posts": [],
            "selected_post_id": None, "social_connection_id": X, "social_connection_ids": [X, BSKY],
            SCHEDULE_LIST_KEY: [dict(i) for i in items], SCHEDULE_ACCOUNTS_KEY: {X: "x", BSKY: "bluesky"}}


def _asked_move() -> SchedulePlan:
    return SchedulePlan(error_code="needs_post", needs_post_action="move", ref_date=FRIDAY, connection_ids=[BSKY],
                        accounts_quote="Bluesky")


def test_a_move_asked_with_no_post_on_the_named_network_that_day_says_so_by_name():
    for items, line in (((X_ONLY,), "No Bluesky post is scheduled on Fri Nov 27."),
                        ((X_ONLY, BSKY_SAT),
                         "No Bluesky post is scheduled on Fri Nov 27. The nearest Bluesky post is Sat Nov 28, 10:00.")):
        out = widened(_state(*items), _asked_move())
        assert not out.operations and out.error_code == "post_not_found" and out.error == line, items


def test_a_move_asked_with_a_post_on_that_network_that_day_keeps_its_which_one():
    out = widened(_state(X_ONLY, BSKY_FRI), _asked_move())
    assert out.error_code == "needs_post" and out.error == ""


def test_the_planners_own_line_with_nothing_tried_is_the_answer():
    """c2: plan [] error_code=other — the DRAFT was clear, the rewrite said the cancel failed."""
    summary = {"error_code": "other", "candidates": [], "choices": [],
               "error": "Your Friday Bluesky post is already a draft, so there's nothing scheduled to cancel."}
    facts = schedule_facts(_state(X_ONLY, message="Cancel my Friday Bluesky post"), [], summary)
    assert facts["planned"] == "nothing" and "nothing was tried" in facts["meaning"]
    # a "which one?" carries none of this
    asked = schedule_facts(_state(X_ONLY), [], {"error_code": "needs_post", "error": "Which one?"})
    assert "nothing was tried" not in asked.get("meaning", "")


def test_a_day_and_network_search_that_finds_nothing_names_both():
    state = _state(X_ONLY, message="Retry my Friday Bluesky post")
    friday_bsky = PostSearch(date_from=FRIDAY, date_to=FRIDAY, connection_ids=[BSKY])
    assert not_found_line([], state, friday_bsky) == "I couldn't find a post on Bluesky on Fri Nov 27."
    assert unmark(not_found_line(["coffee"], state, friday_bsky)) == (
        "I couldn't find a post with “coffee” on Bluesky on Fri Nov 27.")
    assert not_found_line([], state, PostSearch(date_from=FRIDAY, date_to="2026-11-29")) == (
        "I couldn't find a post from Fri Nov 27 to Sun Nov 29.")
    # nothing narrowed it: as before
    assert not_found_line([], state, PostSearch(keywords=["x"])) == NOT_FOUND_ANYWHERE
    assert unmark(not_found_line(["coffee"])) == "I couldn't find a post with “coffee” on any of your accounts."


class _Model:
    """A ``get_llm_client()`` that records every call (none is expected)."""

    def __init__(self):
        self.calls = []

    async def complete_result(self, prompt, **kw):
        self.calls.append(prompt)
        return SimpleNamespace(text="There's no Bluesky post for Fri Nov 27.")


@pytest.mark.parametrize("line", ["No Bluesky post failed on Fri Nov 27.",
                                  "No Bluesky post is scheduled on Fri Nov 27. The nearest Bluesky post is Sat Nov 28, "
                                  "10:00.", "No X post on Fri Nov 27."])
async def test_a_none_on_the_day_line_goes_out_as_written(monkeypatch, line):
    """"Retry my Friday Bluesky post" with a Bluesky draft that Friday — code's "No Bluesky post failed on Fri
    Nov 27." was rewritten "There's no Bluesky post for Fri Nov 27." (false, 2/2): a not-found line is never
    rewritten, a planner's archive or publish one ("No X post on Fri Nov 27.") neither."""
    from app.agents.graph import schedule_reply
    from app.agents.graph.schedule_finalize import schedule_finalize_node
    from tests.support.fakes.graph import FakeCtx

    fake = _Model()
    monkeypatch.setattr(schedule_reply, "get_llm_client", lambda: fake)
    state = {**_state(BSKY_SAT, message="Retry my Friday Bluesky post"), "_timezone": "UTC", TURN_ACTIONS_KEY: []}
    event = await schedule_finalize_node(FakeCtx(state), {"error_code": "post_not_found", "error": line,
                                                          "candidates": [], "choices": []})
    assert event.content.parts[0].text == line and not fake.calls

