"""A saved board card is its saved draft, live — and an edit keeps its state line.

Studio fix round 4:

* a saved card's account switch (and its text) reached the draft only at the next
  Save or Queue, so /drafts and Edit & Schedule showed the draft on its old
  account. Every card edit now writes the draft through the Save's own path
  (``studio_drafts.update_session_draft``): text, account, the accounts it goes to
  and each one's own version.
* the post routes' responses carried no board placement, so the card's "Draft" /
  "Scheduled · time" line went blank after any edit until a reload.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.post_variants import draft_target_ids
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_post_segment,
    make_scheduled_post,
    make_threads_connection,
    make_x_connection,
)
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _seed(fake_adk, user, post):
    state = make_session_state(posts=[post], selected_post_id=post["id"], _user_id=str(user.id))
    return fake_adk.seed(user.id, state=state)


def _accounts(db, user):
    return make_x_connection(db, user), make_threads_connection(db, user), make_bluesky_connection(db, user)


def _put(client, as_user, sid, post, body):
    return client.put(f"/api/sessions/{sid}/posts/{post['id']}", json=body, headers=as_user)


def test_a_saved_cards_account_switch_reaches_its_draft(client, db, fake_adk, user, as_user, fake_redis):
    x, threads, bluesky = _accounts(db, user)
    draft = make_post(
        db, user, content="hello", status="draft", social_connection_id=x.id,
        per_connection_settings={
            str(x.id): {"share_with_followers": True},
            str(threads.id): {"target": True, "content_override": "hello, Threads"},
        },
    )
    db.commit()
    post = make_session_post(
        post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id),
        per_connection_settings={str(threads.id): {"target": True, "content_override": "hello, Threads"}},
    )
    post["saved_revision"] = post["updated_at"]
    sid = _seed(fake_adk, user, post)

    resp = _put(client, as_user, sid, post, {"social_connection_id": str(bluesky.id)})
    assert resp.status_code == 200, resp.text

    db.expire_all()
    # Bluesky is the draft's account now, Threads keeps its own version, X is gone.
    assert draft.social_connection_id == bluesky.id
    assert set(draft_target_ids(draft)) == {str(bluesky.id), str(threads.id)}
    assert str(x.id) not in (draft.per_connection_settings or {})
    assert draft.per_connection_settings[str(threads.id)]["content_override"] == "hello, Threads"
    # The draft holds this edit: a later Save has nothing left to copy.
    stored = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert stored["saved_revision"] == stored["updated_at"]
    # The response keeps the card's state line.
    body = resp.json()["posts"][0]
    assert body["saved_draft_id"] == str(draft.id)
    assert body["placement"]["state"] == "draft_saved"


def test_a_saved_cards_text_edit_reaches_its_draft(client, db, fake_adk, user, as_user, fake_redis):
    x = make_x_connection(db, user)
    shadow = make_post(db, user, content="hello", status="session_shadow", social_connection_id=x.id)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    post = make_session_post(
        post="hello", social_connection_id=str(x.id), db_post_id=str(shadow.id), saved_draft_id=str(draft.id),
    )
    sid = _seed(fake_adk, user, post)

    resp = _put(client, as_user, sid, post, {"post": "hello again"})
    assert resp.status_code == 200, resp.text

    db.expire_all()
    assert draft.content == "hello again"
    assert shadow.content == "hello again"


def test_an_edit_keeps_a_scheduled_cards_placement(client, db, fake_adk, user, as_user, fake_redis):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id)
    at = datetime.now(timezone.utc) + timedelta(days=1)
    make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=at)
    db.commit()
    post = make_session_post(post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    sid = _seed(fake_adk, user, post)

    resp = _put(client, as_user, sid, post, {"post": "hello, later"})
    assert resp.status_code == 200, resp.text

    placement = resp.json()["posts"][0]["placement"]
    assert placement["state"] == "scheduled"
    assert placement["connection_ids"] == [str(x.id)]
    db.expire_all()
    assert draft.content == "hello, later"


def test_a_saved_card_mid_publish_refuses_the_account_switch(client, db, fake_adk, user, as_user, fake_redis):
    x, threads, _bluesky = _accounts(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id)
    make_scheduled_post(db, user, draft, x, status="publishing")
    db.commit()
    post = make_session_post(post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    sid = _seed(fake_adk, user, post)

    resp = _put(client, as_user, sid, post, {"social_connection_id": str(threads.id)})
    assert resp.status_code == 409, resp.text

    db.expire_all()
    assert draft.social_connection_id == x.id
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["social_connection_id"] == str(x.id)


def test_an_unsaved_card_leaves_no_draft_behind(client, db, fake_adk, user, as_user, fake_redis):
    x, threads, _bluesky = _accounts(db, user)
    shadow = make_post(db, user, content="hello", status="session_shadow", social_connection_id=x.id)
    db.commit()
    post = make_session_post(post="hello", social_connection_id=str(x.id), db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)

    resp = _put(client, as_user, sid, post, {"social_connection_id": str(threads.id)})
    assert resp.status_code == 200, resp.text

    body = resp.json()["posts"][0]
    assert body["placement"] is None and body["saved_draft_id"] is None
    db.expire_all()
    assert shadow.social_connection_id == threads.id


def test_a_saved_thread_cards_accounts_reach_its_draft_with_its_parts(
    client, db, fake_adk, user, as_user, fake_redis,
):
    """. One PUT with the thread's parts and the composer's
    channels: the saved draft (a post of its own, beside the shadow) has both
    at once — never the old accounts until a later Save copies them."""
    x, threads, bluesky = _accounts(db, user)
    shadow = make_post(db, user, content="one", status="session_shadow", is_thread=True, social_connection_id=x.id)
    make_post_segment(db, shadow, content="two", position=1)
    draft = make_post(
        db, user, content="one", status="draft", is_thread=True, social_connection_id=x.id,
        per_connection_settings={str(bluesky.id): {"target": True}},
    )
    draft_seg = make_post_segment(db, draft, content="two", position=1)
    db.commit()
    post = make_session_post(
        post="one", parts=["one", "two"], is_thread=True, social_connection_id=str(x.id),
        db_post_id=str(shadow.id), saved_draft_id=str(draft.id),
        per_connection_settings={str(bluesky.id): {"target": True}},
    )
    post["saved_revision"] = post["updated_at"]
    sid = _seed(fake_adk, user, post)

    resp = _put(client, as_user, sid, post, {
        "parts": [{"content": "one"}, {"id": str(draft_seg.id), "content": "two!"}],
        "target_connection_ids": [str(x.id), str(threads.id)],
    })
    assert resp.status_code == 200, resp.text

    db.expire_all()
    assert set(draft_target_ids(draft)) == {str(x.id), str(threads.id)}
    assert [segment.content for segment in sorted(draft.segments, key=lambda s: s.position)] == ["two!"]
    assert draft.id != shadow.id


def test_a_card_with_every_account_taken_off_is_for_none(client, db, fake_adk, user, as_user, fake_redis):
    """. Unticking the card's only account and applying: the
    card is for no account — not the chat's, which it used to fall back to —
    and so is its saved draft; a reopen shows it with none."""
    x, _threads, bluesky = _accounts(db, user)
    draft = make_post(
        db, user, content="hello", status="draft", social_connection_id=x.id,
        per_connection_settings={str(bluesky.id): {"target": True}},
    )
    db.commit()
    post = make_session_post(
        post="hello", saved_draft_id=str(draft.id),
        per_connection_settings={str(bluesky.id): {"target": True}},
    )
    post["saved_revision"] = post["updated_at"]
    state = make_session_state(posts=[post], selected_post_id=post["id"], _user_id=str(user.id))
    state["social_connection_id"] = str(x.id)
    sid = fake_adk.seed(user.id, state=state)

    resp = _put(client, as_user, sid, post, {"target_connection_ids": []})
    assert resp.status_code == 200, resp.text

    stored = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert stored["accounts_cleared"] is True
    assert stored["social_connection_id"] is None
    assert not any((entry or {}).get("target") for entry in stored["per_connection_settings"].values())
    assert resp.json()["posts"][0]["accounts_cleared"] is True
    db.expire_all()
    assert draft.social_connection_id is None
    assert draft_target_ids(draft) == []

    # Ticking an account again gives the card that account.
    again = _put(client, as_user, sid, post, {"social_connection_id": str(bluesky.id), "target_connection_ids": [str(bluesky.id)]})
    assert again.status_code == 200, again.text
    stored = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert not stored.get("accounts_cleared")
    db.expire_all()
    assert draft.social_connection_id == bluesky.id


def _chat_card(fake_adk, user, x, post):
    """A card in a chat whose main account is ``x``."""
    state = make_session_state(posts=[post], selected_post_id=post["id"], _user_id=str(user.id))
    state["social_connection_id"] = str(x.id)
    return fake_adk.seed(user.id, state=state)


def test_history_keeps_a_cleared_cards_accounts_off(client, db, fake_adk, user, as_user, fake_redis):
    """. A card with every account taken off, then edited: its
    History copy is for no account too, so restoring the old text never brings
    the chat's account back — whether the edit only changed the text or also
    gave the card an account again."""
    x, _threads, bluesky = _accounts(db, user)
    db.commit()
    post = make_session_post(post="hello")
    sid = _chat_card(fake_adk, user, x, post)
    assert _put(client, as_user, sid, post, {"target_connection_ids": []}).status_code == 200

    assert _put(client, as_user, sid, post, {"post": "hello again"}).status_code == 200
    archived = fake_adk.raw_state(user.id, sid)["archived_posts"]
    assert archived[-1]["post"] == "hello" and archived[-1]["accounts_cleared"] is True

    # An edit that gives the card an account again keeps the old copy's none.
    edit = {"post": "hello, Bluesky", "social_connection_id": str(bluesky.id)}
    assert _put(client, as_user, sid, post, edit).status_code == 200
    archived = fake_adk.raw_state(user.id, sid)["archived_posts"]
    assert archived[-1]["post"] == "hello again" and archived[-1]["accounts_cleared"] is True

    resp = client.post(f"/api/sessions/{sid}/posts/{archived[0]['id']}/restore", headers=as_user)
    assert resp.status_code == 200, resp.text
    restored = next(p for p in resp.json()["posts"] if p["id"] == archived[0]["id"])
    assert restored["accounts_cleared"] is True and restored["social_connection_id"] is None


def test_a_target_list_without_the_inherited_main_moves_the_main(client, db, fake_adk, user, as_user, fake_redis):
    """. target_connection_ids is replace-all: a card that
    inherits the chat's X, given [Bluesky], is for Bluesky alone — never X and
    Bluesky. The list wins over a main it does not hold."""
    x, threads, bluesky = _accounts(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    post = make_session_post(post="hello", saved_draft_id=str(draft.id))
    post["saved_revision"] = post["updated_at"]
    post["own_accounts"] = True  # a calendar post opened in the chat: its own accounts
    sid = _chat_card(fake_adk, user, x, post)

    resp = _put(client, as_user, sid, post, {"target_connection_ids": [str(bluesky.id)]})
    assert resp.status_code == 200, resp.text
    stored = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert stored["social_connection_id"] == str(bluesky.id)
    db.expire_all()
    assert draft.social_connection_id == bluesky.id
    assert set(draft_target_ids(draft)) == {str(bluesky.id)}

    # A main named beside a list that does not hold it: the list wins.
    body = {"social_connection_id": str(x.id), "target_connection_ids": [str(threads.id), str(bluesky.id)]}
    resp = _put(client, as_user, sid, post, body)
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert draft.social_connection_id == threads.id
    assert set(draft_target_ids(draft)) == {str(threads.id), str(bluesky.id)}


def test_a_saved_threads_parts_and_versions_are_checked_together(client, db, fake_adk, user, as_user, fake_redis):
    """. A queued free X account follows the shared thread; one
    save makes the first part 400 characters (for Threads) and gives X its own
    short version: the draft as saved is deliverable — never refused for the old
    X copy the same save replaces."""
    x = make_x_connection(db, user, subscription_type="None")  # free: 280
    threads = make_threads_connection(db, user)
    shadow = make_post(db, user, content="one", status="session_shadow", is_thread=True, social_connection_id=x.id)
    make_post_segment(db, shadow, content="two", position=1)
    draft = make_post(
        db, user, content="one", status="scheduled", is_thread=True, social_connection_id=x.id,
        per_connection_settings={str(threads.id): {"target": True}},
    )
    draft_seg = make_post_segment(db, draft, content="two", position=1)
    make_scheduled_post(db, user, draft, x, status="pending")
    db.commit()
    post = make_session_post(
        post="one", parts=["one", "two"], is_thread=True, social_connection_id=str(x.id),
        db_post_id=str(shadow.id), saved_draft_id=str(draft.id),
        per_connection_settings={str(threads.id): {"target": True}},
    )
    post["saved_revision"] = post["updated_at"]
    sid = _seed(fake_adk, user, post)

    long = "a" * 400
    resp = _put(client, as_user, sid, post, {
        "parts": [{"content": long}, {"id": str(draft_seg.id), "content": "two"}],
        "connection_parts_overrides": {str(x.id): [{"content": "short"}, {"content": "two"}]},
    })
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert draft.content == long
    assert draft.per_connection_settings[str(x.id)]["parts_override"][0] == "short"

    # The same save with no X version is refused whole: the draft is left as it was.
    resp = _put(client, as_user, sid, post, {
        "parts": [{"content": long + "!"}, {"id": str(draft_seg.id), "content": "two"}],
        "connection_parts_overrides": {str(x.id): None},
    })
    assert resp.status_code == 400, resp.text
    db.expire_all()
    assert draft.content == long
    assert draft.per_connection_settings[str(x.id)]["parts_override"][0] == "short"


@pytest.mark.parametrize("thread", [False, True])
def test_a_cards_new_date_reaches_its_saved_draft(client, db, fake_adk, user, as_user, fake_redis, thread):
    """. A date set on a saved card (single post or thread)
    goes onto its saved draft in the same write; an edit naming no date keeps
    the draft's."""
    x = make_x_connection(db, user)
    old_date = datetime(2030, 1, 5, 9, 0, tzinfo=timezone.utc)
    shadow = make_post(db, user, content="one", status="session_shadow", is_thread=thread, social_connection_id=x.id)
    draft = make_post(db, user, content="one", status="draft", is_thread=thread, social_connection_id=x.id,
                      event_date=old_date)
    segment = make_post_segment(db, draft, content="two", position=1) if thread else None
    if thread:
        make_post_segment(db, shadow, content="two", position=1)
    db.commit()
    post = make_session_post(
        post="one", parts=["one", "two"] if thread else None, is_thread=thread, social_connection_id=str(x.id),
        db_post_id=str(shadow.id), saved_draft_id=str(draft.id),
    )
    post["saved_revision"] = post["updated_at"]
    sid = _seed(fake_adk, user, post)

    new_date = datetime(2030, 2, 10, 12, 30, tzinfo=timezone.utc)
    body = {"event_date": new_date.isoformat()}
    if thread:
        body["parts"] = [{"content": "one"}, {"id": str(segment.id), "content": "two"}]
    resp = _put(client, as_user, sid, post, body)
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert draft.event_date == new_date

    resp = _put(client, as_user, sid, post, {"post": "one, again"} if not thread else {
        "parts": [{"content": "one, again"}, {"id": str(segment.id), "content": "two"}],
    })
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert draft.event_date == new_date
