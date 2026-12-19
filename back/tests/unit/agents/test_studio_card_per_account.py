"""A Studio card's accounts placed one at a time.

QA: a card written for X and Bluesky, published on X, read "Published · X" on its
Bluesky tab too and offered no Queue there; a typed Queue for Bluesky was refused
"already published on that account" — its saved draft had gone out (on X) and the
save refused every reuse of it. These hold the fix at its source:

* the placing button's turn carries the version tab's account
  (``SendMessageRequest.connection_ids`` → ``TURN_CONNECTION_IDS_KEY`` →
  ``schedule.button_plan``), so its Queue acts on that account alone;
* a saved draft that went out to OTHER accounts is queued (or offered) on the
  accounts it never reached — the same draft, never a copy
  (``studio_actions.save_draft(reopen_for=…)``); an account it reached is still
  refused (``claims.refusal_for_copy``);
* the session GET names each account already out, going or partly out
  (``placement.sent``, ``board_sent``), and a shadow published on X no longer hides
  the saved draft queued on Bluesky.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.schedule_ops import run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_credit_purchase, make_post, make_publish_task, make_scheduled_post, make_user, make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db

REV = "2026-11-16T08:00:00+00:00"


@pytest.fixture()
def accounts(db, fake_redis, monkeypatch):  # noqa: F811
    """A funded user with two usable accounts (Free includes one: the second a bought slot)."""
    import uuid
    from decimal import Decimal


    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: SimpleNamespace(id="celery-1"))
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    grant_channels(db, user)
    main = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    other = make_x_connection(db, user, platform_user_id="2", platform_username="alt")
    other.created_at = main.created_at + timedelta(seconds=1)
    db.commit()
    return user, main, other


def _state(user, main, other, card: dict) -> dict:
    return {"_turn_message": "x", "_timezone": "UTC", "_user_id": str(user.id),
            "social_connection_id": str(main.id), "social_connection_ids": [str(main.id), str(other.id)],
            "posts": [card]}


def _clicked(state: dict, account) -> dict:
    """The card's version-tab click on ``account`` (its turn carries the account)."""
    from app.agents.shared.constants import TURN_CONNECTION_IDS_KEY

    return {**state, TURN_CONNECTION_IDS_KEY: [str(account.id)]}


def _card(main, other, **extra) -> dict:
    return {"id": "p1", "post": "Hello", "social_connection_id": str(main.id), "updated_at": REV,
            "per_connection_settings": {str(other.id): {"target": True}}, **extra}


def _queue(*account_ids) -> SchedulePlan:
    op = {"action": "schedule_next_slot", "list": "board", "post_id": "p1"}
    if account_ids:
        op["connection_ids"] = [str(i) for i in account_ids]
    return SchedulePlan.model_validate({"operations": [op]})


def _went_out_on(db, user, post, connection):
    """A draft published to one of its accounts: archived, as the worker leaves it."""
    make_publish_task(db, user, post=post, connection=connection, status="success", published_part_count=1)
    post.status = "archived"
    db.commit()


def test_a_placing_click_carries_its_version_tab_account(db, accounts):
    from app.agents.graph.pipeline import schedule as schedule_mod
    from app.agents.shared.constants import TURN_CONNECTION_IDS_KEY, TURN_INTENT_KEY, TURN_POST_IDS_KEY
    from app.schemas.session import SendMessageRequest
    from app.services.sessions.chat import build_turn_state_delta

    user, main, other = accounts
    session = SimpleNamespace(state={"social_connection_id": str(main.id)})

    delta = build_turn_state_delta(db, user, "sid", session, SendMessageRequest(
        message="Queue", intent="queue_post", post_ids=["p1"], connection_ids=[str(other.id)]))
    assert delta[TURN_CONNECTION_IDS_KEY] == [str(other.id)]
    assert schedule_mod.button_plan({TURN_INTENT_KEY: "queue_post", TURN_POST_IDS_KEY: ["p1"],
                                     TURN_CONNECTION_IDS_KEY: [str(other.id)]}) == {"operations": [
        {"action": "schedule_next_slot", "list": "board", "post_id": "p1", "connection_ids": [str(other.id)]},
    ]}

    # Any other turn clears it: a click's accounts never outlive its own turn.
    delta = build_turn_state_delta(db, user, "sid", session, SendMessageRequest(
        message="hi", connection_ids=[str(other.id)]))
    assert delta[TURN_CONNECTION_IDS_KEY] == []


def test_a_saved_draft_out_on_one_account_queues_on_another_on_the_same_draft(db, accounts):
    user, main, other = accounts
    draft = make_post(db, user, social_connection_id=main.id, status="draft", content="Hello")
    _went_out_on(db, user, draft, main)
    before = db.query(Post).count()
    card = _card(main, other, saved_draft_id=str(draft.id), saved_revision=REV)

    results, saved = run_plan(str(user.id), _clicked(_state(user, main, other, card), other), _queue(other.id))

    assert [r["code"] for r in results] == ["queued"], results
    assert results[0]["connection_ids"] == [str(other.id)]
    assert results[0]["post_id"] == str(draft.id)
    assert saved == {"p1": str(draft.id)}
    db.expire_all()
    assert db.query(Post).count() == before
    rows = db.query(ScheduledPost).filter(ScheduledPost.post_id == draft.id).all()
    assert [str(r.social_connection_id) for r in rows] == [str(other.id)]


def test_the_account_it_went_out_on_is_still_refused(db, accounts):
    user, main, other = accounts
    draft = make_post(db, user, social_connection_id=main.id, status="draft", content="Hello")
    _went_out_on(db, user, draft, main)
    card = _card(main, other, saved_draft_id=str(draft.id), saved_revision=REV)

    for plan in (_queue(main.id), _queue()):
        results, saved = run_plan(str(user.id), _clicked(_state(user, main, other, card), main), plan)
        assert [r["code"] for r in results] == ["already_published"], results
        assert saved == {}
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


def test_a_publish_offer_for_the_account_not_reached_uses_the_same_draft(db, accounts):
    user, main, other = accounts
    draft = make_post(db, user, social_connection_id=main.id, status="draft", content="Hello")
    _went_out_on(db, user, draft, main)
    card = _card(main, other, saved_draft_id=str(draft.id), saved_revision=REV)
    plan = SchedulePlan.model_validate({"operations": [
        {"action": "publish_now", "list": "board", "post_id": "p1", "connection_ids": [str(other.id)]},
    ]})
    before = db.query(Post).count()

    results, saved = run_plan(str(user.id), _clicked(_state(user, main, other, card), other), plan)

    assert [r["code"] for r in results] == ["publish_offered"], results
    assert results[0]["connection_ids"] == [str(other.id)]
    assert results[0]["post_id"] == str(draft.id)
    db.expire_all()
    assert db.query(Post).count() == before

    # Its Publish now click dispatches that draft to the account it never reached.
    from app.agents.graph.pipeline.schedule_ops import take_offer
    from app.services import studio_publish

    offer = take_offer(results)
    confirmed = studio_publish.confirm(db, user, offer, offer["offer_id"])
    assert [r.code for r in confirmed] == ["publishing"], confirmed
    assert confirmed[0].connection_ids == [str(other.id)]


def test_the_get_names_each_account_already_out(db, accounts):
    from app.services.sessions.board_view import read_board

    user, main, other = accounts
    draft = make_post(db, user, social_connection_id=main.id, status="draft")
    _went_out_on(db, user, draft, main)
    posts = [{"id": "d", "saved_draft_id": str(draft.id)}]

    placement = read_board({"_user_id": str(user.id), "posts": posts})["placements"]["d"]
    assert placement["state"] == "published" and placement["connection_ids"] == [str(main.id)]
    assert placement["sent"] == {str(main.id): "published"}

    # Queued on the other account since: the card reads that queue, its X tab still "published".
    draft.status = "scheduled"
    make_scheduled_post(db, user, post=draft, connection=other, status="pending",
                        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3))
    db.commit()
    placement = read_board({"_user_id": str(user.id), "posts": posts})["placements"]["d"]
    assert placement["state"] == "scheduled" and placement["connection_ids"] == [str(other.id)]
    assert placement["sent"] == {str(main.id): "published"}


def test_an_offer_settles_only_on_its_own_accounts(db, accounts):
    """On a card published on X, a Publish now offer for Bluesky alone read
    "Published · X" with no preview, price or button — the GET settled it on the
    post's placement whatever accounts the offer was for. It stays live until one of
    ITS accounts is placed or out; an offer for X still reads published."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.schemas.session import ChatMessage, MessageType
    from app.services.sessions.action_cards import attach_action_cards
    from app.services.sessions.board_view import apply_board, read_board

    user, main, other = accounts
    draft = make_post(db, user, social_connection_id=main.id, status="draft")
    _went_out_on(db, user, draft, main)
    stamp = datetime.now(timezone.utc) - timedelta(minutes=5)

    def offers():
        state = {"_user_id": str(user.id), "posts": [{"id": "d", "saved_draft_id": str(draft.id)}],
                 ACTION_CARDS_LOG_KEY: [{"ts": stamp.timestamp(), "cards": [
                     {"kind": "publish_offer", "offer_id": f"o{i}", "post_id": str(draft.id),
                      "session_post_id": "d", "connection_ids": [str(c.id)]}
                     for i, c in enumerate((other, main))
                 ]}]}
        message = ChatMessage(type=MessageType.agent, content="ok", timestamp=stamp + timedelta(seconds=1))
        _posts, messages = apply_board([], attach_action_cards([message], state), read_board(state))
        return messages[0].cards

    for_other, for_main = offers()
    assert for_other.current is None  # Bluesky never reached: its Publish now stays live
    assert for_main.current == "published" and for_main.current_connection_ids == [str(main.id)]

    # Queued on the other account since: its offer reads that queue.
    draft.status = "scheduled"
    at = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0)
    make_scheduled_post(db, user, post=draft, connection=other, status="pending", scheduled_at=at)
    db.commit()
    for_other, for_main = offers()
    assert for_other.current == "scheduled" and for_other.current_connection_ids == [str(other.id)]
    assert for_main.current == "published" and for_main.current_connection_ids == [str(main.id)]


def test_a_shadow_out_on_one_account_no_longer_hides_the_draft_queued_on_another(db, accounts):
    from app.services.sessions.board_view import read_board

    user, main, other = accounts
    shadow = make_post(db, user, social_connection_id=main.id, status="session_shadow")
    make_publish_task(db, user, post=shadow, connection=main, status="success", published_part_count=1)
    draft = make_post(db, user, social_connection_id=main.id, status="scheduled")
    make_scheduled_post(db, user, post=draft, connection=other, status="pending",
                        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3))
    db.commit()
    posts = [{"id": "d", "db_post_id": str(shadow.id), "saved_draft_id": str(draft.id)}]

    placement = read_board({"_user_id": str(user.id), "posts": posts})["placements"]["d"]

    assert placement["state"] == "scheduled" and placement["connection_ids"] == [str(other.id)]
    assert placement["sent"] == {str(main.id): "published"}


def test_sent_accounts_takes_the_strongest_standing():
    from app.services.sessions.board_sent import sent_accounts

    def row(cid, status, parts=0):
        return SimpleNamespace(social_connection_id=cid, status=status, published_part_count=parts)

    tasks = [row("a", "failed", 1), row("a", "pending"), row("b", "failed", 0), row("c", "failed", 2)]
    rows = [row("c", "published"), row("d", "cancelled", 1), row("e", "pending")]

    assert sent_accounts(tasks, rows) == {"a": "publishing", "c": "published", "d": "partial"}


def test_an_offer_to_publish_a_queued_post_stays_live_until_it_goes_out(db, accounts):
    """"publish it now" on a queued post offers its queued delivery; the post being
    scheduled is how it was offered, so the card stays live (it read "Scheduled", no button) and
    settles once that delivery is publishing."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.schemas.session import ChatMessage, MessageType
    from app.services.sessions.action_cards import attach_action_cards
    from app.services.sessions.board_view import apply_board, read_board

    user, main, _other = accounts
    draft = make_post(db, user, social_connection_id=main.id, status="scheduled")
    row = make_scheduled_post(db, user, post=draft, connection=main, status="pending",
                              scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3))
    db.commit()
    stamp = datetime.now(timezone.utc) - timedelta(minutes=1)

    def offer(**extra):
        state = {"_user_id": str(user.id), "posts": [{"id": "d", "saved_draft_id": str(draft.id)}],
                 ACTION_CARDS_LOG_KEY: [{"ts": stamp.timestamp(), "cards": [
                     {"kind": "publish_offer", "offer_id": "o1", "post_id": str(draft.id),
                      "session_post_id": "d", "connection_ids": [str(main.id)], **extra}]}]}
        message = ChatMessage(type=MessageType.agent, content="ok", timestamp=stamp + timedelta(seconds=1))
        _posts, messages = apply_board([], attach_action_cards([message], state), read_board(state))
        return messages[0].cards[0]

    assert offer(scheduled_post_ids=[str(row.id)]).current is None
    assert offer().current == "scheduled"  # an offer of a draft scheduled since still settles

    row.status = "publishing"
    db.commit()
    assert offer(scheduled_post_ids=[str(row.id)]).current == "publishing"


def test_a_drafts_receipt_names_only_the_ticked_accounts():
    """Move to Drafts on a post for X alone, a saved version left on an unticked Threads:
    the receipt names X, never "X, Threads"; a ticked account with its own version stays named."""
    from app.services.studio_actions import _accounts

    x, threads, bluesky = (str(uuid.uuid4()) for _ in range(3))
    post = SimpleNamespace(social_connection_id=x, per_connection_settings={
        threads: {"content_override": "own threads text"},
        bluesky: {"target": True, "content_override": "own bluesky text"},
    })
    assert _accounts(post) == [x, bluesky]
