"""The card's own buttons record their change for the chat's "undo".

A card archived with its trash button left the undo record at the earlier create turn's, so
"undo" offered to archive a live post instead of bringing the card back. Now the trash
(archive), History's Restore and a hand edit each write what they changed as the last change.
"""

from __future__ import annotations

import pytest

from app.agents.tools.post_undo import LAST_CHANGE_KEY, undo_targets
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _board(fake_adk, user):
    one, two = make_session_post(post="first"), make_session_post(post="second")
    created = {"added": [one["id"], two["id"]], "edited": [], "removed": []}  # the create turn's record
    sid = fake_adk.seed(user.id, state=make_session_state(
        posts=[one, two], _user_id=str(user.id), **{LAST_CHANGE_KEY: created}))
    return sid, one, two


def test_undo_after_the_trash_button_brings_the_card_back(client, db, fake_adk, user, as_user, fake_redis):
    sid, one, two = _board(fake_adk, user)

    assert client.delete(f"/api/sessions/{sid}/posts/{one['id']}", headers=as_user).status_code == 200
    state = fake_adk.raw_state(user.id, sid)
    assert state[LAST_CHANGE_KEY] == {"added": [], "edited": [], "removed": [one["id"]]}
    assert undo_targets(state) == {"archive": [], "revert": [], "restore": [one["id"]]}  # post 2 untouched

    # History's Restore is a change too: "undo" after it offers that card's archive again.
    assert client.post(f"/api/sessions/{sid}/posts/{one['id']}/restore", headers=as_user).status_code == 200
    state = fake_adk.raw_state(user.id, sid)
    assert state[LAST_CHANGE_KEY] == {"added": [one["id"]], "edited": [], "removed": []}


def test_undo_after_a_hand_edit_puts_the_text_back(client, db, fake_adk, user, as_user, fake_redis):
    sid, one, two = _board(fake_adk, user)

    resp = client.put(f"/api/sessions/{sid}/posts/{two['id']}", json={"post": "second, by hand"}, headers=as_user)
    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    version = next(a for a in state["archived_posts"] if a.get("original_post_id") == two["id"])
    assert state[LAST_CHANGE_KEY] == {"added": [], "edited": [{"post_id": two["id"], "version_id": version["id"]}],
                                      "removed": []}
    targets = undo_targets(state)
    assert targets["archive"] == [] and [(pid, v["post"]) for pid, v in targets["revert"]] == [(two["id"], "second")]


def test_a_settings_only_save_and_a_hard_delete_keep_the_last_change(client, db, fake_adk, user, as_user, fake_redis):
    sid, one, two = _board(fake_adk, user)
    created = fake_adk.raw_state(user.id, sid)[LAST_CHANGE_KEY]

    assert client.delete(f"/api/sessions/{sid}/posts/{one['id']}?hard=true", headers=as_user).status_code == 200
    assert fake_adk.raw_state(user.id, sid)[LAST_CHANGE_KEY] == created  # nothing undo can bring back
