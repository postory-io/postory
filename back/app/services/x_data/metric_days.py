"""The one writer of the daily metric history (``models/metric_day.py``).

Numbers land in three kinds of places, and each calls in here — no new provider
call, no credit:

* **a run lands** — ``run_state.finalize_run`` (import, update, metrics refresh,
  per-post walks; every platform) and ``scan_hook._land_counts`` (a scan inserts
  an already-completed run and never passes through ``finalize_run``) call
  :func:`snapshot_run`. Every archive row whose counts a run wrote carries that
  run in ``import_run_id`` (``metrics_refresh.metrics_set``, the scan's
  ``stamp_run_id``), so the run's rows ARE what it observed;
* **a follower count is read** — every writer of ``social_connections.
  followers_count`` goes through :func:`record_followers`, which sets the
  connection's counts and writes the account's day row.

The day is the observation's UTC date (a run's ``started_at``, which is also
what ``metrics_as_of`` names). A second observation the same day updates that
row; an observation older than the stored one fills only what the row lacks.
Only values actually read are written: a NULL never overwrites a stored count,
Bluesky's views are NULL (it has none), and a Threads post from before Meta's
insights start (``pages_threads.INSIGHTS_START``) has no counts to keep.
Placeholders (provisional rows, legacy stubs) carry no counts and are skipped.

Bookkeeping on a landing path: nothing here raises into its caller. Each write
runs in a SAVEPOINT so a failure cannot abort the caller's transaction.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Iterable, Optional, Union
from uuid import UUID

from sqlalchemy import case, event, func, literal, null, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import NoInspectionAvailable
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import Session, object_session

from app.models.metric_day import AccountMetricDay, PostMetricDay
from app.models.social_connection import SocialConnection
from app.models.x_import import XImportedPost, XImportedReply, XImportRun

logger = logging.getLogger(__name__)

POST_COUNTS = ("likes", "reposts", "replies", "quotes", "views")
ACCOUNT_COUNTS = ("followers_count", "following_count", "posts_count")
_STREAMS = (("posts", XImportedPost), ("replies", XImportedReply))
#: Where a transient connection's first reading waits for its INSERT.
_PENDING = "metric_days_pending_account"
#: "Not passed" for :func:`record_followers` — distinct from a None that was read.
_UNSET = object()


def _utc(moment: Optional[datetime]) -> datetime:
    if moment is None:
        return datetime.now(timezone.utc)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _latest_wins_set(table, excluded, columns: Iterable[str]) -> dict:
    """``DO UPDATE`` set: the newer observation wins per column, NULL never overwrites."""
    newer = excluded.observed_at >= table.c.observed_at
    out = {
        col: case(
            (newer, func.coalesce(excluded[col], table.c[col])),
            else_=func.coalesce(table.c[col], excluded[col]),
        )
        for col in columns
    }
    out["observed_at"] = func.greatest(table.c.observed_at, excluded.observed_at)
    return out


# --------------------------------------------------------------------------- #
# Post days — from a landed run
# --------------------------------------------------------------------------- #
def _post_rows_select(model, stream: str, run, platform: str, observed: datetime):
    from .pages_threads import INSIGHTS_START  # the one literal of Meta's start

    views = null() if platform == "bluesky" else model.views
    where = [
        model.social_connection_id == run.social_connection_id,
        model.import_run_id == run.id,
        model.provisional.is_(False),
    ]
    if platform == "threads":
        start = datetime.combine(INSIGHTS_START, datetime.min.time(), tzinfo=timezone.utc)
        where.append(func.coalesce(model.posted_at, literal(start)) >= start)
    return select(
        func.gen_random_uuid(),
        model.user_id,
        model.social_connection_id,
        literal(stream),
        model.platform_post_id,
        literal(observed.date()),
        model.posted_at,
        model.likes,
        model.reposts,
        model.replies,
        null() if platform == "tiktok" else model.quotes,
        views,
        literal(observed),
    ).where(*where)


def _post_upsert(model, stream: str, run, platform: str, observed: datetime):
    table = PostMetricDay.__table__
    cols = [
        "id", "user_id", "social_connection_id", "stream", "platform_post_id", "day",
        "posted_at", *POST_COUNTS, "observed_at",
    ]
    stmt = pg_insert(table).from_select(
        cols, _post_rows_select(model, stream, run, platform, observed)
    )
    set_ = _latest_wins_set(table, stmt.excluded, POST_COUNTS)
    set_["posted_at"] = func.coalesce(stmt.excluded.posted_at, table.c.posted_at)
    return stmt.on_conflict_do_update(constraint="uq_post_metric_days_post_day", set_=set_)


def snapshot_run(db: Session, run_id) -> int:
    """Write a day row for every archive row ``run_id`` wrote counts into.

    Returns the rows written (0 on any failure, logged). Does not commit: the
    caller's next commit carries it.
    """
    try:
        run = db.get(XImportRun, run_id)
        if run is None or run.social_connection_id is None:
            return 0
        platform = db.execute(
            select(SocialConnection.platform).where(
                SocialConnection.id == run.social_connection_id
            )
        ).scalar()
        observed = _utc(run.started_at)
        written = 0
        with db.begin_nested():
            for stream, model in _STREAMS:
                result = db.execute(_post_upsert(model, stream, run, platform, observed))
                written += max(result.rowcount or 0, 0)
        return written
    except Exception:
        logger.error("x_data: metric days snapshot failed for run %s", run_id, exc_info=True)
        return 0


# --------------------------------------------------------------------------- #
# Account days — from a follower count read
# --------------------------------------------------------------------------- #
def _account_upsert(values: dict):
    table = AccountMetricDay.__table__
    stmt = pg_insert(table).values(id=func.gen_random_uuid(), **values)
    return stmt.on_conflict_do_update(
        constraint="uq_account_metric_days_connection_day",
        set_=_latest_wins_set(table, stmt.excluded, ACCOUNT_COUNTS),
    )


def _account_values(connection, counts: dict, observed: datetime) -> dict:
    return {
        "user_id": connection.user_id,
        "social_connection_id": connection.id,
        "day": observed.date(),
        "observed_at": observed,
        **counts,
    }


def record_followers(
    connection,
    count=_UNSET,
    observed_at: Optional[datetime] = None,
    *,
    following=_UNSET,
    posts=_UNSET,
) -> None:
    """THE setter of a connection's audience counts, and its day row.

    Each count PASSED is set on the connection as given — ``followers_count``,
    ``following_count``, ``tweet_count``; a None the caller passes is stored as
    None (X's /2/users without a count means "unknown", and the X analysis reads
    it so), one it leaves out keeps the stored value. The account's row for
    ``observed_at``'s UTC day (now when omitted) gets only the values actually
    read: a None never reaches it. Written in the connection's session; does not
    commit. A connection not yet inserted (a new connect) gets its row in the
    same flush that inserts it.
    """
    passed = {
        key: (attr, value)
        for key, attr, value in (
            ("followers_count", "followers_count", count),
            ("following_count", "following_count", following),
            ("posts_count", "tweet_count", posts),
        )
        if value is not _UNSET
    }
    for attr, value in passed.values():
        setattr(connection, attr, value)
    counts = {key: int(value) for key, (_, value) in passed.items() if value is not None}
    if not counts:
        return
    observed = _utc(observed_at)
    try:
        state = inspect(connection)
    except NoInspectionAvailable:
        return  # not a mapped row (a test double): nothing to record against
    session = object_session(connection)
    if state.persistent and session is not None:
        try:
            with session.begin_nested():
                session.execute(_account_upsert(_account_values(connection, counts, observed)))
        except Exception:
            logger.error(
                "x_data: account metric day failed for connection %s", connection.id, exc_info=True
            )
        return
    if not state.has_identity:
        # Kept on the instance; ``_write_pending_account_day`` writes it on INSERT.
        state.info[_PENDING] = (counts, observed)


@event.listens_for(SocialConnection, "after_insert")
def _write_pending_account_day(mapper, connection, target) -> None:
    pending = inspect(target).info.pop(_PENDING, None)
    if not pending:
        return
    counts, observed = pending
    try:
        with connection.begin_nested():
            connection.execute(_account_upsert(_account_values(target, counts, observed)))
    except Exception:
        logger.error(
            "x_data: account metric day failed for new connection %s", target.id, exc_info=True
        )


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #
def history_since(
    db: Session,
    connection_ids: Union[UUID, str, Iterable[Union[UUID, str]]],
    *,
    account: bool = False,
) -> Optional[date]:
    """The first day with a history row for these connections; None before any.

    Post days by default; ``account=True`` reads the follower history.
    """
    if isinstance(connection_ids, (UUID, str)):
        connection_ids = [connection_ids]
    ids = list(connection_ids)
    if not ids:
        return None
    model = AccountMetricDay if account else PostMetricDay
    return db.execute(
        select(func.min(model.day)).where(model.social_connection_id.in_(ids))
    ).scalar()


__all__ = [
    "ACCOUNT_COUNTS",
    "POST_COUNTS",
    "history_since",
    "record_followers",
    "snapshot_run",
]
