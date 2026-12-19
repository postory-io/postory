"""Which failed delivery a later delivery to the same account replaced.

A delivery lives in one of two tables: ``scheduled_posts`` (a schedule) and
``publish_tasks`` (Publish now). A failure in either is *superseded* once the
same post reached the same account later — a schedule row that published, or a
direct publish that succeeded. A superseded failure is history, never work:
it does not keep its post in Scheduled, counts on no failure badge and offers
no Retry, because a retry posts the same content on that account a second time.

Two readers, one rule:

* a failed ``publish_tasks`` row (``publish/views.failure_groups``, the posts
  list's Failed tab, ``publish/batch``): ``live_task_failure_clause`` in SQL,
  ``scheduled_delivery_times`` + ``superseded_by_schedule`` in Python — a later
  attempt in its own table already supersedes it there;
* a failed ``scheduled_posts`` row (``post_status``, the Scheduled counts, the
  re-arm on reconnect, the wire's ``superseded``): ``superseded_clause``, the
  same comparison in SQL over both tables.

"Later" compares the delivery's moment with the moment the failed attempt
ran: a published schedule row's ``published_at`` (its ``updated_at`` where
unset), a succeeded direct publish's ``completed_at`` (its ``created_at`` where
unset, ``task_delivered_at``). A failed direct publish's attempt is its
``attempted_at`` (``task_attempt_time``), stamped by the dispatch and the batch
retry's re-arm (``publish/direct.rearm_publish_task``, which keeps
``created_at``, the per-cycle meter's stamp) and kept across that attempt's
Celery retries and parts — never ``attempt_started_at``, the reaper's clock that
every execution re-stamps.
A schedule row's attempt moment is
stored: ``scheduled_posts.attempted_at``, stamped by every claim into
``publishing`` (the scheduler's, Publish now's) and kept across that attempt's
Celery retries. The row's own times stay its floor — ``greatest(created_at,
least(scheduled_at, updated_at))``, the attempt time of a row with no stamp (old
rows, a row failed before any claim): a due row ran at its ``scheduled_at``, a
future row that failed early ran when it was last written, never before it
existed — so a stamp older than a re-time (claimed, failed, re-timed, failed
again by the dead-connection pass with no claim) never backdates the attempt.
The attempt time is the later of the two. A row re-timed after a delivery and
failed again is a new failure, never superseded by what went out before.

The failed row itself is kept — it is the record of the attempt.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy import and_, exists, func, not_, or_
from sqlalchemy.orm import Session, aliased

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost


def as_utc(value: datetime | None) -> datetime | None:
    """Timestamps are compared across two tables; some columns come back naive."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def delivered_at(sp=ScheduledPost):
    """SQL: the moment a published schedule row went out."""
    return func.coalesce(sp.published_at, sp.updated_at)


def attempted_at(sp=ScheduledPost):
    """SQL: the moment this row's last attempt ran (the module's rule).

    GREATEST skips a NULL stamp, leaving the floor."""
    return func.greatest(
        sp.attempted_at, sp.created_at, func.least(sp.scheduled_at, sp.updated_at)
    )


def attempt_time(row: ScheduledPost) -> datetime | None:
    """``attempted_at`` for a loaded row, in Python."""
    created = as_utc(row.created_at)
    moments = [as_utc(at) for at in (row.scheduled_at, row.updated_at) if at is not None]
    floor = created if not moments else (
        min(moments) if created is None else max(created, min(moments)))
    stamped = as_utc(row.attempted_at)
    if stamped is None or floor is None:
        return stamped or floor
    return max(stamped, floor)


def task_delivered_at(pt=PublishTask):
    """SQL: the moment a succeeded direct publish went out."""
    return func.coalesce(pt.completed_at, pt.created_at)


def task_delivered_time(row: PublishTask) -> datetime | None:
    """``task_delivered_at`` for a loaded row, in Python."""
    return as_utc(row.completed_at or row.created_at)


def task_attempt_time(row: PublishTask) -> datetime | None:
    """When this direct publish's current attempt began — a retry's re-arm, not
    the first try, and not a Celery retry or thread part of that attempt.

    ``attempted_at``, stamped by the dispatch and the re-arm alone.
    ``created_at`` for a row written before the column."""
    return as_utc(row.attempted_at or row.created_at)


def scheduled_delivery_times(
    db: Session, user_id, post_ids: set
) -> dict[tuple, datetime]:
    """``{(post_id, connection_id): latest publish time}`` for published rows.

    A scheduled delivery lives in a different table from a direct publish, so a
    post that later went out on its schedule never superseded the batch failure
    that preceded it: the "1 failed publish" badge stayed forever and its Retry
    posted the same content a second time.
    """
    if not post_ids:
        return {}
    rows = (
        db.query(
            ScheduledPost.post_id,
            ScheduledPost.social_connection_id,
            func.max(delivered_at()),
        )
        .filter(
            ScheduledPost.user_id == user_id,
            ScheduledPost.post_id.in_(post_ids),
            ScheduledPost.status == "published",
            ScheduledPost.social_connection_id.isnot(None),
        )
        .group_by(ScheduledPost.post_id, ScheduledPost.social_connection_id)
        .all()
    )
    return {
        (post_id, connection_id): as_utc(at)
        for post_id, connection_id, at in rows
        if at is not None
    }


def superseded_by_schedule(row: PublishTask, delivered: dict[tuple, datetime]) -> bool:
    """Whether a scheduled delivery landed on this target after the failure."""
    at = delivered.get((row.post_id, row.social_connection_id))
    ran = task_attempt_time(row)
    return at is not None and ran is not None and at > ran


def superseded_clause(sp=ScheduledPost):
    """SQL: this ``scheduled_posts`` row's (post, account) got a delivery after
    its attempt ran (``attempted_at``).

    Correlated to ``sp`` (the class, or an alias the caller queries). True for
    any status; pair it with ``status == 'failed'`` (``live_failure_clause``).
    A row with no account (NULL ``social_connection_id``) is never superseded.
    """
    later = aliased(ScheduledPost)
    ran = attempted_at(sp)
    return or_(
        exists().where(
            later.post_id == sp.post_id,
            later.social_connection_id == sp.social_connection_id,
            later.status == "published",
            delivered_at(later) > ran,
        ),
        exists().where(
            PublishTask.user_id == sp.user_id,
            PublishTask.post_id == sp.post_id,
            PublishTask.social_connection_id == sp.social_connection_id,
            PublishTask.status == "success",
            task_delivered_at() > ran,
        ),
    )


def live_failure_clause(sp=ScheduledPost):
    """SQL: a failed row that still needs the user — nothing replaced it."""
    return and_(sp.status == "failed", not_(superseded_clause(sp)))


def task_attempted_at(pt=PublishTask):
    """SQL: ``task_attempt_time`` — when a direct publish's current attempt began."""
    return func.coalesce(pt.attempted_at, pt.created_at)


def live_task_failure_clause(pt=PublishTask):
    """SQL: a failed Publish now that still needs the user.

    The one rule of the "N failed publishes" badge (``publish/views.failure_groups``),
    the posts list's Failed tab (``posts/delivery_tabs``), the Failed counts and
    the chat's search: the latest attempt at its (post, account) — by
    ``attempt_started_at``, then id, as the badge always read it — failed, not
    dismissed, its account still connected (a disconnect nulls the account), and
    no scheduled delivery to that account after it (``superseded_by_schedule``).
    A pending, publishing or successful later attempt replaces it.
    Correlated to ``pt`` (the class, or an alias the caller queries).
    """
    later = aliased(PublishTask)
    went_out = aliased(ScheduledPost)
    return and_(
        pt.status == "failed",
        pt.dismissed_at.is_(None),
        pt.social_connection_id.isnot(None),
        not_(exists().where(
            later.user_id == pt.user_id,
            later.post_id == pt.post_id,
            later.social_connection_id == pt.social_connection_id,
            or_(
                later.attempt_started_at > pt.attempt_started_at,
                and_(later.attempt_started_at == pt.attempt_started_at, later.id > pt.id),
            ),
        )),
        not_(exists().where(
            went_out.post_id == pt.post_id,
            went_out.social_connection_id == pt.social_connection_id,
            went_out.status == "published",
            delivered_at(went_out) > task_attempted_at(pt),
        )),
    )


def superseded_ids(db: Session, rows: Iterable[ScheduledPost]) -> set:
    """The ids of the failed rows among ``rows`` that a later delivery replaced.

    One query over the failed rows only; none when there are none.
    """
    ids = [row.id for row in rows if row.status == "failed"]
    if not ids:
        return set()
    return {
        row_id
        for (row_id,) in db.query(ScheduledPost.id).filter(
            ScheduledPost.id.in_(ids), superseded_clause()
        )
    }


def is_superseded(db: Session, sp: ScheduledPost) -> bool:
    """Whether this failed row is history: a later delivery replaced it."""
    if sp.status != "failed":
        return False
    return db.query(ScheduledPost.id).filter(
        ScheduledPost.id == sp.id, superseded_clause()
    ).first() is not None
