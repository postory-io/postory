"""``generate_post`` (and ``POST /api/v1/generations``) says a draft was cut to fit.

Studio saves a post it could not fit under a hard limit cut at the end and keeps the
fact on the session post row (``pipeline/fit_facts``). The answer carries it per draft — ``cut``
{limit, kept_chars, dropped_chars} and ``fit_note`` — and one sentence in its ``note``, the same
facts on MCP and REST, while the draft's text is still the one it was cut to.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.fit_facts import FIT_KEY, text_digest
from app.api.v1_rest_text import REST_TEXT, rest_text
from app.mcp.generation_ops import SAVED_NOTE
from tests.support.generations import saved_answer
from tests.factories import make_user, make_x_connection
from tests.factories.posts import make_post, make_post_segment

pytestmark = pytest.mark.db

KEPT = "Alabama - Montgomery\nAlaska - Juneau"
CUT = {"limit": 280, "kept_chars": 35, "dropped_chars": 610}
NOTE = "One post was cut at the end to fit 280 characters."


@pytest.fixture()
def drafts(db):
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me_x")
    cut = make_post(db, user, content=KEPT, social_connection_id=x.id)
    plain = make_post(db, user, content="A post that fit.", social_connection_id=x.id)
    db.commit()
    rows = [
        {"id": "s1", "post": KEPT, "saved_draft_id": str(cut.id),
         FIT_KEY: {"digest": text_digest([KEPT]), "note": NOTE, "cut": CUT}},
        {"id": "s2", "post": "A post that fit.", "saved_draft_id": str(plain.id)},
    ]
    return SimpleNamespace(user=user, x=x, cut=cut, plain=plain, rows=rows)


def _answer(user, rows, *, transport="mcp"):
    return saved_answer(user, rows, transport=transport)


def test_a_cut_draft_carries_the_cut_and_the_note_says_it(db, drafts):
    body = _answer(drafts.user, drafts.rows)

    cut, plain = body["drafts"]
    assert cut["cut"] == CUT and cut["fit_note"] == NOTE
    assert "cut" not in plain and "fit_note" not in plain
    assert body["hint_id"] == "generation_saved"
    assert body["note"] == (f"{SAVED_NOTE} 1 draft was cut at the end to fit 280 characters "
                            "(`cut` says how many characters were dropped).")


def test_rest_says_the_same_facts_in_route_words(db, drafts):
    body = rest_text(_answer(drafts.user, drafts.rows, transport="rest"))

    assert body["drafts"][0]["cut"] == CUT and body["drafts"][0]["fit_note"] == NOTE
    assert "hint_id" not in body  # the route words are chosen by the op: an id would drop the rest
    assert body["note"] == " ".join([
        REST_TEXT["generation_saved"]["note"],
        "1 draft was cut at the end to fit 280 characters (`cut` says how many characters were dropped).",
    ])
    assert "update_draft" not in body["note"] and "PATCH /api/v1/drafts/{post_id}" in body["note"]


def test_no_cut_draft_keeps_the_plain_answer_on_both_transports(db, drafts):
    rows = [drafts.rows[1]]
    assert _answer(drafts.user, rows)["note"] == SAVED_NOTE
    rest = rest_text(_answer(drafts.user, rows, transport="rest"))
    assert rest["note"] == REST_TEXT["generation_saved"]["note"] and rest["hint_id"] == "generation_saved"


def test_a_draft_edited_since_its_cut_says_nothing_of_it(db, drafts):
    drafts.cut.content = KEPT + "\nArizona - Phoenix"  # update_draft, the composer or a chat edit
    db.commit()
    body = _answer(drafts.user, drafts.rows)
    assert all("cut" not in d and "fit_note" not in d for d in body["drafts"])
    assert body["note"] == SAVED_NOTE


def test_a_thread_given_more_parts_carries_its_fit_note_only(db, drafts):
    parts = ["Part one.", "Part two.", "Part three."]
    thread = make_post(db, drafts.user, content=parts[0], social_connection_id=drafts.x.id, is_thread=True)
    for n, text in enumerate(parts[1:], start=1):
        make_post_segment(db, thread, content=text, position=n)
    db.commit()
    note = "You asked for 2 parts; to keep every part within 280 characters and nothing left out, this thread has 3."
    rows = [{"id": "s3", "post": parts[0], "parts": parts, "saved_draft_id": str(thread.id),
             FIT_KEY: {"digest": text_digest(parts), "note": note}}]
    body = _answer(drafts.user, rows)
    [draft] = body["drafts"]
    assert draft["fit_note"] == note and "cut" not in draft
    assert body["note"] == SAVED_NOTE  # the note's sentence is for a cut alone


def test_the_card_tags_a_cut_draft():
    from app.mcp.widgets import payloads_post_cards as PPC

    pid, plain, x = (str(uuid.uuid4()) for _ in range(3))
    post = {"status": "draft", "event_date": None, "text": KEPT, "parts": 1, "first_comment": False,
            "accounts": [x], "versions": {x: {"text": KEPT, "parts": 1, "own": False}},
            "media": [], "deliveries": []}
    facts = {"tz": "UTC", "connections": {x: {"platform": "x", "handle": "me", "name": "Me", "avatar_url": None}},
             "posts": {pid: post, plain: dict(post)}, "delivery_posts": {}}
    body = {"status": "done", "drafts": [{"id": pid, "accounts": [], "cut": CUT}, {"id": plain, "accounts": []}]}
    payload = PPC.post_cards_payload("generate_post", body, {}, uuid.uuid4(), load=lambda *_: facts)
    cut, other = payload["posts"]
    assert cut["cut"] == 280 and "cut" not in other
