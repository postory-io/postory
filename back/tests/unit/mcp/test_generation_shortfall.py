"""``generate_post`` (and ``POST /api/v1/generations``) say what a draft does not hold.

The writer's ``shortfall`` ("2 parts of 280 characters hold 8 of the 50 states; …") is kept on the
session post row (``pipeline/fit_facts``); the answer carries it as the draft's ``shortfall`` while
the text is the one it was said of, and — as in the chat — only when the run saved one draft.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.fit_facts import FIT_KEY, text_digest
from app.api.v1_rest_text import rest_text
from app.mcp.generation_ops import SAVED_NOTE
from tests.support.generations import saved_answer
from tests.factories import make_user, make_x_connection
from tests.factories.posts import make_post, make_post_segment

pytestmark = pytest.mark.db

PARTS = ["50 states: Alabama - Montgomery", "Alaska - Juneau"]
SHORT = "2 parts of 280 characters hold 8 of the 50 states; ask for more parts to fit them all."


@pytest.fixture()
def thread(db):
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me_x")
    post = make_post(db, user, content=PARTS[0], social_connection_id=x.id, is_thread=True)
    make_post_segment(db, post, content=PARTS[1], position=1)
    db.commit()
    row = {"id": "s1", "post": PARTS[0], "parts": PARTS, "saved_draft_id": str(post.id),
           FIT_KEY: {"digest": text_digest(PARTS), "shortfall": SHORT}}
    return SimpleNamespace(user=user, x=x, post=post, row=row)


def _answer(user, rows, transport="mcp"):
    return saved_answer(user, rows, transport=transport)


def test_the_one_draft_carries_its_shortfall_on_both_transports(db, thread):
    body = _answer(thread.user, [thread.row])
    [draft] = body["drafts"]
    assert draft["shortfall"] == SHORT and "fit_note" not in draft and "cut" not in draft
    assert body["note"] == SAVED_NOTE
    rest = rest_text(_answer(thread.user, [thread.row], transport="rest"))
    assert rest["drafts"][0]["shortfall"] == SHORT


def test_an_edited_draft_or_a_fan_out_says_no_shortfall(db, thread):
    other = make_post(db, thread.user, content="Another option.", social_connection_id=thread.x.id)
    db.commit()
    rows = [thread.row, {"id": "s2", "post": "Another option.", "saved_draft_id": str(other.id)}]
    assert all("shortfall" not in d for d in _answer(thread.user, rows)["drafts"])  # a slot's own gap
    thread.post.content = PARTS[0] + " and more"  # update_draft, the composer or a chat edit
    db.commit()
    assert "shortfall" not in _answer(thread.user, [thread.row])["drafts"][0]
