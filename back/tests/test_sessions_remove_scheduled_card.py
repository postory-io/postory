"""A scheduled chat card's Remove post unschedules it, and its restore re-arms it.

The card links its calendar post by ``saved_draft_id``; the remove checked only the shadow
(``db_post_id``), so the card went to history while its delivery stayed pending and would
still publish. Now the draft is archived with it, its deliveries cancelled and named on the
card; a restore re-arms those still ahead, and one whose time passed comes back a draft.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post, make_scheduled_post, make_x_connection
from tests.factories.credits import make_credit_purchase
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _scheduled_card(db, fake_adk, user):
    x = make_x_connection(db, user)
    make_credit_purchase(db, user, credits=50)  # a re-armed delivery is held against credits
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id)
    row = make_scheduled_post(db, user, draft, x, status="pending",
                              scheduled_at=datetime.now(timezone.utc) + timedelta(days=1))
    db.commit()
    card = make_session_post(post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id),
                             placement={"state": "scheduled", "connection_ids": [str(x.id)], "post_id": str(draft.id)})
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[card], _user_id=str(user.id)))
    return sid, card, draft, row


def test_remove_cancels_the_delivery_and_restore_rearms_it(client, db, fake_adk, user, as_user, fake_redis):
    sid, card, draft, row = _scheduled_card(db, fake_adk, user)

    resp = client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user)
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "cancelled"
    assert db.get(Post, draft.id).status == "archived"
    archived = fake_adk.raw_state(user.id, sid)["archived_posts"][0]
    assert archived["cancelled_delivery_ids"] == [str(row.id)]
    assert archived["placement"]["state"] == "scheduled" and archived["placement"]["at"]

    resp = client.post(f"/api/sessions/{sid}/posts/{card['id']}/restore", headers=as_user)
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "pending"
    assert db.get(Post, draft.id).status == "scheduled"


def test_a_restore_after_its_time_passed_comes_back_a_draft(client, db, fake_adk, user, as_user, fake_redis):
    sid, card, draft, row = _scheduled_card(db, fake_adk, user)
    row_id = row.id
    assert client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user).status_code == 200
    db.query(ScheduledPost).filter(ScheduledPost.id == row_id).update(
        {"scheduled_at": datetime.now(timezone.utc) - timedelta(hours=1)})
    db.commit()

    resp = client.post(f"/api/sessions/{sid}/posts/{card['id']}/restore", headers=as_user)
    assert resp.status_code == 200, resp.text
    restored = next(p for p in resp.json()["posts"] if p["id"] == card["id"])
    assert restored["placement"]["state"] == "draft_saved"  # read from the calendar: the front says why
    db.expire_all()
    assert db.get(Post, draft.id).status == "draft"
    assert db.get(ScheduledPost, row_id) is None  # passed: dropped, no "Cancelled" card beside it
