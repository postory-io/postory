"""The card picker's selection is the card's own.

The card PUT's ``target_connection_ids`` (``sessions/posts._apply_targets``) writes the
``accounts_set`` marker, so the agent's next edit reads the card's accounts
(``post_accounts.post_accounts``) — the ones the user left ticked, or none — never the chat's.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.post_accounts import post_accounts
from app.services.studio_drafts import ACCOUNTS_SET_KEY
from tests.factories import make_bluesky_connection, make_threads_connection, make_x_connection
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = [pytest.mark.integration,
              pytest.mark.usefixtures("no_paused_channels")]  # several unpaid channels


def _chat(fake_adk, user, accounts, post):
    """A chat on X (main), Threads and Bluesky whose card goes to all three, as a create left it."""
    x, threads, bluesky = accounts
    state = make_session_state(posts=[post], selected_post_id=post["id"], _user_id=str(user.id))
    state["social_connection_id"] = str(x.id)
    state["social_connection_platform"] = "x"
    state["social_connection_ids"] = [str(x.id), str(threads.id), str(bluesky.id)]
    return fake_adk.seed(user.id, state=state)


def _put(client, as_user, sid, post, body):
    return client.put(f"/api/sessions/{sid}/posts/{post['id']}", json=body, headers=as_user)


def test_an_untick_on_the_card_is_kept_by_the_agents_next_read(client, db, fake_adk, user, as_user, fake_redis):
    accounts = x, threads, bluesky = (make_x_connection(db, user), make_threads_connection(db, user),
                                      make_bluesky_connection(db, user))
    db.commit()
    settings = {str(threads.id): {"target": True}, str(bluesky.id): {"target": True, "parts_override": ["sky"]}}
    # Each post owns its accounts: the card's pick changes that post alone, never a 409.
    post = make_session_post(post="hello", per_connection_settings=settings)
    sid = _chat(fake_adk, user, accounts, post)

    resp = _put(client, as_user, sid, post, {"target_connection_ids": [str(x.id), str(threads.id)]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["social_connection_ids"] == [a.id.__str__() for a in accounts]  # the default stays
    stored = fake_adk.raw_state(user.id, sid)
    card = stored["posts"][0]
    assert card[ACCOUNTS_SET_KEY] is True
    assert [a[0] for a in post_accounts(stored, card, contexts=False)] == [str(x.id), str(threads.id)]

    # Every account taken off: none, never the chat's main one.
    assert _put(client, as_user, sid, post, {"target_connection_ids": []}).status_code == 200
    stored = fake_adk.raw_state(user.id, sid)
    card = stored["posts"][0]
    assert card[ACCOUNTS_SET_KEY] is True and card["accounts_cleared"] is True
    assert post_accounts(stored, card, contexts=False) == []

    # A text-only save keeps the marker.
    assert _put(client, as_user, sid, post, {"post": "hello again"}).status_code == 200
    assert fake_adk.raw_state(user.id, sid)["posts"][0][ACCOUNTS_SET_KEY] is True


def test_write_for_changes_the_default_and_no_post_moves(client, db, fake_adk, user, as_user, fake_redis):
    """``PUT /accounts`` (a delta) changes the chat's default for new posts only; the board's post
    keeps its accounts, the response lists them beside the default, and there is no undo route."""
    accounts = x, threads, bluesky = (make_x_connection(db, user), make_threads_connection(db, user),
                                      make_bluesky_connection(db, user))
    db.commit()
    post = make_session_post(post="hello", per_connection_settings={
        str(threads.id): {"target": True}, str(bluesky.id): {"target": True, "parts_override": ["sky"]}})
    sid = _chat(fake_adk, user, accounts, post)

    resp = client.put(f"/api/sessions/{sid}/accounts", json={"remove": [str(bluesky.id)]}, headers=as_user)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["social_connection_ids"] == [str(x.id), str(threads.id)] and "moved" not in body
    assert body["posts_connection_ids"] == [str(x.id), str(threads.id), str(bluesky.id)]
    assert "follows_chat" not in body["posts"][0]
    stored = fake_adk.raw_state(user.id, sid)
    card = stored["posts"][0]
    assert card["social_connection_id"] == str(x.id)  # pinned to the main it read
    assert [a[0] for a in post_accounts(stored, card, contexts=False)] == [str(x.id), str(threads.id), str(bluesky.id)]
    gone = client.post(f"/api/sessions/{sid}/accounts/undo", json={"change_id": "c"}, headers=as_user)
    assert gone.status_code in (404, 405)

    last = client.put(f"/api/sessions/{sid}/accounts", json={"social_connection_ids": []}, headers=as_user)
    assert (last.status_code, last.json().get("code")) == (409, "last_account")
