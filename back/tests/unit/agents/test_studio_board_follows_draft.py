"""A Studio board post follows the draft it was saved as (Studio fix round 1).

QA found a board card outliving its post: Queue on a card whose draft was deleted
saved a NEW post and queued it, Publish now… on a published card made a duplicate,
"Save as draft" left a scheduled post scheduled, and the board, receipts and the
Plan tab kept showing what no longer was. These hold the fixes at their source:

* ``studio_actions.saved_draft`` refuses a draft gone since (deleted, archived,
  published) instead of saving a copy; "Save as draft" unschedules a scheduled one;
* ``schedule_board.settle_board`` moves an archived/deleted draft's board post to
  the session archive and writes each placed post's ``placement``;
* ``board_view.read_board`` (the session GET) drops a gone post, marks a published
  one, settles a receipt whose deliveries were cancelled or moved, and a publish
  offer or "Schedule at" whose post was placed since;
* ``studio_plan.week_plan`` shows a several-account dated draft on each account;
* ``schedule_finalize.reply_uk`` follows the UI locale on a turn the router did not read.

The planner is the seam (``run_plan`` gets the plan a model would return); no model runs.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.agents.graph.pipeline.schedule_board import settle_board
from app.agents.graph.pipeline.schedule_ops import run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

REV = "2026-11-15T08:00:00+00:00"


@pytest.fixture()
def chat(db, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    return user, connection


def _at(minutes: int) -> datetime:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).replace(second=0, microsecond=0)


def _state(user, connection, posts) -> dict:
    return {"_turn_message": "x", "_timezone": "UTC", "_user_id": str(user.id),
            "social_connection_id": str(connection.id), "posts": posts}


def _board(connection, saved_id=None) -> dict:
    post = {"id": "p1", "post": "A post about tea", "parts": ["A post about tea"],
            "social_connection_id": str(connection.id), "updated_at": REV}
    if saved_id:
        post.update(saved_draft_id=str(saved_id), saved_revision=REV)
    return post


def _plan(action: str) -> SchedulePlan:
    return SchedulePlan.model_validate({"operations": [{"action": action, "list": "board", "post_id": "p1"}]})


# --------------------------------------------------------------------------- #
# A card never recreates its post
# --------------------------------------------------------------------------- #
@pytest.mark.db
@pytest.mark.parametrize(("status", "delete", "code", "action"), [
    ("draft", True, "post_deleted", "schedule_next_slot"),
    ("archived", False, "post_archived", "save_draft"),
    ("published", False, "already_published", "schedule_next_slot"),
    ("published", False, "already_published", "publish_now"),
    ("published", False, "already_published", "save_draft"),
])
def test_a_card_whose_draft_is_gone_is_refused_never_saved_again(db, chat, status, delete, code, action):
    user, connection = chat
    draft = make_post(db, user, social_connection_id=connection.id, status=status, content="A post about tea")
    db.commit()
    saved_id = draft.id
    if delete:
        db.delete(draft)
        db.commit()
    before = db.query(Post).count()

    results, saved = run_plan(str(user.id), _state(user, connection, [_board(connection, saved_id)]), _plan(action))

    assert [r["code"] for r in results] == [code], results
    assert saved == {}
    db.expire_all()
    assert db.query(Post).count() == before
    assert db.query(ScheduledPost).count() == 0


@pytest.mark.db
def test_a_scheduled_post_that_went_out_reads_already_published(db, chat):
    """A scheduled post that published is archived by the reconcile: still "published"."""
    user, connection = chat
    draft = make_post(db, user, social_connection_id=connection.id, status="archived")
    make_scheduled_post(db, user, draft, connection, scheduled_at=_at(-60), status="published")
    db.commit()

    results, _ = run_plan(str(user.id), _state(user, connection, [_board(connection, draft.id)]),
                          _plan("schedule_next_slot"))

    assert [r["code"] for r in results] == ["already_published"]


@pytest.mark.db
def test_save_as_draft_on_a_scheduled_post_cancels_its_delivery(db, chat):
    from app.agents.graph.schedule_finalize import result_line

    user, connection = chat
    draft = make_post(db, user, social_connection_id=connection.id, status="scheduled", content="A post about tea")
    row_id = make_scheduled_post(db, user, draft, connection, scheduled_at=_at(240)).id
    db.commit()

    results, _ = run_plan(str(user.id), _state(user, connection, [_board(connection, draft.id)]),
                          _plan("save_draft"))

    assert [r["code"] for r in results] == ["draft_saved"], results
    assert results[0]["params"]["unscheduled"] == 1
    db.expire_all()
    assert db.get(Post, draft.id).status == "draft"
    assert db.query(ScheduledPost).filter(
        ScheduledPost.id == row_id, ScheduledPost.status.in_(("pending", "reminded")),
    ).count() == 0
    assert "cancelled" in result_line({}, results[0], False)


# --------------------------------------------------------------------------- #
# The board follows the turn's results
# --------------------------------------------------------------------------- #
def test_an_archived_draft_takes_its_board_post_to_the_session_archive():
    state = {"posts": [{"id": "p1", "saved_draft_id": "d1", "saved_revision": REV},
                       {"id": "p2"}], "selected_post_id": "p1"}

    settle_board(state, [{"op": "delete", "ok": True, "code": "archived", "post_id": "d1",
                          "session_post_id": "p1", "params": {"cancelled": [
                              {"connection_id": "x", "at": REV, "scheduled_post_id": "sp1"}]}}])

    assert [p["id"] for p in state["posts"]] == ["p2"]
    archived = state["archived_posts"][0]
    assert archived["id"] == "p1" and archived["archived_at"]
    # Still its draft (archived): a restore takes the draft back and re-arms what it cancelled.
    assert archived["saved_draft_id"] == "d1" and "placement" not in archived
    assert archived["cancelled_delivery_ids"] == ["sp1"]
    assert state["selected_post_id"] is None


def test_a_queued_post_carries_its_placement():
    state = {"posts": [{"id": "p1"}]}

    settle_board(state, [{"op": "schedule_next_slot", "ok": True, "code": "queued", "post_id": "d1",
                          "session_post_id": "p1", "at": "2026-11-20T09:30:00+00:00",
                          "connection_ids": ["c1", "c2"]}])

    assert state["posts"][0]["placement"] == {
        "state": "queued", "at": "2026-11-20T09:30:00+00:00", "connection_ids": ["c1", "c2"], "post_id": "d1",
    }

    settle_board(state, [{"op": "publish_now", "ok": True, "code": "publishing", "post_id": "d1",
                          "session_post_id": "p1", "connection_ids": ["c1"]}])
    assert state["posts"][0]["placement"]["state"] == "publishing"


# --------------------------------------------------------------------------- #
# The session GET reads where they stand now
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_the_get_drops_a_gone_draft_and_marks_a_published_one(db, chat):
    from app.services.sessions.board_view import GONE, read_board

    user, connection = chat
    published = make_post(db, user, social_connection_id=connection.id, status="archived")
    make_scheduled_post(db, user, published, connection, scheduled_at=_at(-30), status="published")
    archived = make_post(db, user, social_connection_id=connection.id, status="archived")
    queued = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    make_scheduled_post(db, user, queued, connection, scheduled_at=_at(300))
    db.commit()
    posts = [
        {"id": "pub", "saved_draft_id": str(published.id)},
        {"id": "arc", "saved_draft_id": str(archived.id)},
        {"id": "del", "saved_draft_id": "00000000-0000-0000-0000-000000000001"},
        {"id": "q", "saved_draft_id": str(queued.id)},
    ]

    board = read_board({"_user_id": str(user.id), "posts": posts})

    placements = board["placements"]
    assert placements["arc"] == GONE and placements["del"] == GONE
    assert placements["pub"]["state"] == "published"
    assert placements["q"]["state"] == "scheduled"
    assert datetime.fromisoformat(placements["q"]["at"]) == _at(300)


@pytest.mark.db
def test_a_publish_now_whose_worker_already_answered_reads_published(db, chat):
    """The receipts poll the worker's Redis result; the row and the batch settle a
    moment later. The card reads the same result, not Publishing until then."""
    from app.models.publish_task import PublishTask
    from app.services.sessions.board_view import read_board
    from app.services.task_redis import set_publish_result

    user, connection = chat
    post = make_post(db, user, social_connection_id=connection.id, status="draft")
    db.add(PublishTask(user_id=user.id, post_id=post.id, platform="x", social_connection_id=connection.id,
                       status="publishing", celery_task_id="celery-1"))
    db.commit()
    state = {"_user_id": str(user.id), "posts": [{"id": "p", "saved_draft_id": str(post.id)}]}
    assert read_board(state)["placements"]["p"]["state"] == "publishing"

    set_publish_result("celery-1", {"status": "success", "platform": "x"})
    placement = read_board(state)["placements"]["p"]
    assert placement["state"] == "published" and placement["connection_ids"] == [str(connection.id)]


@pytest.mark.db
def test_a_receipt_reads_cancelled_or_moved_once_its_delivery_changed(db, chat):
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.schemas.session import ChatMessage, MessageType
    from app.services.sessions.action_cards import attach_action_cards
    from app.services.sessions.board_view import apply_board, read_board

    user, connection = chat
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    gone = make_scheduled_post(db, user, post, connection, scheduled_at=_at(120), status="cancelled")
    moved_to = _at(600)  # once: two calls a minute apart are two times
    moved = make_scheduled_post(db, user, post, connection, scheduled_at=moved_to)
    db.commit()
    stamp = datetime.now(timezone.utc) - timedelta(minutes=5)
    state = {"_user_id": str(user.id), "posts": [], ACTION_CARDS_LOG_KEY: [{"ts": stamp.timestamp(), "cards": [
        {"kind": "receipt", "action": "queued", "scheduled_post_ids": [str(gone.id)], "at": _at(120).isoformat()},
        {"kind": "receipt", "action": "scheduled", "scheduled_post_ids": [str(moved.id)], "at": _at(240).isoformat()},
        # The web's and the chat's cancel delete the row.
        {"kind": "receipt", "action": "queued", "scheduled_post_ids": [str(uuid4())], "at": _at(120).isoformat()},
    ]}]}
    message = ChatMessage(type=MessageType.agent, content="done", timestamp=stamp + timedelta(seconds=1))

    _posts, messages = apply_board([], attach_action_cards([message], state), read_board(state))

    cards = messages[0].cards
    assert cards[0].current == "cancelled"
    assert cards[1].current == "moved" and cards[1].current_at == moved_to
    assert cards[1].standing_ids == []  # moved away from its time: nothing of it stands
    assert cards[2].current == "cancelled"


@pytest.mark.db
def test_an_offer_or_schedule_at_on_a_post_placed_since_reads_settled(db, chat):
    """After a reload the newest reply's publish offer came back live on a post
    already scheduled (its Schedule at used) or published; a pace refusal's
    Schedule at too. The GET reads the post's real placement onto the card."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.models.publish_task import PublishTask
    from app.schemas.session import ChatMessage, MessageType
    from app.services.sessions.action_cards import attach_action_cards
    from app.services.sessions.board_view import apply_board, read_board

    user, connection = chat
    scheduled = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    make_scheduled_post(db, user, scheduled, connection, scheduled_at=_at(10))
    published = make_post(db, user, social_connection_id=connection.id, status="draft")
    db.add(PublishTask(user_id=user.id, post_id=published.id, platform="x",
                       social_connection_id=connection.id, status="success"))
    calendar = make_post(db, user, social_connection_id=connection.id, status="scheduled")  # off the board
    make_scheduled_post(db, user, calendar, connection, scheduled_at=_at(20))
    still = make_post(db, user, social_connection_id=connection.id, status="draft")
    db.commit()
    cid = str(connection.id)
    stamp = datetime.now(timezone.utc) - timedelta(minutes=5)
    state = {"_user_id": str(user.id), "posts": [
        {"id": "s", "saved_draft_id": str(scheduled.id)},
        {"id": "p", "saved_draft_id": str(published.id)},
        {"id": "d", "saved_draft_id": str(still.id)},
    ], ACTION_CARDS_LOG_KEY: [{"ts": stamp.timestamp(), "cards": [
        {"kind": "publish_offer", "offer_id": "o1", "post_id": str(scheduled.id), "session_post_id": "s",
         "connection_ids": [cid], "next_allowed_at": _at(10).isoformat()},
        {"kind": "publish_offer", "offer_id": "o2", "post_id": str(published.id), "session_post_id": "p",
         "connection_ids": [cid]},
        {"kind": "failure", "action": "schedule", "code": "posting_too_often", "post_id": str(calendar.id),
         "connection_ids": [cid], "next_allowed_at": _at(20).isoformat()},
        {"kind": "publish_offer", "offer_id": "o3", "post_id": str(still.id), "session_post_id": "d",
         "connection_ids": [cid]},
    ]}]}
    message = ChatMessage(type=MessageType.agent, content="done", timestamp=stamp + timedelta(seconds=1))

    _posts, messages = apply_board([], attach_action_cards([message], state), read_board(state))

    offer_scheduled, offer_published, refusal, offer_live = messages[0].cards
    assert offer_scheduled.current == "scheduled" and offer_scheduled.current_at == _at(10)
    assert offer_scheduled.current_connection_ids == [cid]
    assert offer_published.current == "published"
    assert refusal.current == "scheduled" and refusal.current_at == _at(20)
    assert offer_live.current is None  # still a draft: its Publish now stays live


@pytest.mark.db
def test_a_partial_move_shows_each_accounts_time_and_cancel_takes_back_only_what_stands(db, chat):
    """One account of a three-account receipt moved by a later action: the old
    receipt names each account's real time, and its Cancel takes back the two still
    at its time — the moved one is the later receipt's; the card says the same."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.schemas.session import ChatMessage, MessageType, SessionPost
    from app.services.sessions.action_cards import attach_action_cards
    from app.services.sessions.board_view import apply_board, read_board
    from tests.factories import make_bluesky_connection

    user, connection = chat
    other = make_bluesky_connection(db, user)
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    stays = make_scheduled_post(db, user, post, connection, scheduled_at=_at(120))
    moved = make_scheduled_post(db, user, post, other, scheduled_at=_at(600))
    db.commit()
    stamp = datetime.now(timezone.utc) - timedelta(minutes=5)
    state = {
        "_user_id": str(user.id),
        "posts": [{"id": "p1", "post": "x", "saved_draft_id": str(post.id)}],
        ACTION_CARDS_LOG_KEY: [{"ts": stamp.timestamp(), "cards": [
            {"kind": "receipt", "action": "queued", "scheduled_post_ids": [str(stays.id), str(moved.id)],
             "connection_ids": [str(connection.id), str(other.id)], "at": _at(120).isoformat()},
            {"kind": "receipt", "action": "moved", "scheduled_post_ids": [str(moved.id)], "at": _at(600).isoformat()},
        ]}],
    }
    message = ChatMessage(type=MessageType.agent, content="done", timestamp=stamp + timedelta(seconds=1))
    board = read_board(state)
    card = SessionPost(id="p1", post="x", is_thread=False, created_at=stamp, updated_at=stamp)

    posts, messages = apply_board([card], attach_action_cards([message], state), board)

    old, later = messages[0].cards
    assert old.current is None and old.standing_ids == [str(stays.id)]
    assert [(t.connection_id, t.at) for t in old.current_times] == [
        (str(connection.id), _at(120)), (str(other.id), _at(600)),
    ]
    assert later.current is None and later.standing_ids == [str(moved.id)]
    assert [(t.connection_id, t.at) for t in posts[0].placement.times] == [
        (str(connection.id), _at(120)), (str(other.id), _at(600)),
    ]

    # The old receipt's Cancel took back what stood: it reads cancelled, for that account only.
    stays.status = "cancelled"
    db.commit()
    _posts, messages = apply_board([card], attach_action_cards([message], state), read_board(state))
    old, later = messages[0].cards
    assert old.current == "cancelled" and old.standing_ids == []
    assert old.current_connection_ids == [str(connection.id)]
    assert later.current is None and later.standing_ids == [str(moved.id)]


def test_a_queued_card_keeps_saying_queued_while_its_slot_holds():
    from app.schemas.session import SessionPost, SessionPostPlacement
    from app.services.sessions.board_view import apply_board

    at = _at(60).isoformat()
    now = datetime.now(timezone.utc)
    post = SessionPost(
        id="b1", post="Hi", created_at=now, updated_at=now,
        placement=SessionPostPlacement(state="queued", at=at, post_id="d1"),
    )
    board = {"placements": {"b1": {"state": "scheduled", "at": at, "connection_ids": [], "post_id": "d1"}}}

    posts, _ = apply_board([post], [], board)

    assert posts[0].placement.state == "queued"


@pytest.mark.db
def test_a_time_picked_in_the_modal_reads_scheduled_over_a_stale_queued(db, chat):
    """The card was queued by a chat action (state placement ``queued`` at the slot),
    then Edit & Schedule moved its deliveries to a picked time without touching that
    state: the card reads Scheduled at the picked time from the deliveries; a Queue
    after that (state written at the deliveries' time) reads Queued again — both on
    every GET, so after a reload too."""
    from app.schemas.session import SessionPost
    from app.services.sessions.board_view import apply_board, read_board, state_placements

    user, connection = chat
    draft = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    picked = _at(900)
    make_scheduled_post(db, user, draft, connection, scheduled_at=picked)
    db.commit()
    slot = _at(60)
    stamp = datetime.now(timezone.utc)

    def card_after(stored_at):
        state = {"_user_id": str(user.id), "posts": [{
            "id": "p1", "post": "x", "saved_draft_id": str(draft.id),
            "placement": {"state": "queued", "at": stored_at.isoformat(),
                          "connection_ids": [str(connection.id)], "post_id": str(draft.id)},
        }]}
        card = SessionPost(id="p1", post="x", is_thread=False, created_at=stamp, updated_at=stamp)
        posts = state_placements([card], state)
        posts, _ = apply_board(posts, [], read_board(state))
        return posts[0].placement

    moved = card_after(slot)
    assert moved.state == "scheduled" and moved.at == picked

    queued = card_after(picked)
    assert queued.state == "queued" and queued.at == picked


# --------------------------------------------------------------------------- #
# Plan tab · reply language
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_a_dated_draft_for_three_accounts_sits_on_each_of_their_rows(db, chat):
    from app.services.studio_plan import week_plan
    from tests.factories import make_bluesky_connection, make_threads_connection

    user, x = chat
    bsky = make_bluesky_connection(db, user)
    threads = make_threads_connection(db, user)
    at = _at(24 * 60).replace(minute=0)
    make_post(db, user, social_connection_id=x.id, event_date=at, content="One for all",
              per_connection_settings={str(bsky.id): {"target": True}, str(threads.id): {"target": True}})
    db.commit()

    items = week_plan(db, user, [x.id, bsky.id, threads.id], at - timedelta(hours=12), days=2)

    drafts = [i for i in items if i["kind"] == "draft"]
    assert sorted(i["connection_id"] for i in drafts) == sorted(str(c.id) for c in (x, bsky, threads))
    assert len({i["id"] for i in drafts}) == 3
    taken = {(i["connection_id"], i["at"]) for i in drafts}
    assert not [i for i in items if i["kind"] == "slot" and (i["connection_id"], i["at"]) in taken]


def test_a_button_turn_follows_the_ui_locale_and_typed_words_win():
    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY
    from app.agents.graph.schedule_finalize import reply_uk
    from app.agents.shared.constants import UI_LOCALE_KEY

    assert reply_uk({UI_LOCALE_KEY: "uk", TURN_LANGUAGE_KEY: ""}) is True
    assert reply_uk({UI_LOCALE_KEY: "uk", TURN_LANGUAGE_KEY: "English", REPLY_LANGUAGE_KEY: "English"}) is False
    assert reply_uk({UI_LOCALE_KEY: "en", REPLY_LANGUAGE_KEY: "Ukrainian"}) is True
    assert reply_uk({UI_LOCALE_KEY: "en"}) is False


@pytest.mark.db
def test_a_turn_numbers_the_board_without_a_card_whose_draft_is_gone(db, chat):
    """Card A's draft was deleted outside Studio. The GET hides A; the turn takes
    it off the board too (and its selection), so "queue post 1" means B — the post the
    user sees first — never the deleted A."""
    from app.agents.graph.pipeline.schedule_ops import resolve_target
    from app.services.sessions.board_view import drop_board_posts, gone_post_ids

    user, connection = chat
    kept = make_post(db, user, social_connection_id=connection.id, status="draft")
    db.commit()
    state = _state(user, connection, [
        {**_board(connection, "00000000-0000-0000-0000-000000000001"), "id": "A"},
        {**_board(connection, kept.id), "id": "B"},
        {"id": "C", "post": "never saved"},
    ])
    state["selected_post_id"] = "A"

    gone = gone_post_ids(state)
    assert gone == ["A"]
    drop_board_posts(state, gone)

    assert [p["id"] for p in state["posts"]] == ["B", "C"]
    assert state["selected_post_id"] is None
    op = SchedulePlan.model_validate({"operations": [{"action": "schedule_next_slot", "position": 1}]}).operations[0]
    assert resolve_target(state, op)[1]["id"] == "B"


def test_a_board_without_saved_cards_reads_nothing(monkeypatch):
    from app.services.sessions import board_view

    monkeypatch.setattr(board_view, "read_board", lambda _s: (_ for _ in ()).throw(AssertionError("read")))
    assert board_view.gone_post_ids({"_user_id": str(uuid4()), "posts": [{"id": "p1"}]}) == []


@pytest.mark.db
@pytest.mark.parametrize("how", ["status", "delete"])
def test_a_receipt_cancelled_on_one_account_names_it_and_keeps_the_other_queued(db, chat, how):
    """"Cancel it only on X" after "Scheduled · X, Bluesky": the old receipt reads
    Bluesky still scheduled (its Cancel takes back Bluesky only) and X cancelled —
    never both accounts listed as scheduled with a Cancel (R-receipt)."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.schemas.session import ChatMessage, MessageType, SessionPost
    from app.services.sessions.action_cards import attach_action_cards
    from app.services.sessions.board_view import apply_board, read_board
    from tests.factories import make_bluesky_connection

    user, connection = chat
    bsky = make_bluesky_connection(db, user)
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    x_row = make_scheduled_post(db, user, post, connection, scheduled_at=_at(120))
    bsky_row = make_scheduled_post(db, user, post, bsky, scheduled_at=_at(120))
    db.commit()
    stamp = datetime.now(timezone.utc) - timedelta(minutes=5)
    state = {"_user_id": str(user.id), "posts": [{"id": "p1", "post": "x", "saved_draft_id": str(post.id)}],
             ACTION_CARDS_LOG_KEY: [{"ts": stamp.timestamp(), "cards": [
                 {"kind": "receipt", "action": "scheduled", "scheduled_post_ids": [str(x_row.id), str(bsky_row.id)],
                  "connection_ids": [str(connection.id), str(bsky.id)], "at": _at(120).isoformat()},
             ]}]}
    message = ChatMessage(type=MessageType.agent, content="done", timestamp=stamp + timedelta(seconds=1))
    card = SessionPost(id="p1", post="x", is_thread=False, created_at=stamp, updated_at=stamp)

    _posts, messages = apply_board([card], attach_action_cards([message], state), read_board(state))
    assert messages[0].cards[0].settled_accounts == []
    assert messages[0].cards[0].current_connection_ids is None

    if how == "delete":
        db.delete(x_row)
    else:
        x_row.status = "cancelled"
    db.commit()
    _posts, messages = apply_board([card], attach_action_cards([message], state), read_board(state))
    receipt = messages[0].cards[0]
    assert receipt.current is None
    assert receipt.standing_ids == [str(bsky_row.id)]
    assert receipt.current_connection_ids == [str(bsky.id)]
    assert [(o.connection_id, o.status) for o in receipt.settled_accounts] == [(str(connection.id), "cancelled")]


def test_a_queue_at_each_accounts_own_slot_names_each_time_and_cancels_both(db, chat):
    """A Queue gives X and Bluesky different next free slots: the reply and the
    receipt name each account's own time (never the first account's for both), and
    the receipt's Cancel takes back both — neither was moved by another action."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
    from app.agents.graph.schedule_finalize import _when, build_cards, result_line
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.schemas.session import ChatMessage, MessageType, SessionPost
    from app.services.sessions.action_cards import attach_action_cards
    from app.services.sessions.board_view import apply_board, read_board
    from app.services.studio_actions import ActionResult
    from tests.factories import make_bluesky_connection

    user, connection = chat
    bsky = make_bluesky_connection(db, user)
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    x_at, bsky_at = _at(24 * 60 + 9 * 60), _at(24 * 60 + 13 * 60)
    x_row = make_scheduled_post(db, user, post, connection, scheduled_at=x_at)
    bsky_row = make_scheduled_post(db, user, post, bsky, scheduled_at=bsky_at)
    db.commit()
    times = [{"connection_id": str(connection.id), "at": x_at.isoformat()},
             {"connection_id": str(bsky.id), "at": bsky_at.isoformat()}]
    result = ActionResult(
        op="schedule_next_slot", ok=True, code="queued", post_id=str(post.id),
        scheduled_post_ids=[str(x_row.id), str(bsky_row.id)], connection_ids=[str(connection.id), str(bsky.id)],
        at=x_at.isoformat(), params={"times": times},
    ).as_dict()
    names = {SCHEDULE_ACCOUNTS_KEY: {str(connection.id): "x", str(bsky.id): "bluesky"}, "_timezone": "UTC"}

    line = result_line(names, result, False)
    when = {cid: _when(names, at.isoformat(), False) for cid, at in ((connection.id, x_at), (bsky.id, bsky_at))}
    assert line == f"Queued: X {when[connection.id]}; Bluesky {when[bsky.id]} — each account's next free slot."
    assert x_at.hour != bsky_at.hour
    assert result_line(names, result, True).startswith("У черзі: X ")

    cards = build_cards({}, [result])
    assert cards[0]["current_times"] == times
    stamp = datetime.now(timezone.utc) - timedelta(minutes=5)
    state = {"_user_id": str(user.id), "posts": [{"id": "p1", "post": "x", "saved_draft_id": str(post.id)}],
             ACTION_CARDS_LOG_KEY: [{"ts": stamp.timestamp(), "cards": cards}]}
    message = ChatMessage(type=MessageType.agent, content="done", timestamp=stamp + timedelta(seconds=1))
    card = SessionPost(id="p1", post="x", is_thread=False, created_at=stamp, updated_at=stamp)
    _posts, messages = apply_board([card], attach_action_cards([message], state), read_board(state))
    receipt = messages[0].cards[0]
    assert receipt.current is None
    assert receipt.standing_ids == [str(x_row.id), str(bsky_row.id)]
    assert [(t.connection_id, t.at) for t in receipt.current_times] == [
        (str(connection.id), x_at), (str(bsky.id), bsky_at),
    ]


@pytest.mark.db
def test_schedule_gives_each_accounts_time_only_when_they_differ(db, chat, monkeypatch):
    from app.services import studio_actions
    from tests.factories import make_bluesky_connection

    user, connection = chat
    bsky = make_bluesky_connection(db, user)
    post = make_post(db, user, social_connection_id=connection.id, status="draft")
    db.commit()
    x_at, bsky_at = _at(600), _at(840)

    def fake(_db, _principal, _user, items, _key, solo):
        at = {str(connection.id): x_at, str(bsky.id): bsky_at}
        return [{"ok": True, "scheduled_post_id": str(uuid4()), "status": "pending",
                 "scheduled_at": at[str(i["connection_id"])].isoformat()} for i in items]

    monkeypatch.setattr("app.mcp.bulk_delivery_ops._schedule", fake)
    from app.services.publish.queue import NEXT_SLOT

    [result] = studio_actions.schedule(db, user, post, [connection.id, bsky.id], NEXT_SLOT)
    assert result.params["times"] == [
        {"connection_id": str(connection.id), "at": x_at.isoformat()},
        {"connection_id": str(bsky.id), "at": bsky_at.isoformat()},
    ]
    [single] = studio_actions.schedule(db, user, post, [connection.id], NEXT_SLOT)
    assert "times" not in single.params
