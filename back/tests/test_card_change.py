"""The agent's setup change goes through the card's write path, all or nothing.

``services/sessions/card_change`` builds the changed board post on a copy, dry-validates the
whole change with the save's own validators (a SAVEPOINT rolled back), lets the caller cancel
the queued deliveries of accounts taken off, then writes the saved draft as the card PUT does.
A refusal is a result code with the board, the draft and every delivery as they were. The
board → draft write also clears a setting the board entry no longer has.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.schemas.session import UpdateSessionPostRequest
from app.services.post_variants import draft_target_ids
from app.services.sessions import card_change
from app.services.studio_drafts import ACCOUNTS_SET_KEY
from tests.factories import (
    make_linkedin_connection,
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

LATER = datetime.now(timezone.utc) + timedelta(days=8)


def _state(user, post) -> dict:
    return make_session_state(posts=[post], selected_post_id=post["id"], _user_id=str(user.id))


def _saved_card(draft, **fields) -> dict:
    post = make_session_post(saved_draft_id=str(draft.id), **fields)
    post["saved_revision"] = post["updated_at"]
    return post


def test_a_saved_two_part_x_post_switched_to_linkedin_only_is_refused_whole(db, user):
    """check_multipart_targets refuses it in the dry run: board, draft and X's delivery unchanged."""
    x, linkedin = make_x_connection(db, user), make_linkedin_connection(db, user)
    draft = make_post(db, user, content="one", status="scheduled", is_thread=True, social_connection_id=x.id)
    make_post_segment(db, draft, content="two", position=1)
    row = make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    db.commit()
    post = _saved_card(draft, post="one", parts=["one", "two"], is_thread=True,
                       social_connection_id=str(x.id), **{ACCOUNTS_SET_KEY: True})
    state = _state(user, post)
    before = deepcopy(state)
    cancelled = []

    result = card_change.apply_card_change(
        db, user, state, post["id"], UpdateSessionPostRequest(target_connection_ids=[linkedin.id]),
        before_write=cancelled.append,
    )

    assert result.code == card_change.MULTIPART_UNSUPPORTED and not result.ok and result.post is None
    assert result.fields["network"] == "linkedin"
    assert cancelled == []  # refused before (c): no delivery touched
    assert state == before
    db.expire_all()
    assert draft.social_connection_id == x.id
    assert draft_target_ids(draft) == [str(x.id)]
    assert row.status == "pending"


def test_an_untick_of_a_queued_account_hands_its_delivery_to_the_cancel_then_saves(db, user):
    """X + Threads queued; "only X": (b) passes and names Threads' delivery, (c) cancels it,
    (d) writes the draft on X alone; the board post comes back for the caller to assign."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True, "content_override": "hi, Threads"}})
    x_row = make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    th_row = make_scheduled_post(db, user, draft, threads, status="pending", scheduled_at=LATER)
    db.commit()
    post = _saved_card(draft, post="hello", social_connection_id=str(x.id),
                       per_connection_settings={str(threads.id): {"target": True, "content_override": "hi, Threads"}})
    state = _state(user, post)
    request = UpdateSessionPostRequest(target_connection_ids=[x.id])

    change = card_change.build_card_change(db, user, state, post["id"], request)
    assert isinstance(change, card_change.CardChange)
    assert change.accounts == [str(x.id)] and change.dropped == [str(threads.id)]
    assert change.before["per_connection_settings"][str(threads.id)]["target"] is True
    verdict = card_change.validate_card_change(db, user, state, change)
    assert verdict.ok
    assert [(q.scheduled_post_id, q.connection_id) for q in change.queued_dropped] == [(str(th_row.id), str(threads.id))]
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id), str(threads.id)]  # the dry run kept nothing
    assert th_row.status == "pending" and x_row.status == "pending"

    th_row.status = "cancelled"  # (c), as publish/cancel commits it
    db.commit()
    result = card_change.write_card_change(db, user, state, change)

    assert result.ok
    assert state["posts"][0] is post and str(threads.id) in post["per_connection_settings"]  # untouched until (e)
    assert result.post[ACCOUNTS_SET_KEY] is True
    assert result.post["saved_revision"] == result.post["updated_at"]
    assert card_change.board_with(state, result.post) == [result.post]
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id)]
    assert x_row.status == "pending"


def test_a_queued_account_taken_off_is_not_checked_against_the_copy_left(db, user):
    """The dropped X account's delivery is the cancel's: the shared text over X's limit passes
    while X goes; keeping X but dropping its short version is refused (undeliverable)."""
    x, threads = make_x_connection(db, user, subscription_type="None"), make_threads_connection(db, user)
    long_text = "word " * 80  # 400 characters: over a free X account's 280
    settings = {str(x.id): {"target": True, "content_override": "short for X"}}
    draft = make_post(db, user, content=long_text, status="scheduled", social_connection_id=threads.id,
                      per_connection_settings=settings)
    make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    make_scheduled_post(db, user, draft, threads, status="pending", scheduled_at=LATER)
    db.commit()
    post = _saved_card(draft, post=long_text, social_connection_id=str(threads.id),
                       per_connection_settings=deepcopy(settings))
    state = _state(user, post)

    untick = card_change.build_card_change(db, user, state, post["id"],
                                           UpdateSessionPostRequest(target_connection_ids=[threads.id]))
    assert card_change.validate_card_change(db, user, state, untick).ok

    shared = card_change.build_card_change(db, user, state, post["id"],
                                           UpdateSessionPostRequest(connection_content_overrides={str(x.id): None}))
    assert card_change.validate_card_change(db, user, state, shared).code == card_change.UNDELIVERABLE
    db.expire_all()
    assert draft.per_connection_settings[str(x.id)]["content_override"] == "short for X"


def test_taking_off_an_account_the_post_went_out_to_is_refused(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    make_scheduled_post(db, user, draft, threads, status="published", scheduled_at=LATER,
                        published_at=datetime.now(timezone.utc))
    db.commit()
    post = _saved_card(draft, post="hello", social_connection_id=str(x.id),
                       per_connection_settings={str(threads.id): {"target": True}})
    state = _state(user, post)

    result = card_change.apply_card_change(db, user, state, post["id"],
                                           UpdateSessionPostRequest(target_connection_ids=[x.id]))

    assert result.code == card_change.ACCOUNT_SENT
    assert result.fields == {"connection_ids": [str(threads.id)]}


def test_refusals_of_the_build_are_codes(db, user):
    x = make_x_connection(db, user)
    post = make_session_post(post="hello", social_connection_id=str(x.id))
    state = _state(user, post)
    stranger = "00000000-0000-0000-0000-000000000001"

    assert card_change.build_card_change(db, user, state, "nope", UpdateSessionPostRequest(
        target_connection_ids=[x.id])).code == card_change.POST_NOT_FOUND
    assert card_change.build_card_change(db, user, state, post["id"], UpdateSessionPostRequest(
        target_connection_ids=[stranger])).code == card_change.ACCOUNT_NOT_FOUND
    assert card_change.build_card_change(db, user, state, post["id"], UpdateSessionPostRequest(
        connection_platform_settings={str(x.id): {"reply_settings": "nobody"}})).code == card_change.SETTINGS_INVALID
    staged = {**state, f"_pending_update:{post['id']}": {"post_id": post["id"], "content": "new"}}
    assert card_change.build_card_change(db, user, staged, post["id"], UpdateSessionPostRequest(
        target_connection_ids=[x.id])).code == card_change.STAGED_EDIT
    with pytest.raises(ValueError):
        card_change.build_card_change(db, user, state, post["id"], UpdateSessionPostRequest(post="text"))


def test_an_unsaved_card_writes_its_shadow(db, user):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    shadow = make_post(db, user, content="hello", status="session_shadow", social_connection_id=x.id)
    db.commit()
    post = make_session_post(post="hello", social_connection_id=str(x.id), db_post_id=str(shadow.id))
    state = _state(user, post)

    result = card_change.apply_card_change(db, user, state, post["id"],
                                           UpdateSessionPostRequest(target_connection_ids=[x.id, threads.id]))

    assert result.ok
    db.expire_all()
    assert draft_target_ids(shadow) == [str(x.id), str(threads.id)]


def test_a_removed_setting_reaches_the_saved_draft(db, user):
    """The board entry lost reply_settings (merge drops a key only on null) — the
    draft write sends an explicit null, so the draft and its delivery lose it too."""
    x = make_x_connection(db, user)
    settings = {str(x.id): {"reply_settings": "following", "community_id": "123"}}
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      community_id="123", per_connection_settings=settings)
    db.commit()
    post = _saved_card(draft, post="hello", social_connection_id=str(x.id), community_id="123",
                       per_connection_settings=deepcopy(settings))
    state = _state(user, post)

    result = card_change.apply_card_change(db, user, state, post["id"], UpdateSessionPostRequest(
        connection_platform_settings={str(x.id): {"reply_settings": None, "community_id": None}}))

    assert result.ok
    db.expire_all()
    entry = draft.per_connection_settings[str(x.id)]
    assert "reply_settings" not in entry
    assert entry.get("community_id") is None and draft.community_id is None


def test_the_cards_own_reset_of_a_setting_reaches_its_draft(client, db, fake_adk, user, as_user, fake_redis):
    """The card PUT shares the write path: a setting set back to default leaves the draft too."""
    x = make_x_connection(db, user)
    settings = {str(x.id): {"reply_settings": "following"}}
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      per_connection_settings=settings)
    db.commit()
    post = _saved_card(draft, post="hello", social_connection_id=str(x.id), per_connection_settings=deepcopy(settings))
    sid = fake_adk.seed(user.id, state=_state(user, post))

    resp = client.put(f"/api/sessions/{sid}/posts/{post['id']}", headers=as_user,
                      json={"connection_platform_settings": {str(x.id): {"reply_settings": None}}})

    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert "reply_settings" not in (draft.per_connection_settings or {}).get(str(x.id), {})
