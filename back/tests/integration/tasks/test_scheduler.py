"""``check_due_posts`` claims exactly the rows the product says it may claim.

The task (``app/tasks/scheduler.py``) is a global sweeper: it opens its own
``SessionLocal``, runs one ``UPDATE ... RETURNING`` over *every* due row in the
table and dispatches a Celery publish task per claimed id. Two consequences shape
this file:

* ``result["dispatched"]`` is a statement about the whole table, not about this
  test's rows, so every assertion here filters the dispatch log down to the ids
  the test actually seeded. The tests then hold no matter what else is in flight.
* the task's own session must join the test transaction — which is what the
  ``integration`` marker (stamped by ``tests/integration/conftest.py``) buys via
  ``_db_access_policy`` in the root conftest.

The clock is deliberately NOT frozen. The claim predicate is ``sp.scheduled_at <=
now()`` evaluated by **Postgres**, which freezegun cannot move, so due-ness is
expressed as an explicit instant offset from real wall-clock time (``PAST_DUE``)
rather than from ``tests.support.time.NOW``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.tasks import scheduler as scheduler_mod
from app.services import plan_limits
from tests.factories import make_post, make_scheduled_post, make_threads_connection
from tests.support.assertions import count_queries
from tests.factories.credits import grant_channels

# One explicit instant, comfortably past the Postgres `now()` the claim compares
# against. Module-level so every row in a test shares the same "due" moment.
PAST_DUE = datetime.now(timezone.utc) - timedelta(minutes=5)


class _FakeLock:
    def acquire(self, blocking=False):
        return True

    def release(self):
        return None


class _FakeRedis:
    def lock(self, *args, **kwargs):
        return _FakeLock()


@pytest.fixture()
def dispatched(monkeypatch) -> list[str]:
    """The publish tasks the scheduler handed to Celery, in dispatch order.

    Replaces the three collaborators the task reaches for: the kill switch (on),
    the Redis singleton lock (always granted) and ``publish_scheduled_post.delay``
    (recorded instead of queued). Patching ``delay`` on the task object — not the
    module attribute — is required because ``_run_check_due_posts`` imports the
    task lazily inside its own body.
    """
    from app.config import settings
    from app.tasks import publisher as publisher_mod

    calls: list[str] = []
    monkeypatch.setattr(settings, "publisher_enabled", True, raising=False)
    monkeypatch.setattr(scheduler_mod, "get_redis", lambda: _FakeRedis())
    monkeypatch.setattr(publisher_mod.publish_scheduled_post, "delay", calls.append)
    return calls


def _mine(dispatched: list[str], *seeded: uuid.UUID) -> list[str]:
    """The dispatch log narrowed to ids this test seeded, order preserved."""
    wanted = {str(sp_id) for sp_id in seeded}
    return [sp_id for sp_id in dispatched if sp_id in wanted]


def _row(db: Session, sp_id: uuid.UUID) -> ScheduledPost:
    """The row as the task left it, read past the session's identity map."""
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.id == sp_id).one()


def _status(db: Session, sp_id: uuid.UUID) -> str:
    return _row(db, sp_id).status


def _stall(db: Session, sp_id: uuid.UUID) -> None:
    """Age ``updated_at`` past STUCK_THRESHOLD so the recovery pass claims the row.

    A bulk UPDATE because ``make_scheduled_post`` stamps ``updated_at`` itself and
    so cannot take it through ``**extra``, and it is anchored to Postgres ``now()``
    for the same reason ``PAST_DUE`` is: the sweeper's clock is the database's.
    """
    db.query(ScheduledPost).filter(ScheduledPost.id == sp_id).update(
        {"updated_at": text("now() - interval '15 minutes'")}, synchronize_session=False
    )
    db.flush()


def _due_row(db: Session, user, *, connection=None, **kw) -> ScheduledPost:
    """A due schedule row for ``user``, on its own post + Threads connection."""
    connection = connection or make_threads_connection(db, user)
    post = make_post(db, user, status="draft")
    kw.setdefault("scheduled_at", PAST_DUE)
    return make_scheduled_post(db, user, post, connection, **kw)


def test_check_due_posts_dispatches_auto_row_and_leaves_reminder_pending(
    db: Session, user, dispatched
):
    """mode='reminder' is published on demand only — the sweeper must skip it."""
    connection = make_threads_connection(db, user)
    post = make_post(db, user, status="draft")
    auto = make_scheduled_post(
        db, user, post, connection, scheduled_at=PAST_DUE, status="pending", mode="auto"
    )
    reminder = make_scheduled_post(
        db, user, post, connection, scheduled_at=PAST_DUE, status="pending", mode="reminder"
    )

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, auto.id, reminder.id) == [str(auto.id)]
    assert _status(db, auto.id) == "publishing"
    assert _status(db, reminder.id) == "pending"


def test_check_due_posts_leaves_paused_plan_row_pending(db: Session, user, dispatched):
    """Pausing a plan must stop auto-publishing, not just hide overdue badges."""
    connection = make_threads_connection(db, user, is_plan_paused=True)
    paused = _due_row(db, user, connection=connection, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, paused.id) == []
    assert _status(db, paused.id) == "pending"


def test_check_due_posts_dispatches_paused_plan_row_after_resume(
    db: Session, user, dispatched
):
    """The hold is a hold, not a drop: resuming the plan makes the row eligible."""
    connection = make_threads_connection(db, user, is_plan_paused=True)
    held = _due_row(db, user, connection=connection, status="pending", mode="auto")

    scheduler_mod.check_due_posts()
    assert _mine(dispatched, held.id) == []

    db.query(SocialConnection).filter(SocialConnection.id == connection.id).update(
        {"is_plan_paused": False}
    )
    db.flush()

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, held.id) == [str(held.id)]
    assert _status(db, held.id) == "publishing"


def test_check_due_posts_dispatches_second_owner_row_while_first_owner_is_paused(
    db: Session, user, second_user, dispatched
):
    """One tenant's pause must not leak into another tenant's claim, and the
    claim that does happen must not drag the paused tenant's row along."""
    paused_connection = make_threads_connection(db, user, is_plan_paused=True)
    held = _due_row(db, user, connection=paused_connection, status="pending", mode="auto")
    theirs = _due_row(db, second_user, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, held.id, theirs.id) == [str(theirs.id)]
    assert _status(db, theirs.id) == "publishing"
    assert _status(db, held.id) == "pending"


def test_check_due_posts_leaves_cancelled_row_cancelled(db: Session, user, dispatched):
    """'cancelled' is terminal: a due cancelled row is never revived."""
    cancelled = _due_row(db, user, status="cancelled", mode="auto")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, cancelled.id) == []
    assert _status(db, cancelled.id) == "cancelled"


def test_check_due_posts_fails_a_row_whose_connection_token_is_expired(
    db: Session, user, dispatched, monkeypatch
):
    """A dead token is not a hold either — the row is failed BEFORE the claim.

    It used to be dispatched on purpose, so ``publish_scheduled_post`` would fail
    it as an auth error and raise the "reconnect your account" alert. That is
    right for one row and wrong for five: each fired at its own time, each
    produced its own bell row + Telegram/email, on top of the reconnect campaign
    already sent. ``dead_connection_deliveries`` now fails them in one pass with a
    single alert per account per day. Reconnecting still works the same way: only
    DUE rows are touched, so anything future-dated stays 'pending'.

    Full coverage (dedup, holds, reminder mode, legacy OAuth 1.0a) lives in
    ``tests/test_scheduler_dead_connections.py``.
    """
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None
    )
    monkeypatch.setattr(
        "app.services.publish_failure_alert._deliver_email", lambda *a, **kw: True
    )
    connection = make_threads_connection(db, user, token_status="expired")
    dead = _due_row(db, user, connection=connection, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, dead.id) == []
    assert _status(db, dead.id) == "failed"
    assert "econnect" in _row(db, dead.id).last_error


def test_check_due_posts_claim_pass_does_not_load_the_post_graph(
    db: Session, user, dispatched
):
    """The de-dup read of the claimed rows compares ids — it must load nothing else.

    ``ScheduledPost.post`` is ``lazy="selectin"`` and pulls Post → media (joined)
    → segments (selectin) behind it, and ``.social_connection`` Fernet-decrypts a
    token per row. The claim pass only ever reads ``(post_id, social_connection_id,
    id)``, so a tick must not hydrate that graph for every due row.

    The stuck-recovery pass keeps its eager load on purpose — it dereferences
    ``sp.post`` via ``effective_post_parts`` — so this assertion also pins that the
    two passes stayed separate: nothing is stuck here, and a stuck row would still
    emit the ``post_segments`` SELECT.
    """
    auto = _due_row(db, user, status="pending", mode="auto")

    with count_queries(db) as q:
        scheduler_mod.check_due_posts()

    assert _mine(dispatched, auto.id) == [str(auto.id)]
    assert q.matching("from post_segments") == [], q.report()
    assert q.matching("from posts") == [], q.report()


# ─── stuck-post recovery: how many parts the chain actually has ──────────────


def _stalled_row(db: Session, user, *, parts_override=None, **kw) -> ScheduledPost:
    """A row abandoned mid-delivery: 'publishing', part 1 live, aged past the threshold."""
    connection = make_threads_connection(db, user)
    post = make_post(
        db,
        user,
        content="only part",
        status="draft",
        per_connection_settings=(
            {str(connection.id): {"parts_override": parts_override}}
            if parts_override
            else {}
        ),
    )
    row = make_scheduled_post(
        db, user, post, connection,
        scheduled_at=PAST_DUE, status="publishing", mode="auto",
        published_part_count=1, platform_post_id="id1", platform_post_ids=["id1"],
        **kw,
    )
    _stall(db, row.id)
    return row


def test_stuck_recovery_redispatches_chain_longer_than_the_canonical_post(
    db: Session, user, dispatched
):
    """The delivered chain is this account's version, not ``1 + len(segments)``.

    ``parts_override`` lets one connection publish a 3-part thread from a
    single-part canonical post. Counting segments read that abandoned chain as
    "1/1 parts published" and finalized it as 'published' — parts 2 and 3 were
    silently dropped and no failure was ever surfaced.
    """
    stalled = _stalled_row(
        db, user,
        parts_override=["a", "b", "c"],
        resolved_parts=[{"text": part, "media_ids": []} for part in ("a", "b", "c")],
    )

    scheduler_mod.check_due_posts()

    # Re-armed to 'pending', then claimed again by the same tick's dispatch pass.
    assert _mine(dispatched, stalled.id) == [str(stalled.id)]
    rearmed = _row(db, stalled.id)
    assert rearmed.status == "publishing"
    assert rearmed.published_at is None


def test_stuck_recovery_counts_the_effective_version_without_a_snapshot(
    db: Session, user, dispatched
):
    """Rows written before delivery snapshots existed carry ``resolved_parts`` NULL.

    The fallback must still resolve this connection's effective version — reading
    the canonical post would finalize the same truncated thread.
    """
    stalled = _stalled_row(db, user, parts_override=["a", "b", "c"], resolved_parts=None)

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, stalled.id) == [str(stalled.id)]
    rearmed = _row(db, stalled.id)
    assert rearmed.status == "publishing"
    assert rearmed.published_at is None


def test_stuck_recovery_finalizes_a_chain_that_really_did_finish(
    db: Session, user, dispatched
):
    """The other half of the branch: a complete chain is finalized, never re-posted."""
    stalled = _stalled_row(
        db, user, resolved_parts=[{"text": "only part", "media_ids": []}]
    )

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, stalled.id) == []
    finished = _row(db, stalled.id)
    assert finished.status == "published"
    assert finished.published_at is not None


# ─── stuck-post recovery: a long retry in flight is not a crash ──────────────


def _retrying_row(db: Session, user, *, retry_due: str) -> ScheduledPost:
    """A row whose 15-minute retry fired ``retry_due`` ago: 'publishing', its last
    write (the failure that set the retry) 15 minutes old, nothing live yet."""
    row = _due_row(db, user, status="publishing", retry_count=3)
    # One UPDATE: a second one would re-stamp updated_at through its onupdate.
    db.query(ScheduledPost).filter(ScheduledPost.id == row.id).update(
        {
            "updated_at": text("now() - interval '15 minutes'"),
            "next_retry_at": text(f"now() - interval '{retry_due}'"),
        },
        synchronize_session=False,
    )
    db.flush()
    return row


def test_stuck_recovery_leaves_a_retry_that_just_started(db: Session, user, dispatched):
    """The retry's own attempt writes nothing at entry, so the row looks stale the
    moment its ETA passes; re-dispatching it then would post the thread twice."""
    retrying = _retrying_row(db, user, retry_due="5 seconds")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, retrying.id) == []
    assert _status(db, retrying.id) == "publishing"


def test_stuck_recovery_rearms_a_retry_lost_past_the_threshold(
    db: Session, user, dispatched
):
    """A retry overdue by more than the threshold was lost: it is re-dispatched."""
    lost = _retrying_row(db, user, retry_due="11 minutes")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, lost.id) == [str(lost.id)]


def test_stuck_threshold_outlasts_one_publish_attempt():
    """Recovery waits the threshold past a retry's ETA; an attempt must end inside it."""
    from app.tasks.publisher.constants import PUBLISH_HARD_TIME_LIMIT

    assert scheduler_mod.STUCK_THRESHOLD.total_seconds() > PUBLISH_HARD_TIME_LIMIT


