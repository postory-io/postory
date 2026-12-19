"""Fix round 1: the user's own versions stay theirs on a saved card.

A version the user made — on the card ("Edit only for @handle"), in the Calendar composer, or
by an agent edit "just for @x" — is marked on the board post (``own_versions``): a later edit
of the shared text never re-adapts it. The mark is the post's, not a settings entry's, so the
Save and the draft pull neither drop it nor see it as a difference; "Use shared text again"
clears it.
"""

from __future__ import annotations

import pytest

from app.services.sessions.draft_pull import differs, pull_drafts
from app.services.sessions.post_updates import OWN_VERSIONS_KEY, own_version_ids
from tests.factories import make_post, make_threads_connection, make_x_connection
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

NOW = "2026-11-27T10:00:00+00:00"
LATER = "2026-11-27T11:00:00+00:00"
X1, TH, X2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", \
    "33333333-3333-4333-8333-333333333333"


def _board(settings: dict, marks: list[str]) -> dict:
    return {"id": "p1", "post": "shared", "parts": None, "social_connection_id": X1, "saved_draft_id": "d1",
            "updated_at": NOW, "saved_revision": NOW, "per_connection_settings": settings, OWN_VERSIONS_KEY: marks}


def _draft(text: str, settings: dict) -> dict:
    return {"id": "d1", "parts": [text], "is_thread": False, "social_connection_id": X1,
            "per_connection_settings": settings}


def test_the_marks_are_no_difference_from_the_saved_draft():
    settings = {TH: {"target": True, "parts_override": ["mine"]}}
    post = _board(settings, [TH])
    assert not differs({}, post, _draft("shared", settings))
    posts, _archived, pulled = pull_drafts({"posts": [post]}, {"p1": _draft("shared", settings)}, now=LATER)
    assert pulled == [] and posts[0][OWN_VERSIONS_KEY] == [TH]


def test_a_composer_edit_pulled_onto_the_card_keeps_the_marks_and_marks_a_typed_version():
    """The draft moved in the Calendar composer: the shared text changed and X2 got a typed text."""
    post = _board({TH: {"target": True, "parts_override": ["mine"]}, X2: {"target": True}}, [TH])
    draft = _draft("shared, edited", {TH: {"target": True, "parts_override": ["mine"]},
                                      X2: {"target": True, "parts_override": ["typed in the composer"]}})
    posts, _archived, pulled = pull_drafts({"posts": [post]}, {"p1": draft}, now=LATER)
    assert pulled == ["p1"] and posts[0]["post"] == "shared, edited"
    assert set(own_version_ids(posts[0])) == {TH, X2}


def test_a_version_the_composer_dropped_counts_no_more():
    post = _board({TH: {"target": True, "parts_override": ["mine"]}}, [TH])
    posts, _archived, _pulled = pull_drafts({"posts": [post]}, {"p1": _draft("shared", {TH: {"target": True}})},
                                            now=LATER)
    assert own_version_ids(posts[0]) == [] and OWN_VERSIONS_KEY not in posts[0]


# --- the card PUT: a version typed on the card is marked; "Use shared text again" clears it -----

def _put(client, as_user, sid, post, body):
    return client.put(f"/api/sessions/{sid}/posts/{post['id']}", json=body, headers=as_user)


@pytest.mark.integration
def test_a_card_typed_version_is_marked_kept_through_its_draft_and_cleared_on_use_shared(
        client, db, fake_adk, user, as_user, fake_redis):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    th = str(threads.id)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      per_connection_settings={th: {"target": True}})
    db.commit()
    post = make_session_post(post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id),
                             per_connection_settings={th: {"target": True}})
    post["saved_revision"] = post["updated_at"]
    state = make_session_state(posts=[post], selected_post_id=post["id"], _user_id=str(user.id))
    sid = fake_adk.seed(user.id, state=state)

    resp = _put(client, as_user, sid, post, {"connection_parts_overrides": {th: [{"content": "my Threads text"}]}})
    assert resp.status_code == 200, resp.text
    card = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert card[OWN_VERSIONS_KEY] == [th]
    db.expire_all()
    assert draft.per_connection_settings[th]["parts_override"] == ["my Threads text"]  # the draft has it

    # The composer's save sends every version back unchanged: nothing more is marked, nothing lost.
    resp = _put(client, as_user, sid, post, {"post": "hello again",
                                             "connection_parts_overrides": {th: [{"content": "my Threads text"}]}})
    assert resp.status_code == 200, resp.text
    assert fake_adk.raw_state(user.id, sid)["posts"][0][OWN_VERSIONS_KEY] == [th]

    # The session GET pulls the draft: the card is its draft, so its mark stays.
    assert client.get(f"/api/sessions/{sid}", headers=as_user).status_code == 200
    assert fake_adk.raw_state(user.id, sid)["posts"][0][OWN_VERSIONS_KEY] == [th]

    resp = _put(client, as_user, sid, post, {"connection_content_overrides": {th: None},
                                             "connection_parts_overrides": {th: None}})
    assert resp.status_code == 200, resp.text
    assert OWN_VERSIONS_KEY not in fake_adk.raw_state(user.id, sid)["posts"][0]
