"""An undo that queues an account again puts its new delivery on the receipts that named the old one.

X + Threads queued ("Queued post 1" receipt), "remove Threads" (its delivery cancelled: the row gone or
``cancelled``), then
Undo — typed or the setup card's — queues Threads again as a new row. The old receipt read "Cancelled on Threads"
and its Cancel took back X alone, leaving Threads to publish. Now the re-queue's new id takes the cancelled
one's place on each receipt that held it (``setup_restore.rebind_receipts``): the receipt reads Threads as queued
and its Cancel (``standing_ids``) covers both. A receipt that never held that delivery keeps its own ids.

qa round 1: a delivery moved in the Calendar before the removal is not this receipt's to cancel
(``board_view``): re-queued at its moved time it still reads moved — the whole post moved reads "Moved" with
no Cancel, only Threads moved leaves the Cancel on X alone — never a stored time that pulls it back in.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest

from app.agents.graph.pipeline.manage_undo import run_undo
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.schemas.session import ActionCard
from app.services.sessions.board_view import _current, read_board
from tests.factories import make_credit_purchase, make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.connections import make_threads_connection
from tests.unit.agents.test_setup_undo import LATER, _card, _queued, _receipt_turn, _state, _turn


@pytest.fixture()
def user(db):
    u = make_user(db)
    make_credit_purchase(db, u, credits=100)  # the re-queue passes the publish gates as a real queue does
    u.is_admin = True  # no plan cap on a second account
    db.commit()
    return u


REMOVE_THREADS = {"action": "set_accounts", "accounts_mode": "remove", "list": "board", "position": 1}


def _receipt(draft, rows, conns, at=LATER, **extra) -> dict:
    return {"kind": "receipt", "action": "queued", "post_id": str(draft.id), "session_post_id": "p1",
            "scheduled_post_ids": [str(r.id) for r in rows], "connection_ids": [str(c.id) for c in conns],
            "at": at.isoformat(), "status": "scheduled", **extra}


MOVED = LATER + timedelta(days=1, hours=4)


def _setup(db, user, moved=None):
    """Post 1 queued on X and Threads, its queue receipt logged, beside an older receipt of another Threads
    delivery of the same post (a different action, cancelled since) and a receipt of another post.
    ``moved``: ``"post"`` — both deliveries moved in the Calendar since; ``"threads"`` — only Threads'."""
    x, threads = make_x_connection(db, user), make_threads_connection(db, user, platform_username="me_th")
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id,
                      per_connection_settings={str(threads.id): {"target": True}})
    other = make_post(db, user, content="other", status="scheduled", social_connection_id=x.id)
    x_row = make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=LATER)
    th_row = make_scheduled_post(db, user, draft, threads, status="pending", scheduled_at=LATER)
    other_row = make_scheduled_post(db, user, other, x, status="pending", scheduled_at=LATER)
    for row in {"post": (x_row, th_row), "threads": (th_row,)}.get(moved, ()):
        row.scheduled_at = MOVED
    db.commit()
    older = {**_receipt(draft, [], [threads]), "scheduled_post_ids": [str(uuid.uuid4())]}
    unrelated = _receipt(other, [other_row], [x], session_post_id="p9")
    queued = _receipt(draft, [x_row, th_row], [x, threads])
    state = _state(x, _card(x, threads, draft=draft), x, threads,
                   **{ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": [older, unrelated]}, {"ts": 2.0, "cards": [queued]}]},
                   _user_id=str(user.id))
    return x, threads, draft, (x_row, th_row), state, (older, unrelated)


def _now(state, card: dict) -> dict:
    state = {**state, "_user_id": state["_user_id"]}
    return _current(ActionCard.model_validate(card), read_board(state)["deliveries"])


def _queue_receipt(state) -> dict:
    return state[ACTION_CARDS_LOG_KEY][1]["cards"][0]


def _assert_rebound(db, state, draft, x_row, th_row, threads, untouched) -> None:
    db.expire_all()
    [again] = _queued(db, draft, threads)
    assert again.id != th_row.id
    receipt = _queue_receipt(state)
    assert receipt["scheduled_post_ids"] == [str(x_row.id), str(again.id)]
    now = _now(state, receipt)
    assert now.get("current") is None and not now.get("settled_accounts"), now  # no "Cancelled on Threads"
    assert sorted(now["standing_ids"]) == sorted([str(x_row.id), str(again.id)])  # its Cancel takes both
    assert state[ACTION_CARDS_LOG_KEY][0]["cards"] == list(untouched)  # an older / another post's receipt as was


@pytest.mark.db
def test_typed_undo_puts_the_requeued_delivery_on_the_old_receipt(db, user):
    x, threads, draft, (x_row, th_row), state, untouched = _setup(db, user)
    _turn(user, state, {**REMOVE_THREADS, "connection_ids": [str(threads.id)]})
    db.expire_all()
    assert not _queued(db, draft, threads)
    assert _now(state, _queue_receipt(state))["settled_accounts"][0].status == "cancelled"  # the bug's line, before

    result = asyncio.run(run_undo(state))

    assert result["success"], result
    _assert_rebound(db, state, draft, x_row, th_row, threads, untouched)


@pytest.mark.db
def test_the_setup_cards_undo_puts_the_requeued_delivery_on_the_old_receipt(db, user):
    from app.services.sessions.setup_card_undo import undo_setup_card

    x, threads, draft, (x_row, th_row), state, untouched = _setup(db, user)
    offer = _receipt_turn(user, state, {**REMOVE_THREADS, "connection_ids": [str(threads.id)]})

    delta = asyncio.run(undo_setup_card(state, str(user.id), offer))

    state.update(delta)
    _assert_rebound(db, state, draft, x_row, th_row, threads, untouched)
    [setup_card] = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert setup_card["undone"] is True  # the card's own mark kept beside the rebinding


def test_a_requeue_at_its_next_slot_gives_that_account_its_new_time():
    """The old time had passed: the new delivery is at the next slot. The receipt keeps each account's time
    apart, so that delivery reads standing and its Cancel takes it back (never "moved" by another action)."""
    from app.agents.graph.pipeline.setup_restore import rebind_receipts

    at = LATER.isoformat()
    slot = (LATER + timedelta(hours=3)).isoformat()
    card = {"kind": "receipt", "action": "queued", "post_id": "d1", "at": at,
            "scheduled_post_ids": ["x-old", "th-old"], "connection_ids": ["x1", "th1"]}
    cancel = {"kind": "receipt", "action": "cancelled", "scheduled_post_ids": ["th-old"], "connection_ids": ["th1"]}
    state = {ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": [card, cancel]}]}

    rebind_receipts(state, [{"connection_id": "th1", "at": slot, "slot": True,
                             "scheduled_post_id": "th-new", "was": "th-old", "was_at": at}])

    rebound, kept = state[ACTION_CARDS_LOG_KEY][0]["cards"]
    assert rebound["scheduled_post_ids"] == ["x-old", "th-new"]
    assert rebound["current_times"] == [{"connection_id": "x1", "at": at}, {"connection_id": "th1", "at": slot}]
    assert kept == cancel  # a cancel's own receipt is no queued one: left as it is

    # a re-queue with no old id (queued again by hand, or a record from before) rebinds nothing
    before = [dict(e) for e in state[ACTION_CARDS_LOG_KEY]]
    rebind_receipts(state, [{"connection_id": "x1", "at": at, "slot": False}])
    assert state[ACTION_CARDS_LOG_KEY] == before


def test_a_moved_delivery_requeued_keeps_the_receipts_own_times():
    """The cancelled delivery had been moved off the receipt's time: its id is swapped, no time is stored."""
    from app.agents.graph.pipeline.setup_restore import rebind_receipts

    at, moved = LATER.isoformat(), MOVED.isoformat()
    card = {"kind": "receipt", "action": "queued", "post_id": "d1", "at": at,
            "scheduled_post_ids": ["x-old", "th-old"], "connection_ids": ["x1", "th1"]}
    state = {ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": [card]}]}

    rebind_receipts(state, [{"connection_id": "th1", "at": moved, "slot": False,
                             "scheduled_post_id": "th-new", "was": "th-old", "was_at": moved}])

    [rebound] = state[ACTION_CARDS_LOG_KEY][0]["cards"]
    assert rebound == {**card, "scheduled_post_ids": ["x-old", "th-new"]}


def _undo(path, user, state, threads):
    """Threads taken off post 1, then undone by ``path``: the setup card's Undo or a typed "undo"."""
    from app.services.sessions.setup_card_undo import undo_setup_card

    if path == "card":
        offer = _receipt_turn(user, state, {**REMOVE_THREADS, "connection_ids": [str(threads.id)]})
        state.update(asyncio.run(undo_setup_card(state, str(user.id), offer)))
    else:
        _turn(user, state, {**REMOVE_THREADS, "connection_ids": [str(threads.id)]})
        assert asyncio.run(run_undo(state))["success"]


@pytest.mark.db
@pytest.mark.parametrize("path", ["card", "typed"])
def test_the_whole_post_moved_in_the_calendar_still_reads_moved_after_the_undo(db, user, path):
    """qa round 1: queue → move the post in the Calendar → remove Threads → Undo. The receipt read "Moved",
    no Cancel; after the undo it still does — never "Cancelled · X … · Threads …" with X left queued."""
    x, threads, draft, (x_row, th_row), state, untouched = _setup(db, user, moved="post")
    assert _now(state, _queue_receipt(state))["current"] == "moved"

    _undo(path, user, state, threads)

    db.expire_all()
    [again] = _queued(db, draft, threads)
    assert again.scheduled_at.replace(tzinfo=LATER.tzinfo) == MOVED  # at its moved time
    receipt = _queue_receipt(state)
    assert receipt["scheduled_post_ids"] == [str(x_row.id), str(again.id)] and "current_times" not in receipt
    now = _now(state, receipt)
    assert (now["current"], now["standing_ids"]) == ("moved", []), now
    assert state[ACTION_CARDS_LOG_KEY][0]["cards"] == list(untouched)


@pytest.mark.db
@pytest.mark.parametrize("path", ["card", "typed"])
def test_threads_moved_in_the_calendar_stays_out_of_the_receipts_cancel_after_the_undo(db, user, path):
    """qa round 1: only Threads moved: the receipt's Cancel covered X alone; after the undo it still does."""
    x, threads, draft, (x_row, th_row), state, _untouched = _setup(db, user, moved="threads")
    assert _now(state, _queue_receipt(state))["standing_ids"] == [str(x_row.id)]

    _undo(path, user, state, threads)

    db.expire_all()
    [again] = _queued(db, draft, threads)
    receipt = _queue_receipt(state)
    assert receipt["scheduled_post_ids"] == [str(x_row.id), str(again.id)] and "current_times" not in receipt
    now = _now(state, receipt)
    assert now["standing_ids"] == [str(x_row.id)] and not now.get("current"), now
    assert not now.get("settled_accounts"), now  # Threads is queued (moved), never "Cancelled on Threads"


@pytest.mark.db
@pytest.mark.parametrize("moved", [None, "threads"])
def test_a_failed_save_requeue_puts_the_new_delivery_on_the_old_receipt(db, user, monkeypatch, moved):
    """The setup op's own re-queue (the write refused after the cancel): the receipt names the new delivery —
    in its Cancel when it stood at the receipt's time, out of it when it had been moved."""
    from app.services.sessions import card_change

    x, threads, draft, (x_row, th_row), state, untouched = _setup(db, user, moved=moved)
    monkeypatch.setattr(card_change, "write_card_change", lambda *a, **k: card_change.CardChangeResult(
        card_change.PUBLISHING))

    _turn(user, state, {**REMOVE_THREADS, "connection_ids": [str(threads.id)]})

    db.expire_all()
    [again] = _queued(db, draft, threads)
    assert again.id != th_row.id
    receipt = _queue_receipt(state)
    assert receipt["scheduled_post_ids"] == [str(x_row.id), str(again.id)] and "current_times" not in receipt
    now = _now(state, receipt)
    assert sorted(now["standing_ids"]) == sorted([str(x_row.id)] + ([] if moved else [str(again.id)])), now
    assert not now.get("current") and not now.get("settled_accounts"), now
    assert state[ACTION_CARDS_LOG_KEY][0]["cards"] == list(untouched)
