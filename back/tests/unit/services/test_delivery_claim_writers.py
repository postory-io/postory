"""The three writers the cross-table delivery claim did not reach at first.

``services/publish/claims.py`` is the rule: one live delivery claim per
(post, account), counted across ``publish_tasks`` AND ``scheduled_posts``. It
landed in ``direct``, ``batch``, ``schedule`` and the delivery plan — and missed
three paths that each arm a delivery of their own:

* ``PATCH /scheduled-posts/{id}`` reviving a cancelled/failed/skipped/reminded
  row (and the mode flip to ``auto``, which arms a pending row that was only a
  reminder). The revive is inline in the route, so the gate is tested through
  the route's own function;
* ``POST /scheduled-posts/{id}/publish-now``, which claimed its row with an
  UPDATE that reads ``scheduled_posts`` alone;
* ``delivery_rearm.rearm_connection_failures`` — a reconnect re-arming every
  failed row on the account, cross-checking nothing.

The two things that must NOT break, same as the rule's own test: a ``reminder``
row is not a claim (nothing delivers it, so the user's own publish must), and a
row that ALREADY holds the claim is not refused the re-time that keeps it one
delivery.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.scheduled_posts_write import _update_scheduled_post
from app.schemas.scheduled_post import UpdateScheduledPostRequest
from app.services import delivery_rearm
from app.services.publish.claims import DeliveryClaimConflict
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db


@pytest.fixture()
def funded(db):
    """A user with one X account and credits — publishing is metered."""
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username="me"
    )
    db.commit()
    return user, connection


def _soon(minutes: int = 45) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


# ─── PATCH /scheduled-posts/{id} — revive and mode flip ──────────────────────


def test_reviving_a_failed_row_is_refused_while_a_direct_publish_is_in_flight(
    db, funded
):
    """The revive is a second claim on the pair; `publish_tasks` holds the first."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    sp = make_scheduled_post(
        db, user, post, connection, status="failed", mode="auto"
    )
    in_flight = make_publish_task(
        db, user, post=post, connection=connection, status="pending"
    )
    db.commit()

    with pytest.raises(DeliveryClaimConflict) as raised:
        _update_scheduled_post(
            sp.id,
            UpdateScheduledPostRequest(scheduled_at=_soon()),
            user,
            db,
        )

    assert raised.value.status_code == 409
    assert raised.value.claim.kind == "publish"
    assert raised.value.claim.id == in_flight.id
    # Refused before the first assignment: the row is still failed in the
    # database, so there is no half-applied revive to undo.
    db.expire_all()
    assert db.get(type(sp), sp.id).status == "failed"


def test_reviving_a_reminder_row_is_never_refused(db, funded):
    """Nothing delivers a reminder, so it can never be a second delivery."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    sp = make_scheduled_post(
        db, user, post, connection, status="failed", mode="reminder"
    )
    make_publish_task(db, user, post=post, connection=connection, status="pending")
    db.commit()

    _update_scheduled_post(
        sp.id, UpdateScheduledPostRequest(scheduled_at=_soon()), user, db
    )

    db.expire_all()
    assert db.get(type(sp), sp.id).status == "pending"


def test_re_timing_the_row_that_already_holds_the_claim_is_not_refused(db, funded):
    """One delivery moved to a new time is still one delivery."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    sp = make_scheduled_post(
        db, user, post, connection, status="pending", mode="auto"
    )
    db.commit()
    when = _soon(90)

    _update_scheduled_post(
        sp.id, UpdateScheduledPostRequest(scheduled_at=when), user, db
    )

    db.expire_all()
    moved = db.get(type(sp), sp.id)
    assert moved.status == "pending"
    assert moved.scheduled_at.replace(microsecond=0) == when.replace(microsecond=0)


def test_flipping_a_pending_reminder_to_auto_is_refused_while_a_publish_is_live(
    db, funded
):
    """The other claim-gaining transition: a pending reminder becoming auto."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    sp = make_scheduled_post(
        db, user, post, connection, status="pending", mode="reminder"
    )
    make_publish_task(db, user, post=post, connection=connection, status="pending")
    db.commit()

    with pytest.raises(DeliveryClaimConflict):
        _update_scheduled_post(
            sp.id, UpdateScheduledPostRequest(mode="auto"), user, db
        )

    db.expire_all()
    assert db.get(type(sp), sp.id).mode == "reminder"


# ─── POST /scheduled-posts/{id}/publish-now ──────────────────────────────────


@pytest.mark.parametrize("mode", ["auto", "reminder"])
def test_publish_now_is_refused_while_a_direct_publish_is_in_flight(
    db, funded, mode
):
    """A publish-now delivers whatever the row's mode is, so both are gated.

    The reminder exemption is about a reminder ROW not blocking someone else's
    publish — it never exempts this row from the claim someone else holds.
    """
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    sp = make_scheduled_post(db, user, post, connection, status="pending", mode=mode)
    in_flight = make_publish_task(
        db, user, post=post, connection=connection, status="publishing"
    )
    db.commit()

    with pytest.raises(DeliveryClaimConflict) as raised:
        delivery_rearm.gate_publish_now(db, user, sp)

    assert raised.value.claim.id == in_flight.id


def test_publish_now_passes_when_the_settled_publish_task_is_no_claim(db, funded):
    """`success`/`failed` rows are not active, so they hold nothing."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    sp = make_scheduled_post(
        db, user, post, connection, status="pending", mode="auto"
    )
    make_publish_task(db, user, post=post, connection=connection, status="failed")
    db.commit()

    delivery_rearm.gate_publish_now(db, user, sp)  # does not raise


# ─── POST /scheduled-posts/re-arm (after a reconnect) ────────────────────────


def test_rearm_skips_the_claimed_row_and_queues_the_rest(db, funded):
    """One conflicting post must not cost the user the whole reconnect."""
    user, connection = funded
    claimed_post = make_post(db, user, status="scheduled")
    free_post = make_post(db, user, status="scheduled")
    reminder_post = make_post(db, user, status="scheduled")
    claimed = make_scheduled_post(
        db, user, claimed_post, connection, status="failed", mode="auto"
    )
    free = make_scheduled_post(
        db, user, free_post, connection, status="failed", mode="auto"
    )
    # A reminder row is not a claim, so an in-flight publish of ITS post does not
    # hold it back either.
    reminder = make_scheduled_post(
        db, user, reminder_post, connection, status="failed", mode="reminder"
    )
    make_publish_task(
        db, user, post=claimed_post, connection=connection, status="pending"
    )
    make_publish_task(
        db, user, post=reminder_post, connection=connection, status="pending"
    )
    db.commit()

    rearmed = delivery_rearm.rearm_connection_failures(db, user, connection.id)

    assert {row.id for row in rearmed} == {free.id, reminder.id}
    db.expire_all()
    assert db.get(type(claimed), claimed.id).status == "failed"
    assert db.get(type(free), free.id).status == "pending"
    assert db.get(type(reminder), reminder.id).status == "pending"


# ─── a failure the network never confirmed (it may be live) ──────────────────


@pytest.fixture()
def unsure(db, funded):
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    row = make_scheduled_post(db, user, post, connection, status="failed", mode="auto")
    row.failure_code = "outcome_unconfirmed"
    db.commit()
    return user, connection, post, row


def test_a_reconnect_never_sends_an_unconfirmed_post_again(db, unsure):
    user, connection, _post, row = unsure

    assert delivery_rearm.rearm_connection_failures(db, user, connection.id) == []
    db.expire_all()
    assert (row.status, row.failure_code) == ("failed", "outcome_unconfirmed")


def test_the_chat_never_retries_copies_or_offers_an_unconfirmed_post(db, unsure):
    from app.services import studio_publish
    from app.services.publish.claims import refusal_for_copy
    from app.services.studio_post_ops import retry_delivery

    user, connection, post, row = unsure
    account = str(connection.id)

    assert retry_delivery(db, user, row.id, _soon()).code == "outcome_unconfirmed"
    assert row.status == "failed"
    assert refusal_for_copy(db, [post.id], [connection.id]) == ("outcome_unconfirmed", [account])
    results, offer = studio_publish.offer(db, user, post, [connection.id])
    assert offer is None
    assert [(r.code, r.connection_ids) for r in results] == [("outcome_unconfirmed", [account])]


def test_the_calendars_own_retry_still_sends_it(db, unsure):
    """The person who checked the account decides: the row's own retry is theirs."""
    user, _connection, _post, row = unsure

    _update_scheduled_post(row.id, UpdateScheduledPostRequest(scheduled_at=_soon()), user, db)

    db.refresh(row)
    assert (row.status, row.failure_code) == ("pending", None)
