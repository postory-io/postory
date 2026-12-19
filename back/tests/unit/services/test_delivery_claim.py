"""One live delivery claim per (post, account) — counted across BOTH tables.

``uq_publish_tasks_active`` indexes ``publish_tasks`` and ``schedule_post``'s
live-row check reads ``scheduled_posts``. Neither could see the other, so a
direct publish and a queued delivery for the same (post, account) each passed
its own guard and both reached the platform. The rule is
``services/publish/claims.py`` and it binds every sender, so these drive the
service functions the web route and the MCP tools both call rather than one
surface.

The two things that must NOT break with it:

* a ``reminder`` row is not a claim. Nothing delivers it — the scheduler picks up
  ``mode == "auto"`` only — so the user's own publish is how it goes out, and
  refusing that publish would make "Remind to post" undeliverable;
* the claim is per (post, ACCOUNT). A second account is a different delivery.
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


def test_a_direct_publish_is_refused_while_a_scheduled_delivery_is_live(db, funded):
    """The half `uq_publish_tasks_active` cannot see."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    queued = make_scheduled_post(
        db, user, post, connection, status="pending", mode="auto"
    )
    db.commit()

    with pytest.raises(AlreadyPublishing) as raised:
        dispatch_direct_publish(
            db,
            user,
            post,
            connection,
            created_via="web",
            resolved_parts=[(post.content, [])],
        )

    assert raised.value.status_code == 409
    assert raised.value.claim.kind == "schedule"
    assert raised.value.task_id == queued.id
    # A queued delivery has not gone anywhere, so the refusal may not say it is
    # "already being published" — that is the other claim's words.
    assert "scheduled" in raised.value.detail
    db.expire_all()
    assert db.query(PublishTask).count() == 0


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


def test_a_reminder_row_does_not_block_the_users_own_publish(
    db, funded, dispatched
):
    """The reminder contract: nothing delivers it, so the user's publish must."""
    user, connection = funded
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(
        db, user, post, connection, status="reminded", mode="reminder"
    )
    db.commit()

    row = dispatch_direct_publish(
        db,
        user,
        post,
        connection,
        created_via="web",
        resolved_parts=[(post.content, [])],
    )

    assert row.status == "pending"
    assert dispatched == [str(row.id)]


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
