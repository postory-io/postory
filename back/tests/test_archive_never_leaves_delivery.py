"""A card's remove, delete and archive button never leave a delivery to go out.

A remove when the only delivery is out now (a ``publishing`` row the scheduler claimed, a
Publish now in flight) is refused, and the card stays.
A card linked only by ``db_post_id`` (a shadow the scheduler delivers) has its delivery
cancelled, on the web and in chat, and a restore re-arms it on the same post.
The chat's archive-offer button never moves a scheduled card off the board with its delivery left.
A restore whose re-arm hits a limit or a credit shortfall is refused, the draft back with no
dead row: the ids a later restore retries are retired; "schedule it for …" retries.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.plan_limits import LimitExceeded
from tests.factories import make_post, make_publish_task, make_scheduled_post, make_x_connection
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

LATER = timedelta(days=1)


def _card(db, user, *, link: str, post_status: str = "scheduled", row_status: str | None = "pending"):
    """A board card whose post (linked by ``link``: saved_draft_id or db_post_id) has one delivery."""
    x = make_x_connection(db, user)
    make_credit_purchase(db, user, credits=50)
    post = make_post(db, user, content="hello", status=post_status, social_connection_id=x.id)
    row = make_scheduled_post(db, user, post, x, status=row_status,
                              scheduled_at=datetime.now(timezone.utc) + LATER) if row_status else None
    db.commit()
    card = make_session_post(post="hello", social_connection_id=str(x.id), **{link: str(post.id)})
    return card, post, row, x


def _seed(fake_adk, user, *cards):
    return fake_adk.seed(user.id, state=make_session_state(posts=list(cards), _user_id=str(user.id)))



def test_a_remove_while_its_delivery_is_publishing_is_refused_and_the_card_stays(
        client, db, fake_adk, user, as_user, fake_redis):
    card, draft, row, _x = _card(db, user, link="saved_draft_id", row_status="publishing")
    sid = _seed(fake_adk, user, card)

    resp = client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user)

    assert resp.status_code == 409, resp.text
    state = fake_adk.raw_state(user.id, sid)
    assert [p["id"] for p in state["posts"]] == [card["id"]] and not state.get("archived_posts")
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "publishing"
    assert db.get(Post, draft.id).status == "scheduled"


def test_a_remove_during_a_publish_now_is_refused(client, db, fake_adk, user, as_user, fake_redis):
    card, draft, _row, x = _card(db, user, link="saved_draft_id", post_status="draft", row_status=None)
    make_publish_task(db, user, post=draft, connection=x, status="pending")
    db.commit()
    sid = _seed(fake_adk, user, card)

    resp = client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user)

    assert resp.status_code == 409, resp.text
    assert [p["id"] for p in fake_adk.raw_state(user.id, sid)["posts"]] == [card["id"]]


def test_a_chat_delete_while_publishing_keeps_the_card(db, user, fake_redis):
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries

    card, _draft, row, _x = _card(db, user, link="saved_draft_id", row_status="publishing")
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id)}

    result = asyncio.run(archive_with_deliveries(state, card["id"]))

    assert result is not None and result["success"] is False
    assert [p["id"] for p in state["posts"]] == [card["id"]]
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "publishing"



def test_a_shadow_only_card_remove_cancels_its_delivery_and_restore_rearms_it(
        client, db, fake_adk, user, as_user, fake_redis):
    card, shadow, row, _x = _card(db, user, link="db_post_id")
    sid = _seed(fake_adk, user, card)

    resp = client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user)

    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "cancelled"
    assert db.get(Post, shadow.id).status == "archived"
    archived = fake_adk.raw_state(user.id, sid)["archived_posts"][0]
    assert archived["cancelled_delivery_ids"] == [str(row.id)]
    assert archived["cancelled_delivery_post_ids"] == [str(shadow.id)]

    resp = client.post(f"/api/sessions/{sid}/posts/{card['id']}/restore", headers=as_user)
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "pending"
    assert db.get(Post, shadow.id).status == "scheduled"


def test_a_chat_delete_of_a_shadow_only_card_cancels_and_restore_rearms(db, user, fake_redis):
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries, restore_saved

    card, shadow, row, _x = _card(db, user, link="db_post_id")
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id)}

    done = asyncio.run(archive_with_deliveries(state, card["id"]))

    assert done is not None and done["success"] is True
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "cancelled"
    archived = state["archived_posts"][0]
    assert archived["cancelled_delivery_post_ids"] == [str(shadow.id)]

    state["posts"], state["archived_posts"] = [archived], []  # "restore it": back on the board
    asyncio.run(restore_saved(state, [card["id"]]))
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "pending"
    assert "cancelled_delivery_ids" not in state["posts"][0]



def test_the_archive_button_cancels_a_scheduled_cards_delivery_and_keeps_a_publishing_one(db, user, fake_redis):
    from app.agents.graph.pipeline.archive_offer import archive_confirmed_node, board_entry
    from app.agents.graph.pipeline.schedule_ops import TURN_ACTIONS_KEY
    from app.agents.shared.constants import PREV_ARCHIVE_OFFER_KEY, TURN_OFFER_ID_KEY

    queued, _d1, queued_row, _x = _card(db, user, link="saved_draft_id")
    out_now, _d2, out_row, _x2 = _card(db, user, link="saved_draft_id", row_status="publishing")
    state = {"posts": [queued, out_now], "archived_posts": [], "_session_id": "s", TURN_OFFER_ID_KEY: "o1"}
    state[PREV_ARCHIVE_OFFER_KEY] = {"offer_id": "o1", "kind": "manage",
                                     "posts": [board_entry(state, queued), board_entry(state, out_now)]}
    state["_user_id"] = str(user.id)

    asyncio.run(archive_confirmed_node(FakeCtx(state), None))

    assert [r["code"] for r in state[TURN_ACTIONS_KEY]] == ["archived", "publishing_now"]
    assert [p["id"] for p in state["posts"]] == [out_now["id"]]
    assert state["archived_posts"][0]["cancelled_delivery_ids"] == [str(queued_row.id)]
    db.expire_all()
    assert db.get(ScheduledPost, queued_row.id).status == "cancelled"
    assert db.get(ScheduledPost, out_row.id).status == "publishing"



def test_a_restore_at_a_limit_is_refused_not_crashed_and_leaves_no_cancelled_row(
        client, db, fake_adk, user, as_user, fake_redis, monkeypatch):
    from app.services import scheduled_posts_write

    card, draft, row, _x = _card(db, user, link="saved_draft_id")
    sid = _seed(fake_adk, user, card)
    assert client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user).status_code == 200

    def at_cap(*_a, **_k):
        raise LimitExceeded("limit_exceeded", "scheduled_posts", 10, 10, "free")

    monkeypatch.setattr(scheduled_posts_write, "check_scheduled_posts_limit", at_cap)
    row_id = row.id
    resp = client.post(f"/api/sessions/{sid}/posts/{card['id']}/restore", headers=as_user)

    assert resp.status_code == 200, resp.text
    restored = next(p for p in fake_adk.raw_state(user.id, sid)["posts"] if p["id"] == card["id"])
    assert "cancelled_delivery_ids" not in restored and "cancelled_delivery_post_ids" not in restored
    db.expire_all()
    assert db.get(ScheduledPost, row_id) is None  # refused: dropped, never a second "Cancelled" card
    assert db.get(Post, draft.id).status == "draft"


# --- restores and offers --------------------------------------------------------------------------

def test_restoring_post_b_leaves_an_earlier_refused_restore_of_a_alone(db, user, fake_redis):
    """A's refused restore kept its ids; "restore post B" re-armed A too. A card still holding
    such ids (a chat from before retired them) is left alone."""
    from app.agents.graph.pipeline.manage import manage_apply_node
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries
    from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan

    card_a, draft_a, row_a, _xa = _card(db, user, link="saved_draft_id", post_status="draft")
    row_a.status = "cancelled"
    db.commit()
    card_a.update(cancelled_delivery_ids=[str(row_a.id)], cancelled_delivery_post_ids=[str(draft_a.id)])
    card_b, _draft_b, row_b, _xb = _card(db, user, link="saved_draft_id")
    state = {"posts": [card_a, card_b], "archived_posts": [], "_user_id": str(user.id), "_session_id": "s",
             "mode": {"name": "Auto", "slug": "auto"}, "selected_post_id": None}
    assert asyncio.run(archive_with_deliveries(state, card_b["id"]))["success"]

    asyncio.run(manage_apply_node(FakeCtx(state), ManagePlan(operations=[ManageOperation(action="restore_last")])))

    db.expire_all()
    assert db.get(ScheduledPost, row_b.id).status == "pending"  # B, the one asked for, is back
    assert db.get(ScheduledPost, row_a.id).status == "cancelled"  # A is not retried behind the user's back
    assert next(p for p in state["posts"] if p["id"] == card_a["id"])["cancelled_delivery_ids"] == [str(row_a.id)]


def test_a_restore_of_a_far_future_delivery_never_calls_it_passed(db, user, fake_redis):
    """A time 45 days ahead (too_far) was dropped as "passed"; only a time gone is passed."""
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries
    from app.services.studio_archive import restore_archived

    card, draft, row, _x = _card(db, user, link="saved_draft_id")
    gone = make_scheduled_post(db, user, draft, make_x_connection(db, user), status="pending",
                               scheduled_at=datetime.now(timezone.utc) + LATER)
    db.commit()
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id)}
    assert asyncio.run(archive_with_deliveries(state, card["id"]))["success"]
    row.scheduled_at = datetime.now(timezone.utc) + timedelta(days=45)
    gone.scheduled_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db.commit()

    row_id, gone_id = row.id, gone.id
    params = restore_archived(db, user, draft.id, [row_id, gone_id]).params

    assert [line["scheduled_post_id"] for line in params["passed"]] == [str(gone_id)]
    far = params["rearmed"] + params["refused"]  # re-timed through the calendar, or refused with its id
    assert [line["scheduled_post_id"] for line in far] == [str(row_id)]


@pytest.mark.parametrize("why", ["refused", "passed"])
def test_a_web_restore_that_rearmed_nothing_reads_draft_and_says_why(
        client, db, fake_adk, user, as_user, fake_redis, monkeypatch, why):
    """The web restore kept the archived card's "scheduled" placement after a refusal or a
    passed time (the row cancelled), and the page's back-as-a-draft notice never showed."""
    from app.services import scheduled_posts_write

    card, _shadow, row, x = _card(db, user, link="db_post_id")
    sid = _seed(fake_adk, user, card)
    assert client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user).status_code == 200
    if why == "refused":
        def at_cap(*_a, **_k):
            raise LimitExceeded("limit_exceeded", "scheduled_posts", 10, 10, "free")
        monkeypatch.setattr(scheduled_posts_write, "check_scheduled_posts_limit", at_cap)
    else:
        db.expire_all()
        db.get(ScheduledPost, row.id).scheduled_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()

    row_id, x_id = row.id, x.id
    resp = client.post(f"/api/sessions/{sid}/posts/{card['id']}/restore", headers=as_user)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    restored = next(p for p in body["posts"] if p["id"] == card["id"])
    assert restored["placement"]["state"] == "draft_saved"
    assert body["restore"] == {"rearmed": [], "passed": [str(x_id)] * (why == "passed"),
                               "refused": [str(x_id)] * (why == "refused")}
    db.expire_all()
    assert db.get(ScheduledPost, row_id) is None  # dropped: no "Cancelled" card beside the draft


def test_a_web_restore_that_rearmed_reads_scheduled(client, db, fake_adk, user, as_user, fake_redis):
    card, _shadow, row, x = _card(db, user, link="db_post_id")
    sid = _seed(fake_adk, user, card)
    assert client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user).status_code == 200

    body = client.post(f"/api/sessions/{sid}/posts/{card['id']}/restore", headers=as_user).json()

    restored = next(p for p in body["posts"] if p["id"] == card["id"])
    assert restored["placement"]["state"] == "scheduled"
    assert body["restore"] == {"rearmed": [str(x.id)], "passed": [], "refused": []}


# --- a saved post with nothing queued ------------------------------------------------

def _click_archive(user, card):
    from app.agents.graph.pipeline.archive_offer import archive_confirmed_node, board_entry
    from app.agents.shared.constants import PREV_ARCHIVE_OFFER_KEY, TURN_OFFER_ID_KEY

    state = {"posts": [card], "archived_posts": [], "_session_id": "s", "_user_id": str(user.id),
             "mode": {"name": "Auto", "slug": "auto"}, "selected_post_id": None, TURN_OFFER_ID_KEY: "o1"}
    state[PREV_ARCHIVE_OFFER_KEY] = {"offer_id": "o1", "kind": "manage", "posts": [board_entry(state, card)]}
    asyncio.run(archive_confirmed_node(FakeCtx(state), None))
    return state


@pytest.mark.parametrize("row_status", [None, "cancelled"])
def test_the_archive_button_takes_an_unscheduled_posts_draft_to_the_archive_and_undo_brings_it_back(
        db, user, fake_redis, row_status):
    """The reply said "Moved to your Archive" while the draft stayed on its Calendar day."""
    from app.agents.graph.pipeline.manage import manage_apply_node
    from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
    from app.agents.graph.pipeline.schedule_ops import TURN_ACTIONS_KEY

    card, draft, _row, _x = _card(db, user, link="saved_draft_id", post_status="draft", row_status=row_status)
    draft_id = draft.id

    state = _click_archive(user, card)

    [result] = state[TURN_ACTIONS_KEY]
    assert (result["code"], result["post_id"], result["params"]["cancelled"]) == ("archived", str(draft_id), [])
    assert state["posts"] == [] and state["archived_posts"][0]["cancelled_delivery_post_ids"] == [str(draft_id)]
    db.expire_all()
    assert db.get(Post, draft_id).status == "archived"

    asyncio.run(manage_apply_node(FakeCtx(state), ManagePlan(operations=[ManageOperation(action="restore_last")])))

    assert [p["id"] for p in state["posts"]] == [card["id"]]
    db.expire_all()
    assert db.get(Post, draft_id).status == "draft"


def test_the_archive_button_takes_both_the_draft_and_a_queued_shadow_and_a_restore_brings_both(db, user, fake_redis):
    from app.agents.graph.pipeline.manage_archive import restore_saved

    card, shadow, row, x = _card(db, user, link="db_post_id")
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    card["saved_draft_id"] = str(draft.id)
    ids = (draft.id, shadow.id, row.id)

    state = _click_archive(user, card)

    db.expire_all()
    assert [db.get(Post, i).status for i in ids[:2]] == ["archived", "archived"]
    assert db.get(ScheduledPost, ids[2]).status == "cancelled"
    state["posts"], state["archived_posts"] = state["archived_posts"], []
    asyncio.run(restore_saved(state, [card["id"]]))
    db.expire_all()
    assert [db.get(Post, i).status for i in ids[:2]] == ["draft", "scheduled"]
    assert db.get(ScheduledPost, ids[2]).status == "pending"


def test_the_archive_button_leaves_a_post_that_went_out_as_it_is(db, user, fake_redis):
    card, post, _row, _x = _card(db, user, link="saved_draft_id", post_status="archived", row_status="published")
    post_id = post.id

    state = _click_archive(user, card)

    assert state["posts"] == [] and "cancelled_delivery_ids" not in state["archived_posts"][0]
    db.expire_all()
    assert db.get(Post, post_id).status == "archived"


def test_the_cards_own_remove_keeps_an_unscheduled_draft(client, db, fake_adk, user, as_user, fake_redis):
    card, draft, _row, _x = _card(db, user, link="saved_draft_id", post_status="draft", row_status=None)
    draft_id = draft.id
    sid = _seed(fake_adk, user, card)
    assert client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user).status_code == 200
    db.expire_all()
    assert db.get(Post, draft_id).status == "draft"
