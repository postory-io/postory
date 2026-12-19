"""The reply floor holds where the send is, not where the queue was written.

A batch stamps its rows a minute apart, and then the world moves them:
``scheduler`` claims every overdue row in ONE pass, so a worker that was down
for five minutes hands the whole queue to the pool at once, and the direct path
never had an execution-time check at all. These tests drive the two publishers
with rows the outage left all overdue at once — a minute apart on the timeline,
dispatched milliseconds apart — and assert what the account actually receives.

What each one is really protecting:

* **self-exclusion.** The row being published is itself an instant in
  ``pacing.account_delivery_instants`` (a pending scheduled row at
  ``scheduled_at``, a pending direct row at ``created_at``) and that instant is
  already in the past. Without ``exclude_post_id`` an on-time reply with no
  siblings defers against itself, forever — a queue that never drains, and the
  single most expensive way to get this wrong.
* **the reservation.** ``account_pace_lock`` is transaction-scoped, so the
  commit that ends the check releases it BEFORE the network call. The first
  sender therefore has to leave its instant at ``now`` under the lock, or the
  second worker reads it at its old time and passes too.
* **a defer costs nothing.** No credit, no notification, no retry consumed —
  the row simply comes back later.
* **the cap ends it.** Twenty defers and the row is skipped WITH a message,
  rather than waiting forever in silence.
* **backward only.** A reply the account has queued for LATER is not something
  this row must wait for — it is the batch's own cadence. The gate shipped on
  2026-09-20 with the forward, preflight-side search and every batch of two or
  more replies deferred itself outward until ``MAX_DEFERS`` skipped it; the
  treadmill section below is that incident, reproduced.

The gate applies to an AI app's REPLIES only, which is why every row here is
built by ``queued`` (``created_via="mcp"``) with a reply target on its post.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.notification import Notification
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services.publish import notify, reply_pacing
from app.services.publish_credits import publish_credits_available
from app.tasks.publisher import publish_scheduled_post, reply_gate
from app.utils.posts_list_url import posts_list_post_path
from tests.factories import make_post, make_publish_task, make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401
from tests.unit.tasks.test_mcp_delivery_security import queued
from tests.unit.tasks.test_publish_attempt_clock import _run, platform  # noqa: F401

pytestmark = pytest.mark.db

PARENT = "1750000000000000000"


def _utc(value):
    """Postgres hands these back naive; the assertions compare instants."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _reply(db, solo, *, scheduled=False, due=True, due_seconds_ago=5):
    """An AI-queued reply, overdue by ``due_seconds_ago`` — the shape the gate acts on.

    ``due_seconds_ago`` is what the batch stamped, moved into the past by the
    outage: it is this row's own instant in ``pacing.account_delivery_instants``
    until the gate re-stamps it, so two rows built here are exactly as far apart
    on the account's timeline as their two offsets.
    """
    post, row = queued(db, solo, scheduled=scheduled)
    post.reply_to_platform_post_id = PARENT
    # X refuses a reply aimed into a community (`post_delivery_validation`
    # :266), and the shared `queued` helper builds a community delivery — so a
    # reply built on it must clear the community on the post the validation
    # reads AND in the frozen settings the send carries.
    post.community_id = None
    row.confirmed_settings = {**(row.confirmed_settings or {}), "community_id": None}
    if scheduled and due:
        # What the beat does to a row it claims: moves its time into the past
        # (the factory queues an hour out) and marks it 'publishing'. The task
        # refuses any other status, so both halves are the claim, not decoration.
        row.scheduled_at = datetime.now(timezone.utc) - timedelta(seconds=due_seconds_ago)
        row.status = "publishing"
    db.commit()
    return post, row


def _sibling_reply_just_sent(db, solo):
    """A reply this account delivered a moment ago — the instant to pace against.

    Written as a landed row rather than by running a publisher: what the gate
    reads is the timeline, and building it directly keeps the test about the
    gate instead of about a second delivery.
    """
    user, conn, _grant = solo
    post = make_post(
        db, user, content="Earlier reply", social_connection_id=conn.id,
        reply_to_platform_post_id=PARENT,
    )
    row = make_publish_task(
        db, user, post=post, connection=conn, status="success",
        completed_at=datetime.now(timezone.utc),
        published_part_count=1,
    )
    db.commit()
    return row


def _sibling_queued_at(db, solo, at):
    """A pending reply this account has queued for ``at`` — a batch's later row.

    The instant that used to stall the whole batch: a pending ``ScheduledPost``
    counts at its ``scheduled_at``, so a row queued for the future IS a pacing
    instant, and a forward search at send time paces the row that is due now
    against replies that have not happened yet.
    """
    user, conn, _grant = solo
    post = make_post(
        db, user, content=f"queued reply {at.isoformat()}",
        social_connection_id=conn.id, reply_to_platform_post_id=PARENT,
    )
    row = make_scheduled_post(
        db, user, post, conn, scheduled_at=at, status="pending",
        created_via="mcp",
    )
    db.commit()
    return row


def _notifications(db, user):
    return db.query(Notification).filter(Notification.user_id == user.id).all()


# --------------------------------------------------------------------------- #
# the scheduled publisher
# --------------------------------------------------------------------------- #
def test_an_on_time_reply_with_no_siblings_is_not_deferred(
    db, solo, fake_redis, platform
):
    """Self-exclusion, the whole point of ``exclude_post_id``.

    This row IS an instant on its own account, at a ``scheduled_at`` five
    seconds in the past — well inside the 60-second floor. If the gate counted
    it, this send would be deferred by its own existence and every following
    run would defer it again.
    """
    user, _conn, _grant = solo
    post, row = _reply(db, solo, scheduled=True)

    result = publish_scheduled_post.apply(args=[str(row.id)])

    assert not result.failed(), result.result
    assert len(platform) == 1, "an on-time reply with nothing before it must go"
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "published"
    # A delivered AI-app post always announces itself (`notify.TYPE_PUBLISHED`),
    # so "no notification" is not what a clean pass looks like here — what must
    # be absent is the gate's own message.
    assert [n.type for n in _notifications(db, user)] == [notify.TYPE_PUBLISHED]


def test_two_replies_due_at_once_leave_the_account_a_minute_apart(
    db, solo, fake_redis, platform
):
    """The outage case: both rows overdue, claimed in one beat, run back to back.

    The first send has to leave its reservation behind — its own pacing
    timestamp at ``now``, committed under the lock — or the second run reads a
    stale timeline and sends too. What the second row gets is a wait of about a
    minute, not a failure.

    The two rows are a minute apart on the account's timeline, which is what
    ``reply_pacing.REPLY_SPACING`` stamped them at; the outage is what makes
    both overdue and hands both to the pool at once. Written that way on
    purpose: a claimed sibling IS an instant, so two rows queued CLOSER than the
    floor defer past each other for one beat cycle before they drain — safe, and
    a state the batch cadence never produces.
    """
    user, _conn, _grant = solo
    _post_a, row_a = _reply(db, solo, scheduled=True, due_seconds_ago=125)
    _post_b, row_b = _reply(db, solo, scheduled=True, due_seconds_ago=65)

    publish_scheduled_post.apply(args=[str(row_a.id)])
    credits_after_first = publish_credits_available(db, user)
    result = publish_scheduled_post.apply(args=[str(row_b.id)])

    assert result.result["status"] == "deferred"
    assert len(platform) == 1, "the second reply must not have reached X"
    db.expire_all()
    sp_a = db.get(ScheduledPost, row_a.id)
    sp_b = db.get(ScheduledPost, row_b.id)
    assert sp_a.status == "published"
    # Deferred, not failed and not skipped: still pending, at a new time about a
    # minute after the one that just went out.
    assert sp_b.status == "pending"
    gap = _utc(sp_b.scheduled_at) - _utc(sp_a.scheduled_at)
    assert timedelta(seconds=55) <= gap <= timedelta(seconds=65), gap
    # And it cost the user nothing: no second charge, no message, no attempt.
    # The one notification on the account is row A's ordinary "an AI app
    # published" (`notify.TYPE_PUBLISHED`); the DEFER added none, which is the
    # claim this line makes.
    assert publish_credits_available(db, user) == credits_after_first
    assert [n.type for n in _notifications(db, user)] == [notify.TYPE_PUBLISHED]
    assert sp_b.retry_count == 0
    assert sp_b.last_error is None


def test_a_reply_that_cannot_drain_is_skipped_with_a_message(
    db, solo, fake_redis, platform
):
    """The cap. Waiting forever in silence is the failure mode this replaces.

    The defer count lives in Redis (neither delivery table has a column for it),
    so the test primes it to the cap and asserts the next refusal ends the row
    instead of postponing it again.
    """
    user, _conn, _grant = solo
    _post, row = _reply(db, solo, scheduled=True)
    _sibling_reply_just_sent(db, solo)
    fake_redis.set(f"reply-gate:defers:{row.id}", reply_gate.MAX_DEFERS)

    result = publish_scheduled_post.apply(args=[str(row.id)])

    assert result.result["status"] == "skipped"
    assert len(platform) == 0
    db.expire_all()
    sp = db.get(ScheduledPost, row.id)
    assert sp.status == "skipped"
    assert sp.last_error == reply_gate.REPLY_PACE_SKIP_ERROR
    (note,) = _notifications(db, user)
    assert note.type == "mcp_schedule_skipped"
    assert note.data["cta"] == posts_list_post_path(_post.id)
    assert note.data["post_id"] == str(_post.id)
    # The reason is this one, not the revoke/pause wording the same type carries
    # on its other path.
    assert "permission" not in note.body and "paused" not in note.body


# --------------------------------------------------------------------------- #
# the direct publisher
# --------------------------------------------------------------------------- #
def test_a_direct_reply_with_no_siblings_is_not_deferred(
    db, solo, fake_redis, platform
):
    """Self-exclusion again, on the path that had no check at all before.

    A pending ``publish_tasks`` row counts at its ``created_at``, which the
    factory set seconds ago — so this is the same trap, reached a different way.
    """
    user, conn, _grant = solo
    post, row = _reply(db, solo)

    result = _run(user, conn, post, row)

    assert not result.failed(), result.result
    assert len(platform) == 1
    db.expire_all()
    assert db.get(PublishTask, row.id).status == "success"


def test_a_direct_reply_behind_another_re_dispatches_itself(
    db, solo, fake_redis, platform, monkeypatch
):
    """A defer re-queues the same delivery; it never spends a Celery retry.

    ``requeue_direct`` is recorded rather than run: ``apply_async`` inside an
    eager task would dial the real broker, and what matters here is that the
    countdown lands on the next free slot and that nothing was sent or charged.
    """
    user, conn, _grant = solo
    post, row = _reply(db, solo)
    _sibling_reply_just_sent(db, solo)
    credits_before = publish_credits_available(db, user)
    started = datetime.now(timezone.utc)
    requeued: list[float] = []
    monkeypatch.setattr(
        reply_gate, "requeue_direct", lambda task, countdown: requeued.append(countdown)
    )

    result = _run(user, conn, post, row)

    assert result.result["status"] == "deferred"
    assert len(platform) == 0, "the reply must not have reached X"
    assert len(requeued) == 1
    assert 30 <= requeued[0] <= 65, requeued[0]
    db.expire_all()
    pt = db.get(PublishTask, row.id)
    assert pt.status != "failed"
    assert pt.completed_at is None
    # The reservation moved with the wait, so the next worker paces against when
    # this delivery will actually happen.
    assert _utc(pt.created_at) > started
    assert publish_credits_available(db, user) == credits_before
    assert _notifications(db, user) == []


def test_a_direct_reply_that_cannot_drain_is_skipped_with_a_message(
    db, solo, fake_redis, platform, monkeypatch
):
    """The cap on the direct path: 'failed', so the plan slot is released, and
    one notification, so the user is not left waiting for a reply that is never
    coming."""
    user, conn, _grant = solo
    post, row = _reply(db, solo)
    _sibling_reply_just_sent(db, solo)
    fake_redis.set(f"reply-gate:defers:{row.id}", reply_gate.MAX_DEFERS)
    monkeypatch.setattr(reply_gate, "requeue_direct", lambda task, countdown: None)

    result = _run(user, conn, post, row)

    assert result.result["status"] == "skipped"
    assert len(platform) == 0
    db.expire_all()
    pt = db.get(PublishTask, row.id)
    assert pt.status == "failed"
    assert pt.last_error == reply_gate.REPLY_PACE_SKIP_ERROR
    (note,) = _notifications(db, user)
    assert note.type == "mcp_schedule_skipped"
    assert note.data["cta"] == posts_list_post_path(post.id)


# --------------------------------------------------------------------------- #
# the treadmill
# --------------------------------------------------------------------------- #
def test_a_batch_first_reply_is_not_deferred_by_its_own_queued_siblings(
    db, solo, fake_redis, platform, monkeypatch
):
    """The bug that stopped every multi-reply batch: item 0 deferring on the future.

    A batch of five queues item 0 as a direct ``PublishTask`` due now and items
    1-4 as ``ScheduledPost`` rows ``REPLY_SPACING`` apart AFTER it. The gate used
    to run the forward earliest-free-slot search here, which counts those queued
    siblings — so item 0, on an account that had sent nothing at all, was
    deferred 299 seconds against replies that did not exist yet, and the stamp it
    then wrote pushed every sibling one gap further out on each pass. Nothing in
    the batch ever became sendable.

    The gate looks backward now, so what is queued for later is invisible to it:
    the row that is due goes out.
    """
    user, conn, _grant = solo
    post, row = _reply(db, solo)
    base = datetime.now(timezone.utc)
    for n in (1, 2, 3, 4):
        _sibling_queued_at(db, solo, base + n * reply_pacing.REPLY_SPACING)
    requeued: list[float] = []
    monkeypatch.setattr(
        reply_gate, "requeue_direct", lambda task, countdown: requeued.append(countdown)
    )

    result = _run(user, conn, post, row)

    assert not result.failed(), result.result
    assert requeued == [], "the first reply of a batch must not wait on its own batch"
    assert len(platform) == 1
    db.expire_all()
    assert db.get(PublishTask, row.id).status == "success"


def test_a_future_stamped_sibling_does_not_block_an_earlier_reply(
    db, solo, fake_redis, platform
):
    """A defer stamps a row's pacing time into the future — and that must not gate.

    ``reserve_or_defer`` writes the floor onto the deferred row (it is what makes
    the beat re-claim a ``ScheduledPost`` when it may actually send). Under a
    forward search that stamp became a blocker for every earlier row, so the
    batch chased its own tail; under the backward one it is simply out of the
    window. The row that is due here is the one with the EARLIEST time, and the
    other two sit where a defer and the batch cadence left them.
    """
    user, _conn, _grant = solo
    _post, row = _reply(db, solo, scheduled=True)
    now = datetime.now(timezone.utc)
    _sibling_queued_at(db, solo, now + reply_pacing.REPLY_SPACING - timedelta(seconds=5))
    _sibling_queued_at(db, solo, now + timedelta(minutes=5))  # a defer's stamp

    result = publish_scheduled_post.apply(args=[str(row.id)])

    assert not result.failed(), result.result
    assert len(platform) == 1
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "published"
    assert [n.type for n in _notifications(db, user)] == [notify.TYPE_PUBLISHED]


# --------------------------------------------------------------------------- #
# what the gate does NOT touch
# --------------------------------------------------------------------------- #
def test_an_ordinary_post_is_not_gated(db, solo, fake_redis, platform):
    """No reply target, no reply lane — an ordinary AI-queued post keeps the
    budget in ``pacing.py`` and never waits on this floor, even with a reply
    seconds old on the same account."""
    user, conn, _grant = solo
    post, row = queued(db, solo)  # no reply target
    _sibling_reply_just_sent(db, solo)

    result = _run(user, conn, post, row)

    assert not result.failed(), result.result
    assert len(platform) == 1
    assert reply_gate.is_gated(post, row) is False
