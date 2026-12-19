"""The floor between two replies on one X account, enforced where the send is.

Queueing replies a minute apart does not make them go out a minute apart.
``tasks/scheduler.py`` claims EVERY overdue row in one pass (``FOR UPDATE SKIP
LOCKED``, :405-432), so after a worker outage, a Celery backlog or ordinary
latency variance five queued replies are all overdue and all dispatch together —
the spacing the batch stamped evaporates. And the direct path had no
execution-time pace check at all, which is what item 0 of every batch and every
single-reply call goes through.

So the floor is enforced HERE, immediately before the platform call, by one gate
both publishers call: ``reply_pacing.reply_send_floor`` under
``locks.account_pace_lock``. A queue of replies then drains **about a minute
apart** — about, never exactly, because the beat's period, the worker's latency
and the check's own round trip all sit between the verdict and the send.

**This gate looks BACKWARD only** — at the replies already stamped at or before
``now``, never at what the account has queued for later. A forward
earliest-free-slot search here is a treadmill: it counts the row's own siblings
waiting in the future, so it answers "last queued sibling + 60 s", the gate
stamps that future instant onto the row, and that stamp then blocks every
sibling in turn. On 2026-09-20 that shipped, and a batch of five replies deferred
each other outward once per beat until ``MAX_DEFERS`` skipped all of them — item
0 of the batch deferred 299 seconds on its first check against replies that had
not been sent. ``check_reply_pace`` keeps the forward search, because a preflight
and a batch proposal do have to see the future; the send does not.

Two details are load-bearing.

* **``exclude_post_id`` is mandatory.** ``pacing.account_delivery_instants``
  reads a pending scheduled row at ``coalesce(published_at, scheduled_at)`` and a
  pending direct row at ``coalesce(completed_at, created_at)`` (``pacing.py``
  :136-150), so the row being published is its own instant and it is already in
  the past. Without self-exclusion an on-time reply with no siblings defers
  against itself, forever.
* **A pass writes a durable reservation and commits it under the lock.**
  ``account_pace_lock`` is ``pg_advisory_xact_lock`` — transaction-scoped, so it
  is released by the commit that ends the check, which happens BEFORE the
  network call to X. A second worker's check therefore runs while this send is
  still in flight and would read this row at its OLD timestamp and pass too.
  Moving the row's pacing timestamp to ``now`` under the lock is what makes
  every other worker count this delivery where it actually happens.

**Only an agent's replies are gated** — a row whose post carries a
``reply_to_platform_post_id`` and whose ``created_via`` is an agent's (``mcp``,
``api``: ``services.posts.provenance.is_agent_write``). Everything
else returns immediately: the web app keeps its own rules, and an ordinary post
is on ``pacing.py``'s budget, not this one.

**A defer is not a failure.** It spends no Celery retry, no credit and no
notification: a scheduled row goes back to ``pending`` at the new time and the
beat picks it up, a direct task re-dispatches its own call with a ``countdown``.
Only :data:`MAX_DEFERS` ends it — a backlog that cannot drain in about twenty
minutes surfaces as a skip WITH a notification, rather than as a row that
silently never sends.

**The duplicate-text rule is not re-run here.** ``reply_send_floor`` does not
scan copy at all, deliberately: that rule's remedy is to change the text, not to
wait, and a delivery already past preflight must not be deferred for 24 hours by
a rule no amount of waiting at this point can cure.

Inherited rather than introduced: a queued reply whose account is paused when it
comes due is permanently skipped and the user notified
(the grant check in ``scheduled.py``) — those rows never reach this gate.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from app.services.posts.provenance import is_agent_write

from .constants import get_logger

logger = get_logger()

#: How many times one row may be deferred before it is skipped instead. At the
#: 60-second floor that is about twenty minutes of waiting: long enough for an
#: ordinary backlog to drain, short enough that a pathological one becomes a
#: message to the user instead of a row nobody ever hears about again.
MAX_DEFERS = 20

#: What a paced-out row records in ``last_error``. Not a notification string —
#: that is :func:`_notify_skipped` — this is the line shown beside the delivery.
REPLY_PACE_SKIP_ERROR = (
    "Skipped: this account's replies were still too close together after a long "
    "wait, so this one was not sent."
)

#: Longer than ``MAX_DEFERS`` waits at the 60-second floor, so the counter
#: outlives the backlog it is counting and expires soon after.
_COUNTER_TTL = 3600


def is_gated(post, row) -> bool:
    """An agent's reply (AI app or API key), and nothing else."""
    if post is None or row is None:
        return False
    if not getattr(post, "reply_to_platform_post_id", None):
        return False
    return is_agent_write(getattr(row, "created_via", None))


def _counter_key(row) -> str:
    return f"reply-gate:defers:{row.id}"


def _count_defer(row) -> int:
    """Record this defer and answer how many this row has had.

    Neither delivery table has a column for it, and this is an operational
    guard rather than a correctness boundary, so the count lives beside the
    Celery broker instead of in a migration. Any Redis failure answers 0: a
    worker cannot run without Redis anyway, so failing open here costs a live
    queue nothing, and the alternative — skipping a deliverable reply because a
    counter could not be read — is worse.
    """
    from app.services.task_redis import get_redis

    try:
        client = get_redis()
        count = client.incr(_counter_key(row))
        client.expire(_counter_key(row), _COUNTER_TTL)
        return int(count)
    except Exception:  # noqa: BLE001 — see the docstring: the cap fails open
        logger.error(
            "Could not count reply-gate defers for %s", row.id, exc_info=True
        )
        return 0


def _clear_defers(row) -> None:
    """Forget a row's defers once it is cleared to send."""
    from app.services.task_redis import get_redis

    try:
        get_redis().delete(_counter_key(row))
    except Exception:  # noqa: BLE001 — the key expires on its own
        logger.debug("Could not clear reply-gate defers for %s", row.id)


def _stamp_pacing_time(row, at: datetime) -> None:
    """Move the row's own pacing instant to ``at``.

    ``pacing.account_delivery_instants`` reads a pending scheduled row at
    ``scheduled_at`` and a pending direct row at ``created_at``, so those two
    columns ARE the pacing timestamps and those two are what move. On
    ``publish_tasks`` that column is read elsewhere as a delivery time — the
    per-cycle meter window (``plan_limits/limits.py`` :292), the "delivered at"
    a card shows (``posts/serialize.py`` :88) — never as an immutable audit
    fact, and the move is forward, bounded by :data:`MAX_DEFERS` minutes, toward
    the moment the delivery actually happens.
    """
    from app.models.scheduled_post import ScheduledPost

    if isinstance(row, ScheduledPost):
        row.scheduled_at = at
    else:
        row.created_at = at


def reserve_or_defer(db, *, user_id, connection_id, post, row) -> Optional[datetime]:
    """``None`` means send now; a datetime means this row must wait until then.

    Either way the row's pacing timestamp is written and committed under the
    pace lock — ``now`` on a pass (the reservation the module docstring
    explains), the floor itself on a defer. Stamping a FUTURE instant is safe
    because ``reply_send_floor`` looks backward and cannot see it, and for a
    ``ScheduledPost`` it is what makes the beat re-claim the row when it may
    actually send instead of on every tick. What a defer then does to the row's
    status or its Celery job is the caller's, via :func:`gate_scheduled` /
    :func:`gate_direct`.

    No exception is caught here: the caller's failure handling records it and
    tells the user, which is what an unreadable pace check should do — never a
    silent send.
    """
    if not is_gated(post, row):
        return None

    from app.models.social_connection import SocialConnection
    from app.services.publish import reply_pacing
    from app.services.publish.locks import account_pace_lock

    conn = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id)
        .first()
    )
    if conn is None:
        # Nothing to pace against; the caller's own guards decide what a
        # delivery with no account does.
        return None

    now = datetime.now(timezone.utc)
    with account_pace_lock(db, user_id, connection_id):
        until = reply_pacing.reply_send_floor(
            db, conn, at=now, exclude_post_id=post.id
        )
        if until is not None:
            _stamp_pacing_time(row, until)
            db.commit()
            return until
        _stamp_pacing_time(row, now)
        db.commit()
    _clear_defers(row)
    return None


def gate_scheduled(db, sp, conn) -> Optional[dict]:
    """The scheduled publisher's call: ``None`` to go on, else the task result."""
    until = reserve_or_defer(
        db,
        user_id=sp.user_id,
        connection_id=sp.social_connection_id,
        post=sp.post,
        row=sp,
    )
    if until is None:
        return None
    if _count_defer(sp) > MAX_DEFERS:
        return _skip_scheduled(db, sp, conn)
    # Back to 'pending' at the new time — the beat claims it again when it is
    # due. The retry counter is untouched: a defer is not an attempt.
    sp.status = "pending"
    db.commit()
    logger.info(
        "Deferred scheduled reply %s to %s (reply pace)", sp.id, until.isoformat()
    )
    return {"status": "deferred", "detail": "reply pace", "next_allowed_at": until.isoformat()}


def gate_direct(task, db, post, row) -> Optional[dict]:
    """The direct publisher's call: ``None`` to go on, else the task result."""
    if row is None:
        # A legacy/session dispatch carries no meter row, so it carries no
        # provenance either and is never an AI app's reply.
        return None
    until = reserve_or_defer(
        db,
        user_id=row.user_id,
        connection_id=row.social_connection_id,
        post=post,
        row=row,
    )
    if until is None:
        return None
    if _count_defer(row) > MAX_DEFERS:
        return _skip_direct(db, row)
    countdown = max(0.0, (until - datetime.now(timezone.utc)).total_seconds())
    requeue_direct(task, countdown)
    logger.info(
        "Deferred direct reply %s by %.0fs (reply pace)", row.id, countdown
    )
    return {"status": "deferred", "detail": "reply pace", "next_allowed_at": until.isoformat()}


def requeue_direct(task, countdown: float) -> None:
    """Re-dispatch THIS execution's own call, ``countdown`` seconds from now.

    Not ``self.retry``: a defer is not a failure and must not spend one of the
    two retries a real platform error needs (``constants.MAX_RETRIES``). The
    arguments are the ones this execution was handed, so the re-dispatch is the
    same delivery — same ``PublishTask`` row, same idempotency key, same
    checkpoint — and not a second one.

    The reaper does not catch the row in between: every execution re-stamps
    ``attempt_started_at`` (``direct_setup._CLAIM_ATTEMPT_SQL``, which accepts a
    row already 'publishing'), so a wait of :data:`MAX_DEFERS` minutes taken a
    minute at a time never approaches its 600-second cutoff.
    """
    task.apply_async(
        args=list(task.request.args or ()),
        kwargs=dict(task.request.kwargs or {}),
        countdown=countdown,
    )


def _skip_scheduled(db, sp, conn) -> dict:
    from app.services.post_status import reconcile_post_scheduled_status

    sp.status = "skipped"
    sp.next_retry_at = None
    sp.last_error = REPLY_PACE_SKIP_ERROR
    db.commit()
    logger.warning(
        "Skipped scheduled reply %s: still paced out after %d defers",
        sp.id,
        MAX_DEFERS,
    )
    _notify_skipped(
        db,
        user_id=sp.user_id,
        post_id=sp.post_id,
        dedup_key=sp.id,
        grant_id=sp.mcp_grant_id,
        handle=getattr(conn, "platform_username", None),
        connection_id=sp.social_connection_id,
    )
    try:
        reconcile_post_scheduled_status(db, sp.post_id, lock=True)
    except Exception:
        logger.error(
            "Reconcile failed after a paced-out reply %s", sp.id, exc_info=True
        )
    return {"status": "skipped", "detail": "reply pace"}


def _skip_direct(db, row) -> dict:
    """'failed', because ``publish_tasks`` has no 'skipped' — and because only
    'failed' releases the plan slot a delivery that never happened must not
    keep. The user hears about it once, from :func:`_notify_skipped`; there is
    no FE poller to answer, since only an AI app's replies reach this gate."""
    from .settlement import record_publish_task_outcome

    from app.services import publish_failure_codes as failure_codes

    record_publish_task_outcome(
        db, row.id, "failed", REPLY_PACE_SKIP_ERROR,
        failure_code=failure_codes.REPLY_PACED,
    )
    logger.warning(
        "Skipped direct reply %s: still paced out after %d defers", row.id, MAX_DEFERS
    )
    _notify_skipped(
        db,
        user_id=row.user_id,
        post_id=row.post_id,
        dedup_key=row.id,
        grant_id=row.mcp_grant_id,
        handle=_handle(db, row.social_connection_id),
        connection_id=row.social_connection_id,
    )
    return {"status": "skipped", "detail": "reply pace"}


def _handle(db, connection_id) -> Optional[str]:
    if connection_id is None:
        return None
    from app.models.social_connection import SocialConnection

    return (
        db.query(SocialConnection.platform_username)
        .filter(SocialConnection.id == connection_id)
        .scalar()
    )


def _notify_skipped(db, *, user_id, post_id, dedup_key, grant_id, handle, connection_id=None) -> None:
    """Tell the user a queued reply was not sent. Never raises.

    Reuses the ``mcp_schedule_skipped`` TYPE — the same "a delivery an AI app
    queued did not go out" row the revoke/pause path writes — with this reason's
    own words, so the UI, the Telegram renderer and
    ``contracts/notification_types.json`` need nothing new. The CTA is the
    same same-origin path every post notification uses (``posts_list_post_path``).
    """
    try:
        from app.services import notifications
        from app.services.publish import notify
        from app.utils.posts_list_url import posts_list_post_path

        handle, prefix, who, _ = notify.account_of(db, connection_id, handle)
        notifications.upsert(
            db,
            user_id,
            type=notify.TYPE_SCHEDULE_SKIPPED,
            dedup_key=str(dedup_key),
            title=f"A reply to {who} was not sent",
            body=(
                "Postory keeps replies from one account about a minute apart, "
                "and this one was still waiting long after its turn. Open the "
                "post to send it yourself."
            ),
            data={
                "cta": posts_list_post_path(post_id),
                "post_id": str(post_id),
                "client_name": notify.client_name_for_grant(db, grant_id),
                "i18n": notifications.i18n(
                    "mcp_reply_paced", handle=handle or None, handle_prefix=prefix,
                ),
            },
        )
    except Exception:  # noqa: BLE001 — a notification never fails a delivery
        db.rollback()
        logger.error(
            "Failed to notify a paced-out reply skip (user=%s post=%s)",
            user_id,
            post_id,
            exc_info=True,
        )


__all__ = [
    "MAX_DEFERS",
    "REPLY_PACE_SKIP_ERROR",
    "gate_direct",
    "gate_scheduled",
    "is_gated",
    "requeue_direct",
    "reserve_or_defer",
]
