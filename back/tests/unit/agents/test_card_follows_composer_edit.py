"""A saved card takes its draft's own edit before the chat reads it.

QA of found a Calendar composer edit of a chat card's saved draft (its text, a
YouTube title) lost on the next chat edit: the composer writes only the posts row, the
board post kept the old text marked saved, and ``edit_drafts.write_saved_drafts``
wrote the edited stale text back over it. ``sessions/draft_pull`` pulls such a draft
onto its board post at the turn's start, in a card edit and in the GET; these hold
the pure decision (:func:`pull_drafts`) and the real paths around it. No model runs.
"""

from __future__ import annotations

import asyncio

import pytest

from app.agents.tools.post_undo import turn_change
from app.services.sessions.draft_pull import DRAFT_SEEN_KEY, PULLED_KEY, apply_pull, digest, pull_drafts
from tests.factories.adk_sessions import fake_adk  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

X = "11111111-1111-4111-8111-111111111111"
YT = "22222222-2222-4222-8222-222222222222"
DRAFT = "33333333-3333-4333-8333-333333333333"
REV = "2026-11-25T10:00:00+00:00"
NOW = "2026-11-25T12:00:00+00:00"


def _card(**extra) -> dict:
    post = {"id": "p1", "post": "Old text", "parts": None, "is_thread": False, "social_connection_id": X,
            "per_connection_settings": {YT: {"target": True, "title": "Old title"}},
            "saved_draft_id": DRAFT, "updated_at": REV, "saved_revision": REV, "created_at": REV}
    post.update(extra)
    return post


def _draft(text="Old text", title="Old title", parts=None, main=X) -> dict:
    return {"id": DRAFT, "parts": parts or [text], "is_thread": bool(parts and len(parts) > 1),
            "social_connection_id": main, "per_connection_settings": {YT: {"target": True, "title": title}}}


def _state(post) -> dict:
    return {"social_connection_id": X, "posts": [post], "archived_posts": []}


def test_a_composer_edit_comes_onto_its_card_marked_saved_with_no_history():
    posts, history, pulled = pull_drafts(_state(_card()), {"p1": _draft("New text", "New title")}, NOW)

    card = posts[0]
    assert pulled == ["p1"] and history == []
    assert card["post"] == "New text" and card["per_connection_settings"][YT]["title"] == "New title"
    # Saved at its new revision: write_saved_drafts has nothing to write back.
    assert card["updated_at"] == card["saved_revision"] == NOW
    assert card[DRAFT_SEEN_KEY] == {"id": DRAFT, "digest": digest(_draft("New text", "New title"))}


def test_a_composer_thread_comes_on_as_parts():
    posts, _h, _p = pull_drafts(_state(_card()), {"p1": _draft(parts=["One", "Two"])}, NOW)

    assert posts[0]["post"] == "One" and posts[0]["parts"] == ["One", "Two"] and posts[0]["is_thread"] is True


def test_a_card_equal_to_its_draft_only_records_what_it_saw_then_stays_put():
    first, _h, pulled = pull_drafts(_state(_card()), {"p1": _draft()}, NOW)
    assert pulled == [] and first[0]["updated_at"] == REV and first[0][DRAFT_SEEN_KEY]["id"] == DRAFT

    again, _h, _p = pull_drafts(_state(first[0]), {"p1": _draft()}, NOW)
    assert again == first


def test_defaults_and_an_inherited_account_are_no_difference():
    card = _card(social_connection_id=None, per_connection_settings={
        YT: {"target": True, "title": "Old title", "is_ghost": False}, "not-an-id": {"x": 1}})
    _posts, _h, pulled = pull_drafts(_state(card), {"p1": _draft()}, NOW)
    assert pulled == []


def test_a_card_behind_its_draft_keeps_its_chat_work():
    # A refused write left the chat's edit only on the card: its write goes on as before.
    card = _card(post="Chat edit", updated_at=NOW, saved_revision=REV,
                 **{DRAFT_SEEN_KEY: {"id": DRAFT, "digest": digest(_draft())}})
    posts, history, pulled = pull_drafts(_state(card), {"p1": _draft()}, NOW)
    assert posts == [card] and history == [] and pulled == []
    # No record of the draft (a card saved before this fix): the board stands too.
    bare = _card(post="Chat edit", updated_at=NOW, saved_revision=None)
    assert pull_drafts(_state(bare), {"p1": _draft("Composer")}, NOW)[0] == [bare]


def test_both_moved_the_draft_wins_and_the_chats_version_goes_to_history():
    card = _card(post="Chat edit", updated_at="2026-11-25T11:00:00+00:00", saved_revision=REV,
                 **{DRAFT_SEEN_KEY: {"id": DRAFT, "digest": digest(_draft())}})
    posts, history, pulled = pull_drafts(_state(card), {"p1": _draft("Composer edit")}, NOW)

    assert pulled == ["p1"] and posts[0]["post"] == "Composer edit"
    assert posts[0]["saved_revision"] == posts[0]["updated_at"] == NOW
    assert [(h["original_post_id"], h["post"], h[PULLED_KEY]) for h in history] == [("p1", "Chat edit", True)]


def test_a_never_saved_card_and_another_drafts_row_are_left_alone():
    unsaved = _card(saved_draft_id=None)
    other = _card(id="p2", saved_draft_id="44444444-4444-4444-8444-444444444444")
    state = {"social_connection_id": X, "posts": [unsaved, other]}
    posts, _h, pulled = pull_drafts(state, {"p1": _draft("x"), "p2": _draft("y")}, NOW)
    assert posts == [unsaved, other] and pulled == []


def test_a_pulls_history_entry_is_no_chat_change_for_undo():
    entry = {"id": "h1", "original_post_id": "p1", PULLED_KEY: True}
    assert turn_change([{"id": "p1"}], [], [{"id": "p1"}], [entry]) is None


def test_apply_pull_writes_only_what_changed():
    state = _state(_card(**{DRAFT_SEEN_KEY: {"id": DRAFT, "digest": digest(_draft())}}))
    before = dict(state)
    assert apply_pull(state, {"p1": _draft()}) == [] and state == before
    assert apply_pull(state, {"p1": _draft("New")}) == ["p1"] and state["posts"][0]["post"] == "New"


# --------------------------------------------------------------------------- #
# Real paths: the turn's board read, the edit's write, the card PUT, the GET
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_a_chat_edit_after_a_composer_edit_keeps_both(db, user, fake_redis):  # noqa: F811
    from app.agents.graph.pipeline.edit_drafts import write_saved_drafts
    from app.services.sessions.board_view import turn_board
    from tests.factories import make_post, make_x_connection
    from tests.factories.adk_sessions import make_session_post

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="Composer text", status="draft", social_connection_id=x.id)
    db.commit()
    post = make_session_post(post="Old text", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    post["saved_revision"] = post["updated_at"]
    state = {"_user_id": str(user.id), "social_connection_id": str(x.id), "posts": [post]}

    board = turn_board(state)
    assert board["gone"] == [] and apply_pull(state, board["drafts"]) == [post["id"]]
    assert state["posts"][0]["post"] == "Composer text"
    # Nothing written back by a turn that did not edit it.
    assert asyncio.run(write_saved_drafts(state)) == []

    # The edit branch edits the pulled text; the draft takes composer + chat.
    key = f"_pending_update:{post['id']}"
    state[key] = {"post_id": post["id"], "content": "Composer text 🙂", "updated_at": "2030-01-01T00:00:00+00:00"}
    assert asyncio.run(write_saved_drafts(state)) == []
    db.expire_all()
    assert draft.content == "Composer text 🙂"


@pytest.mark.integration
def test_a_card_put_after_a_composer_edit_keeps_the_composers_text(client, db, fake_adk, user, as_user, fake_redis):  # noqa: F811
    from tests.factories import make_post, make_x_connection
    from tests.factories.adk_sessions import make_session_post, make_session_state

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="Composer text", status="draft", social_connection_id=x.id)
    db.commit()
    post = make_session_post(post="Old text", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    post["saved_revision"] = post["updated_at"]
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[post], selected_post_id=post["id"],
                                                          _user_id=str(user.id)))

    # The GET shows the card as its draft is now.
    got = client.get(f"/api/sessions/{sid}", headers=as_user)
    assert got.status_code == 200, got.text
    assert [p["post"] for p in got.json()["posts"]] == ["Composer text"]

    # A settings-only card edit writes the draft whole: the composer's text stays.
    resp = client.put(f"/api/sessions/{sid}/posts/{post['id']}", json={"is_ghost": False}, headers=as_user)
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert draft.content == "Composer text"
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["post"] == "Composer text"
