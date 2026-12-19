"""A failed delivery a later delivery to the same account replaced.

A failed ``scheduled_posts`` row kept its post in Scheduled with a red row and a
Retry even after the same post reached the same account — a new schedule row
that published, or a Publish now that succeeded — so a user could post it twice.
Superseded (``services/delivery_supersede``), it counts as that account's
delivery: the post settles to archived, the row stays as history, flagged on
the wire and left out of the badges and the reconnect re-arm.
"""

from datetime import datetime, timedelta, timezone

from app.services.delivery_rearm import rearm_connection_failures
from app.services.delivery_supersede import superseded_ids
from app.services.post_status import has_active_delivery, reconcile_post_scheduled_status
from app.services.posts.listing import _heal_stranded_scheduled
from app.services.publish.settlement import archive_post_if_settled
from app.services.scheduled_posts_serialize import _scheduled_post_to_response
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.factories.credits import grant_channels

T0 = datetime.now(timezone.utc) - timedelta(hours=6)


def _failed_on_a(db):
    """A scheduled post whose delivery to account A failed (credits ran out)."""
    user = make_user(db)
    a = make_x_connection(db, user)
    b = make_bluesky_connection(db, user)
    post = make_post(db, user, status="scheduled")
    failed = make_scheduled_post(
        db, user, post, a, status="failed", scheduled_at=T0,
        created_at=T0 - timedelta(hours=1), failure_code="credits_exhausted",
    )
    return user, a, b, post, failed


def _published_row(db, user, post, conn, at):
    return make_scheduled_post(
        db, user, post, conn, status="published", scheduled_at=at,
        created_at=at - timedelta(minutes=5), published_at=at,
    )


def test_later_published_schedule_on_same_account_archives(db):
    user, a, _b, post, failed = _failed_on_a(db)
    _published_row(db, user, post, a, T0 + timedelta(hours=2))
    db.commit()

    assert superseded_ids(db, [failed]) == {failed.id}
    assert has_active_delivery(db, post.id, user.id) is False
    assert reconcile_post_scheduled_status(db, post.id, lock=True) is True
    db.refresh(post), db.refresh(failed)
    assert post.status == "archived"
    # The failed row is history, kept as it was, and flagged on the wire.
    assert failed.status == "failed" and failed.failure_code == "credits_exhausted"
    assert _scheduled_post_to_response(failed).superseded is True


def test_later_publish_now_success_on_same_account_archives(db):
    user, a, _b, post, failed = _failed_on_a(db)
    make_publish_task(db, user, post=post, connection=a, status="success",
                      created_at=T0 + timedelta(hours=1))
    db.commit()

    assert superseded_ids(db, [failed]) == {failed.id}
    # The direct-publish success path's settle.
    assert archive_post_if_settled(db, post.id, user.id) is True
    db.refresh(post)
    assert post.status == "archived"


def test_publish_now_success_reconciles_a_scheduled_post(db):
    user, a, _b, post, _failed = _failed_on_a(db)
    make_publish_task(db, user, post=post, connection=a, status="success",
                      created_at=T0 + timedelta(hours=1))
    db.commit()

    assert reconcile_post_scheduled_status(db, post.id) is True
    db.refresh(post)
    assert post.status == "archived"


def test_published_on_another_account_only_keeps_it_scheduled(db):
    user, a, b, post, failed = _failed_on_a(db)
    _published_row(db, user, post, b, T0 + timedelta(hours=2))
    make_publish_task(db, user, post=post, connection=b, status="success",
                      created_at=T0 + timedelta(hours=3))
    db.commit()

    assert superseded_ids(db, [failed]) == set()
    assert has_active_delivery(db, post.id, user.id) is True
    assert reconcile_post_scheduled_status(db, post.id) is False
    assert archive_post_if_settled(db, post.id, user.id) is False
    db.refresh(post)
    assert post.status == "scheduled"
    assert _scheduled_post_to_response(failed).superseded is False


def test_delivery_before_the_failed_attempt_does_not_supersede_it(db):
    """Last month's post on A is no answer to this week's failure on A."""
    user, a, _b, post, failed = _failed_on_a(db)
    _published_row(db, user, post, a, T0 - timedelta(days=3))
    make_publish_task(db, user, post=post, connection=a, status="success",
                      created_at=T0 - timedelta(days=2))
    make_publish_task(db, user, post=post, connection=a, status="failed",
                      created_at=T0 + timedelta(hours=1))
    db.commit()

    assert superseded_ids(db, [failed]) == set()
    assert reconcile_post_scheduled_status(db, post.id) is False
    db.refresh(post)
    assert post.status == "scheduled"


def test_listing_heal_settles_a_stranded_superseded_post(db):
    user, a, _b, post, _failed = _failed_on_a(db)
    _published_row(db, user, post, a, T0 + timedelta(hours=2))
    kept = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, kept, a, status="failed", scheduled_at=T0,
                        created_at=T0 - timedelta(hours=1))
    db.commit()

    _heal_stranded_scheduled(db, user.id)
    db.refresh(post), db.refresh(kept)
    assert post.status == "archived"
    assert kept.status == "scheduled"


def test_reconnect_rearm_leaves_a_superseded_failure_alone(db):
    user, a, _b, post, failed = _failed_on_a(db)
    _published_row(db, user, post, a, T0 + timedelta(hours=2))
    other = make_post(db, user, status="scheduled")
    live = make_scheduled_post(db, user, other, a, status="failed", scheduled_at=T0,
                               created_at=T0 - timedelta(hours=1))
    db.commit()

    rearmed = rearm_connection_failures(db, user, a.id)
    assert [row.id for row in rearmed] == [live.id]
    db.refresh(failed)
    assert failed.status == "failed"


# ─── round 2: "later" is after the attempt that failed, not after the row's birth ──


def _refail(db, sp, *, at, updated_at):
    """The row re-timed to ``at`` and failed then (the worker's write)."""
    sp.status = "failed"
    sp.scheduled_at = at
    sp.failure_code = "credits_exhausted"
    sp.updated_at = updated_at
    db.flush()


def test_retimed_row_failing_after_a_publish_now_is_not_superseded(db):
    """qa round 1, finding 2: a row created and cancelled, a Publish now success,
    the row re-timed and failed then. Nothing went out after that failure, so it
    is a live failure: counted, Retry kept, the post stays scheduled."""
    user, a, _b, post, _ = _failed_on_a(db)
    db.delete(_)
    t = datetime.now(timezone.utc) - timedelta(minutes=30)
    row = make_scheduled_post(db, user, post, a, status="cancelled",
                              scheduled_at=t + timedelta(hours=1), created_at=t)
    make_publish_task(db, user, post=post, connection=a, status="success",
                      created_at=t + timedelta(seconds=2))
    _refail(db, row, at=t + timedelta(minutes=3), updated_at=t + timedelta(minutes=3, seconds=4))
    db.commit()

    assert superseded_ids(db, [row]) == set()
    assert has_active_delivery(db, post.id, user.id) is True
    assert reconcile_post_scheduled_status(db, post.id) is False
    db.refresh(post)
    assert post.status == "scheduled"
    assert _scheduled_post_to_response(row).superseded is False


def test_future_row_failing_early_through_publish_now(db):
    """A row due tomorrow that failed now (its Publish now): a success after the
    failure supersedes it; one before the failure does not."""
    user, a, _b, post, _ = _failed_on_a(db)
    db.delete(_)
    t = datetime.now(timezone.utc) - timedelta(hours=1)
    row = make_scheduled_post(db, user, post, a, status="failed",
                              scheduled_at=t + timedelta(days=1), created_at=t)
    row.updated_at = t + timedelta(minutes=10)
    make_publish_task(db, user, post=post, connection=a, status="success",
                      created_at=t + timedelta(minutes=5))
    db.commit()
    assert superseded_ids(db, [row]) == set()

    make_publish_task(db, user, post=post, connection=a, status="success",
                      created_at=t + timedelta(minutes=20))
    db.commit()
    assert superseded_ids(db, [row]) == {row.id}


def test_cancel_schedule_keeps_the_history_row(db):
    """Cancel schedule (``unschedule_post``) drops what still goes out and keeps
    the superseded row as history: the post went out there, so it archives."""
    from app.services.publish.cancel import unschedule_post

    user, a, b, post, failed = _failed_on_a(db)
    make_publish_task(db, user, post=post, connection=a, status="success",
                      created_at=T0 + timedelta(hours=1))
    pending = make_scheduled_post(db, user, post, b, status="pending",
                                  scheduled_at=datetime.now(timezone.utc) + timedelta(days=1))
    db.commit()
    pending_id, failed_id = pending.id, failed.id

    unschedule_post(db, user, post)
    db.commit()
    db.expire_all()
    from app.models.scheduled_post import ScheduledPost

    assert db.get(ScheduledPost, pending_id) is None
    assert db.get(ScheduledPost, failed_id).status == "failed"
    db.refresh(post)
    assert post.status == "archived"


# ─── round 2: the server refuses to re-arm a superseded row (409) ──────────────


def _funded(db):
    import uuid
    from decimal import Decimal

    from tests.factories import make_credit_purchase

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    for _ in range(2):
        grant_channels(db, user)
    db.flush()
    return user


def _superseded_and_live(db):
    from tests.factories import make_threads_connection

    user = _funded(db)
    conn = make_threads_connection(db, user)
    old = make_post(db, user, status="archived")
    superseded = make_scheduled_post(db, user, old, conn, status="failed", scheduled_at=T0,
                                     created_at=T0 - timedelta(hours=1), failure_code="credits_exhausted")
    make_publish_task(db, user, post=old, connection=conn, status="success",
                      created_at=T0 + timedelta(hours=1))
    fresh = make_post(db, user, status="scheduled")
    live = make_scheduled_post(db, user, fresh, conn, status="failed", scheduled_at=T0,
                               created_at=T0 - timedelta(hours=1), failure_code="credits_exhausted")
    db.commit()
    return user, superseded, live


def _later():
    return (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()


def test_retime_retry_and_publish_now_of_a_superseded_row_are_refused(client, db):
    from tests.factories import auth_headers

    user, superseded, live = _superseded_and_live(db)
    headers = auth_headers(user)

    patch = client.patch(f"/api/v1/scheduled-posts/{superseded.id}", headers=headers,
                         json={"scheduled_at": _later()})
    assert patch.status_code == 409, patch.text
    assert patch.json()["code"] == "delivery_superseded"

    plan = client.put(f"/api/v1/scheduled-posts/plans/{superseded.post_id}", headers=headers,
                      json={"update": [{"scheduled_post_id": str(superseded.id), "scheduled_at": _later()}],
                            "source": "manual"})
    assert plan.status_code == 409, plan.text
    assert plan.json()["code"] == "delivery_superseded"

    now = client.post(f"/api/v1/scheduled-posts/{superseded.id}/publish-now", headers=headers)
    assert now.status_code == 409, now.text
    assert now.json()["code"] == "delivery_superseded"

    db.expire_all()
    from app.models.scheduled_post import ScheduledPost

    assert db.get(ScheduledPost, superseded.id).status == "failed"

    # A real retry of a failed row nothing replaced still re-arms it.
    retry = client.patch(f"/api/v1/scheduled-posts/{live.id}", headers=headers,
                         json={"scheduled_at": _later()})
    assert retry.status_code == 200, retry.text
    assert db.get(ScheduledPost, live.id).status == "pending"


# ───: the attempt's moment is stored when the row is claimed ────────────


def _no_dispatch(monkeypatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr("app.tasks.publisher.publish_scheduled_post.delay", calls.append)
    return calls


def _fail_as_the_worker_does(db, sp_id):
    from app.models.scheduled_post import ScheduledPost

    db.expire_all()
    row = db.get(ScheduledPost, sp_id)
    row.status = "failed"
    row.failure_code = "credits_exhausted"
    db.commit()
    db.refresh(row)
    return row


def test_publish_now_on_a_past_due_reminder_failing_after_a_later_delivery_is_live(
    client, db, monkeypatch
):
    """Round 2: a reminder due hours ago, the post went out on the same
    account since (Publish now), then the user's Publish now on the reminder
    failed. Nothing went out after that attempt: a live failure — counted,
    Retry offered, the post stays scheduled — never "Posted later"."""
    from app.models.scheduled_post import ScheduledPost
    from app.services.delivery_supersede import live_failure_clause
    from tests.factories import auth_headers, make_threads_connection

    user = _funded(db)
    conn = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled")
    reminder = make_scheduled_post(db, user, post, conn, status="reminded", mode="reminder",
                                   scheduled_at=T0, created_at=T0 - timedelta(hours=1))
    make_publish_task(db, user, post=post, connection=conn, status="success",
                      created_at=T0 + timedelta(hours=1))
    db.commit()
    headers = auth_headers(user)
    dispatched = _no_dispatch(monkeypatch)

    now = client.post(f"/api/v1/scheduled-posts/{reminder.id}/publish-now", headers=headers)
    assert now.status_code == 200, now.text
    assert dispatched == [str(reminder.id)]
    row = _fail_as_the_worker_does(db, reminder.id)
    assert superseded_ids(db, [row]) == set()
    assert _scheduled_post_to_response(row).superseded is False
    assert db.query(ScheduledPost).filter(ScheduledPost.id == row.id,
                                          live_failure_clause()).count() == 1
    assert has_active_delivery(db, post.id, user.id) is True
    assert reconcile_post_scheduled_status(db, post.id) is False
    db.refresh(post)
    assert post.status == "scheduled"

    assert row.attempted_at > T0 + timedelta(hours=1)

    # Retry is offered: the re-arm is not refused as a superseded row.
    retry = client.patch(f"/api/v1/scheduled-posts/{row.id}", headers=headers,
                         json={"scheduled_at": _later()})
    assert retry.status_code == 200, retry.text


def test_a_stamp_older_than_a_retime_never_backdates_the_attempt(db):
    """A row claimed, failed, re-timed and failed again without a claim (the
    dead-connection pass): the stale stamp is not its attempt — the row's own
    times are the floor, so a delivery before the re-time supersedes nothing."""
    user, a, _b, post, _ = _failed_on_a(db)
    db.delete(_)
    t = datetime.now(timezone.utc) - timedelta(minutes=30)
    row = make_scheduled_post(db, user, post, a, status="cancelled",
                              scheduled_at=t + timedelta(hours=1), created_at=t)
    row.attempted_at = t + timedelta(seconds=1)
    make_publish_task(db, user, post=post, connection=a, status="success",
                      created_at=t + timedelta(seconds=2))
    _refail(db, row, at=t + timedelta(minutes=3), updated_at=t + timedelta(minutes=3, seconds=4))
    db.commit()

    assert superseded_ids(db, [row]) == set()


def test_the_scheduler_claim_stamps_the_attempt(db, monkeypatch):
    from app.config import settings
    from app.tasks import scheduler as scheduler_mod

    class _Lock:
        def acquire(self, blocking=False):
            return True

        def release(self):
            return None

    class _Redis:
        def lock(self, *args, **kwargs):
            return _Lock()

    monkeypatch.setattr(settings, "publisher_enabled", True, raising=False)
    monkeypatch.setattr(scheduler_mod, "get_redis", lambda: _Redis())
    dispatched = _no_dispatch(monkeypatch)
    user = _funded(db)
    from tests.factories import make_threads_connection

    conn = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled")
    due = make_scheduled_post(db, user, post, conn, status="pending", mode="auto",
                              scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=5))
    db.commit()
    before = datetime.now(timezone.utc) - timedelta(seconds=5)

    scheduler_mod.check_due_posts()

    assert str(due.id) in dispatched
    db.expire_all()
    from app.models.scheduled_post import ScheduledPost

    row = db.get(ScheduledPost, due.id)
    assert row.status == "publishing"
    assert row.attempted_at is not None and row.attempted_at >= before


# ─── round 2: a direct publish's moments are its attempt and its delivery ──
# A batch retry re-arms the failed ``publish_tasks`` row in place: ``created_at``
# stays (the per-cycle meter), ``attempt_started_at`` moves, and the success
# stamps ``completed_at``. ``created_at`` alone dated a retried delivery to the
# first try and a retried failure to before what went out since.


def _direct_failed_then_retried(db, user, post, conn, *, created, retried, status):
    """A direct publish first tried at ``created``, re-armed at ``retried``
    (``rearm_publish_task``) and ended ``status`` a minute later."""
    return make_publish_task(
        db, user, post=post, connection=conn, status=status, created_at=created,
        attempt_started_at=retried, completed_at=retried + timedelta(minutes=1),
    )


def test_a_retried_direct_publish_that_succeeded_supersedes_a_failure_between(db):
    """(a): Publish now failed, then the scheduled delivery of the same post on
    that account failed, then the Publish now's retry went out. The post is on
    the account: the scheduled failure is history — no Retry, no second post."""
    from app.services.delivery_supersede import is_superseded

    user, a, _b, post, failed = _failed_on_a(db)
    _direct_failed_then_retried(db, user, post, a, created=T0 - timedelta(hours=2),
                                retried=T0 + timedelta(hours=1), status="success")
    db.commit()

    assert is_superseded(db, failed) is True
    assert superseded_ids(db, [failed]) == {failed.id}
    assert reconcile_post_scheduled_status(db, post.id) is True


def test_a_direct_failure_retried_after_a_scheduled_delivery_stays_live(db):
    """(b): a Publish now that failed, the post published on that account on its
    schedule, then the Publish now retried and failed again. That failure came
    after the delivery: it is live, not "Posted later"."""
    from app.services.delivery_supersede import scheduled_delivery_times, superseded_by_schedule

    user, a, _b, post, failed = _failed_on_a(db)
    db.delete(failed)
    _published_row(db, user, post, a, T0)
    task = _direct_failed_then_retried(db, user, post, a, created=T0 - timedelta(hours=2),
                                       retried=T0 + timedelta(hours=1), status="failed")
    db.commit()

    delivered = scheduled_delivery_times(db, user.id, {post.id})
    assert superseded_by_schedule(task, delivered) is False
    # A failure whose attempt ran before the delivery is still history.
    task.attempted_at = T0 - timedelta(hours=1)
    assert superseded_by_schedule(task, delivered) is True


def test_credit_hold_closed_by_a_direct_retry_that_went_out_after_it(db):
    """``mcp/credit_holds`` dates a direct delivery by the same rule: a Publish
    now first tried before the hold and retried after it closes the hold."""
    from app.mcp.credit_holds import still_held

    user, a, _b, post, failed = _failed_on_a(db)
    _direct_failed_then_retried(db, user, post, a, created=T0 - timedelta(hours=2),
                                retried=T0 + timedelta(hours=1), status="success")
    db.commit()

    assert still_held(db, [failed]) == []


# ─── round 3: the attempt starts when the attempt starts ──────────────────
# ``publish_tasks.attempted_at`` is stamped by the dispatch and the re-arm alone;
# ``attempt_started_at`` is the reaper's clock, re-stamped by every Celery retry
# and thread part, so it cannot say when the attempt began.


def test_a_direct_failure_whose_celery_retry_ran_after_a_scheduled_delivery_is_history(db):
    """Publish now dispatched at T0-2h, the post published on that account on its
    schedule at T0, the Publish now's last Celery retry at T0+1h failed. The
    attempt began before the delivery: the failure is "Posted later", and no
    Retry posts it twice."""
    from app.services.delivery_supersede import scheduled_delivery_times, superseded_by_schedule

    user, a, _b, post, failed = _failed_on_a(db)
    db.delete(failed)
    _published_row(db, user, post, a, T0)
    task = make_publish_task(
        db, user, post=post, connection=a, status="failed",
        created_at=T0 - timedelta(hours=2), attempted_at=T0 - timedelta(hours=2),
        attempt_started_at=T0 + timedelta(hours=1), completed_at=T0 + timedelta(hours=1),
    )
    db.commit()

    assert superseded_by_schedule(task, scheduled_delivery_times(db, user.id, {post.id})) is True


def test_celery_retry_and_part_keep_the_attempt_stamp_and_the_rearm_moves_it(db):
    """The stamp's writers: the dispatch (the insert's default) and
    ``rearm_publish_task``; the execution claim moves ``attempt_started_at`` alone."""
    from app.models.publish_task import PublishTask
    from app.services.publish.direct import rearm_publish_task
    from app.tasks.publisher.direct_setup import _CLAIM_ATTEMPT_SQL

    user, a, _b, post, _failed = _failed_on_a(db)
    row = PublishTask(user_id=user.id, post_id=post.id, social_connection_id=a.id,
                      platform="x", status="pending")
    db.add(row)
    db.commit()
    dispatched = row.attempted_at
    assert dispatched is not None

    db.execute(_CLAIM_ATTEMPT_SQL, {"id": row.id, "user_id": user.id, "post_id": post.id,
                                    "connection_id": a.id})
    db.commit()
    db.refresh(row)
    assert row.attempted_at == dispatched

    row.status, row.attempted_at = "failed", T0
    rearm_publish_task(row)
    db.commit()
    db.refresh(row)
    assert row.attempted_at > T0 and row.attempted_at == row.attempt_started_at


def test_credit_hold_closed_by_a_schedule_row_rerun_after_it(db):
    """``mcp/credit_holds`` dates a schedule row by ``attempt_time``, not by its
    ``created_at``: a row queued before the hold and claimed after it is a later
    delivery, and the hold is closed (an AI app re-queueing it would post twice)."""
    from app.mcp.credit_holds import still_held

    user, a, _b, post, failed = _failed_on_a(db)
    make_scheduled_post(
        db, user, post, a, status="publishing", scheduled_at=T0 + timedelta(hours=1),
        created_at=T0 - timedelta(hours=3), attempted_at=T0 + timedelta(hours=1),
    )
    db.commit()

    assert still_held(db, [failed]) == []
