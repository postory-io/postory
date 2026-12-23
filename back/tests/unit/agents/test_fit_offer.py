"""A post over one network's limit is offered split into parts there or shortened ("…").
Seen: Bluesky added to a 369-character X post and scheduled; the
reply was "This post can't be scheduled as it is — open it in the composer", no network, no reason, no way out.
Pure: no database, no model."""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.blocker_line import line_for
from app.agents.graph.pipeline.fit_offer import mark_offered
from app.agents.graph.pipeline.held_text import without_said
from app.agents.graph.schedule_finalize import compose

pytestmark = pytest.mark.unit

BS, TH, LI = "b1", "t1", "l1"
SENTENCE = "Every long release hides the bug that the next one ships. "


def _state(text: str) -> dict:
    return {"_timezone": "UTC", "_schedule_accounts": {}, "posts": [{"id": "p1", "post": text, "parts": None}],
            "_connected_accounts": [{"id": BS, "platform": "bluesky", "username": "me.bsky.social"},
                                    {"id": TH, "platform": "threads", "username": "me"},
                                    {"id": LI, "platform": "linkedin", "username": "Me"}]}


def _refused(cid: str, op: str = "schedule", issues=("text_too_long",)) -> dict:
    return {"op": op, "ok": False, "code": "preflight_failed", "issues": list(issues), "connection_ids": [cid],
            "session_post_id": "p1", "post_id": "d1", "board_n": 1, "params": {}}


def test_a_refused_schedule_names_the_network_the_limit_and_both_ways_out():
    text = (SENTENCE * 6).strip()
    state = _state(text)
    assert compose(state, [_refused(BS)], {}, False)[0] == (
        f"Post 1 is too long for Bluesky ({len(text)} characters, the limit is 300), so it isn't scheduled there. "
        "I can split it into 2 parts there, every word kept, or shorten it. Which one?")
    assert compose(state, [_refused(BS)], {}, True)[0] == (
        f"Пост 1 задовгий для Bluesky (символів: {len(text)}, ліміт 300), тож там його не заплановано. "
        "Можу розбити його там на 2 частини, зберігши кожне слово, або скоротити. Як краще?")
    assert "isn't published there" in compose(state, [_refused(BS, "publish_now")], {}, False)[0]


def test_the_number_of_parts_follows_the_text_and_two_networks_are_asked_about_once():
    state = _state((SENTENCE * 20).strip())
    line = compose(state, [_refused(BS), _refused(TH)], {}, False)[0]
    assert line.count("Which one?") == 1
    assert "(Bluesky: 4, Threads: 3) for Bluesky and Threads" in line


def test_a_network_with_no_threads_is_offered_the_shorter_text_alone():
    line = compose(_state("word " * 700), [_refused(LI)], {}, False)[0]
    assert "the limit is 3000" in line and line.endswith("I can shorten it to fit. Shall I?")


def test_a_dead_token_still_says_reconnect():
    assert "reconnecting" in compose(_state(SENTENCE * 6), [_refused(BS, issues=("text_too_long", "reconnect_required"))],
                                     {}, False)[0]


def test_the_heads_up_offers_the_same_and_never_repeats_the_reply():
    state = _state((SENTENCE * 6).strip())
    issue = {"account_id": BS, "code": "text_too_long", "field": "parts[0].text", "kind": "text"}
    tail = "I can split the text into 2 parts there, every word kept, or shorten it. Which one?"
    assert line_for(state, [("post 1", [issue])], state["posts"]).endswith(f"(too long). {tail}")
    # With another thing to fix, "fix them" stays.
    media = {"account_id": TH, "code": "media_required", "kind": "media", "field": "media"}
    assert "[[FIX_THEM]]" in line_for(state, [("post 1", [issue, media])], state["posts"])
    # An edit's text is not on the board yet: the count is the text it leaves.
    edited = [{**state["posts"][0], "post": (SENTENCE * 12).strip()}]
    assert "into 3 parts" in line_for(state, [("post 1", [issue])], edited)
    mark_offered(state, [_refused(BS)])
    assert without_said(state, "p1", [issue, media]) == [media]
