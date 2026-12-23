"""One live delivery claim per (post, account) — counted across BOTH tables.

``uq_publish_tasks_active`` indexes ``publish_tasks`` and ``schedule_post``'s
live-row check reads ``scheduled_posts``. Neither could see the other, so a
direct publish and a queued delivery for the same (post, account) each passed
its own guard and both reached the platform. The rule is
``services/publish/claims.py`` and it binds every sender, so these drive the
service functions the web route and the MCP tools both call rather than one
surface.

A publish now takes the queued delivery's place (``services/publish/takeover.py``);
a schedule is refused while a publish is out. A ``reminder`` row blocks neither:
nothing delivers it, so the user's own publish is how it goes out. The claim
is per (post, ACCOUNT): a second account is a different delivery.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services.publish import schedule_entry, schedule_post
from app.services.publish.claims import DeliveryClaimConflict
from app.services.publish.direct import AlreadyPublishing, dispatch_direct_publish
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.factories.credits import grant_channels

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


@pytest.fixture()
def dispatched(monkeypatch) -> list[str]:
    """``publish_post_task.delay`` recorded instead of queued."""
    from types import SimpleNamespace

    sent: list[str] = []

    def fake_delay(**kwargs):
        sent.append(kwargs["publish_task_id"])
        return SimpleNamespace(id=f"celery-{len(sent)}")

    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", fake_delay)
    return sent


def _soon(minutes: int = 45) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def _publish(db, user, post, connection):
    return dispatch_direct_publish(
        db,
        user,
        post,
        connection,
        created_via="web",
        resolved_parts=[(post.content, [])],
    )


def test_a_direct_publish_takes_the_place_of_the_queued_delivery(db, funded, dispatched):
    """Publish now on a scheduled post cancels the schedule itself."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, connection, status="pending", mode="auto")
    db.commit()

    row = _publish(db, user, post, connection)

    assert dispatched == [str(row.id)]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
    assert db.query(PublishTask).one().status == "pending"


def test_only_that_accounts_schedule_gives_way(db, funded, dispatched):
    user, connection = funded
    grant_channels(db, user)
    other = make_x_connection(db, user, platform_user_id="2", platform_username="alt")
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, connection, status="pending", mode="auto")
    kept = make_scheduled_post(db, user, post, other, status="pending", mode="auto")
    db.commit()
    kept_id = kept.id

    _publish(db, user, post, connection)

    db.expire_all()
    assert [row.id for row in db.query(ScheduledPost).all()] == [kept_id]
    assert db.get(Post, post.id).status == "scheduled"


@pytest.mark.parametrize("held, words", [
    ({"status": "publishing"}, "already being published"),
    ({"status": "pending", "published_part_count": 1}, "already live"),
])
def test_a_delivery_being_sent_or_partly_live_is_never_replaced(
    db, funded, dispatched, held, words
):
    """A second delivery would post what the network already has."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    queued = make_scheduled_post(db, user, post, connection, mode="auto", **held)
    db.commit()
    queued_id = queued.id

    with pytest.raises(AlreadyPublishing) as raised:
        _publish(db, user, post, connection)

    assert raised.value.status_code == 409
    assert raised.value.task_id == queued_id
    assert words in raised.value.detail
    assert dispatched == []
    db.expire_all()
    assert db.query(PublishTask).count() == 0
    assert db.get(ScheduledPost, queued_id).status == held["status"]


def test_a_publish_that_is_not_written_leaves_the_schedule_in_place(db, funded):
    """One transaction: the schedule goes only with the publish that replaces it."""
    from app.services.publish.takeover import take_over_schedule

    user, connection = funded
    post = make_post(db, user, status="scheduled")
    queued = make_scheduled_post(db, user, post, connection, status="pending", mode="auto")
    db.commit()
    queued_id = queued.id

    take_over_schedule(db, user, post.id, connection.id)
    db.rollback()

    assert db.get(ScheduledPost, queued_id).status == "pending"
    assert db.get(Post, post.id).status == "scheduled"


def test_a_repeating_post_keeps_its_series_when_one_occurrence_goes_out_early(
    db, funded, dispatched
):
    from app.services.posts.repeat import _series_accounts

    user, connection = funded
    post = make_post(db, user, status="scheduled")
    post.repeat_interval = "1w"
    when = _soon()
    make_scheduled_post(
        db, user, post, connection, status="pending", mode="auto", scheduled_at=when
    )
    db.commit()

    _publish(db, user, post, connection)

    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert (row.status, row.failure_code) == ("cancelled", "published_now")
    anchor, accounts = _series_accounts(db, db.get(Post, post.id))
    assert anchor is not None
    assert len(accounts) == 1


def test_a_schedule_is_refused_while_a_direct_publish_is_in_flight(db, funded):
    """And the mirror: the half `schedule_post`'s own dedupe cannot see."""
    user, connection = funded
    post = make_post(db, user)
    in_flight = make_publish_task(
        db, user, post=post, connection=connection, status="pending"
    )
    db.commit()

    with pytest.raises(DeliveryClaimConflict) as raised:
        schedule_post(
            db,
            user,
            post,
            [schedule_entry(connection.id, _soon())],
            mode="auto",
            created_via="web",
        )

    assert raised.value.status_code == 409
    assert raised.value.claim.kind == "publish"
    assert raised.value.claim.id == in_flight.id
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
    # Refused before anything was written, so the post is still a draft.
    assert db.query(Post).filter(Post.id == post.id).one().status == "draft"


def test_the_users_own_publish_settles_a_reminder(
    db, funded, dispatched
):
    """The reminder contract: nothing delivers it, so the user's publish must."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(
        db, user, post, connection, status="reminded", mode="reminder"
    )
    db.commit()

    row = _publish(db, user, post, connection)

    assert row.status == "pending"
    assert dispatched == [str(row.id)]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


def test_the_claim_is_per_account_not_per_post(db, funded):
    """A second account is a different delivery and is never blocked by the first."""
    user, connection = funded
    # Free usably caps at ONE account, and the cap suspends by connect order
    # `(created_at, id)` — two rows written in one transaction share a timestamp,
    # so which of them counts as the extra is decided by UUID order, at random.
    # A bought slot is how a real user has two usable accounts, and it makes the
    # gate under test the delivery claim rather than the plan cap.
    grant_channels(db, user)
    other = make_x_connection(
        db, user, platform_user_id="2", platform_username="alt"
    )
    post = make_post(db, user)
    make_publish_task(db, user, post=post, connection=connection, status="pending")
    db.commit()

    result = schedule_post(
        db,
        user,
        post,
        [schedule_entry(other.id, _soon())],
        mode="auto",
        created_via="web",
    )

    assert len(result.created) == 1
    assert result.created[0].social_connection_id == other.id
