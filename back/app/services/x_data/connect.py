"""The connect-time refresh: the account's first refresh, free, on every network.

Since 2026-11-21 connecting an account runs the same refresh
a click does (``execute._execute``: 90 days of posts with counts, the profile
with its follower count, the last week's comments) with ``trigger="connect"``
and no hold, then builds the voice.

* **X** — this is the whole connect ingestion: the FastAPI BackgroundTask
  (``x_connector_ingest``) calls :func:`run_connect_ingestion`, which also lands
  the connection's connect state (``processing_status``/``processing_stage``)
  and writes ``last_posts``.
* **Threads / Bluesky / Instagram / Facebook** — their connect paths queue
  :func:`run_connect_refresh_task` behind the connect analysis, which lands the
  connection and its legacy caches; it runs :func:`run_connect_ingestion` for
  the archive only while the account never had a successful refresh, and the
  connection's state is not touched here.

The free refresh is the network account's, once per user, not the connection
row's: a disconnect deletes the row, so a
reconnect of an account that already had one — on any network, X included —
gets :class:`FreeRefreshUsed` and the user's next refresh costs 1 credit.

A page-0 ``UserUnavailable`` seconds after an X connect is often a passing
answer, not the account's: :func:`walk_posts` re-walks it once after:
data:`UNAVAILABLE_RETRY_DELAY_S` before the failure lands.

``execute`` re-exports every name here, so ``execute.run_connect_ingestion``
keeps working.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from sqlalchemy.orm import Session

from app.models.x_import import XImportRun
from app.services import connection_processing_issue as pi
from app.services.connection_processing_issue import Issue, clear_issue, set_issue

from . import never_posted, runs
from .page_types import USER_UNAVAILABLE

logger = logging.getLogger(__name__)

#: How long an X connect run waits before its one re-walk of a page-0
#: ``UserUnavailable``. Prod: walks 1 s and 11 s after the
#: connect got it, the same accounts walked fine 7 and 14 min later. A minute is
#: five times the latest failure seen yet keeps the wizard's spinner bearable; a
#: protected account pays it once before its true failure lands.
UNAVAILABLE_RETRY_DELAY_S = 60
#: The posts outcome's note on a walk that is that retry.
RETRIED_UNAVAILABLE = "retried_unavailable"


# --------------------------------------------------------------------------- #
# Connect
# --------------------------------------------------------------------------- #
class ConnectIngestionFailed(Exception):
    """A connect run could not START. ``str()`` is the user-facing reason.

    Raised instead of returning None so the caller
    (``x_connector_ingest.run_connect_ingestion_task``) can tell "somebody else
    is already ingesting this connection" (None) from "this connect failed and
    the user is looking at a spinner" — the funnel event and the row's
    ``processing_error`` are different in the two cases.
    """

    def __init__(self, message: str, *, code: str = "connect_run_refused") -> None:
        super().__init__(message)
        self.code = code


class FreeRefreshUsed(Exception):
    """The account already had its one free connect refresh.

    Only an account's first refresh at connect is free; every
    other one is 1 credit. Raised by :func:`run_connect_ingestion` before any
    run exists; on X the connection is already landed (``completed``) by then,
    so the user sees the ordinary account with its 1-credit refresh.
    """


async def run_connect_ingestion(
    db: Session, connection, *, first_only: bool = False,
) -> Optional[XImportRun]:
    """The connect-time refresh of ``connection``, run INLINE. Free.

    Returns None when a run is already active for the connection — a double
    callback must not double-fetch. Raises :class:`FreeRefreshUsed` when the
    account already had its free refresh (``refresh.free_refresh_used``): on
    another, deleted connection row of the same account always, and with
    ``first_only`` (every network but X) on this row too. That check reads
    under the connection fence the insert holds, so two connects racing cannot
    both pass it. Raises ``ConnectIngestionFailed`` when the run could not be
    created at all; on X the connection is already marked ``error`` by then.

    ``enqueue=False``: the caller is a background task that executes the run
    itself, so a queued worker must not race it on ``mark_running``.
    """
    from . import refresh
    from .execute import refresh_streams
    from .write_fence import lock_connection

    owner = _owner(db, connection)
    lands = connection.platform == "x"
    used = False
    try:
        # Reaping commits, which releases the fence: before it, as
        # `refresh.start_refresh` does.
        runs.fail_stale_runs(db, connection_id=connection.id)
        lock_connection(db, connection)
        used = refresh.free_refresh_used(db, connection)
        if used:
            db.rollback()  # releases the fence; nothing was written
        else:
            run = runs.create_run(
                db, connection=connection, actor=owner, kind="refresh", trigger="connect",
                enqueue=False, locked=True,
                result_json={"streams": list(refresh_streams(connection.platform, connection))},
            )
    except runs.ActiveRunConflict:
        if lands:
            _land_connect_refused_by_live_run(db, connection)
        else:
            db.rollback()  # releases a fence `first_only` took
        return None
    except Exception as exc:
        logger.error(
            "x_data: could not create the connect refresh for connection %s",
            connection.id, exc_info=True,
        )
        issue = _connect_refusal_reason(exc)
        if lands:
            connection.processing_status = "error"
            set_issue(connection, issue)
            connection.processing_stage = None
            db.commit()
        else:
            db.rollback()
        raise ConnectIngestionFailed(issue.text, code=type(exc).__name__) from exc

    if used:
        if lands:
            _land_free_refresh_used(db, connection)
        raise FreeRefreshUsed(str(connection.id))

    if lands:
        connection.processing_status = "processing"
        connection.processing_stage = "fetching_posts"
        clear_issue(connection)
        db.commit()

    if not runs.mark_running(db, run.id):
        # Somebody landed this row between the insert and here (a cancel, the
        # reaper). Report the row as it really is, never the pending snapshot.
        db.refresh(run)
        return run
    db.refresh(run)
    # Imported here, not at module level: `execute` re-exports this module's
    # names, and a module-level import in both directions is a cycle.
    from .execute import _execute

    # The RAW parser dicts of the posts walk, kept for X's `last_posts`.
    fetched: list[dict] = []
    await _execute(db, run, connection, collect_posts=fetched)
    db.refresh(run)
    if lands:
        _write_last_posts(db, connection, fetched=fetched)
    return run


async def walk_posts(db: Session, run: XImportRun, connection, walk):
    """``walk()`` — a refresh's posts walk — and, on an X connect, its one retry.

    The connect run (``trigger="connect"``) of an X account never refreshed
    successfully whose posts walk stopped on page 0 with ``UserUnavailable``
    waits :data:`UNAVAILABLE_RETRY_DELAY_S` and walks again, once; whatever the
    second walk brings lands as any walk would (``execute._land_failed``). The
    connection keeps its ``processing``/``fetching_posts`` state meanwhile, so
    Home and Channels show it loading, never the failure card. X's own truth
    skips the wait: a suspended or never-posted account (``never_posted``) lands
    at once. One run row, no webhook for the first try, nothing charged.
    """
    posts = await walk()
    if not await _transient_unavailable(db, run, connection, posts):
        return posts
    logger.info(
        "x_data: connect %s got a page-0 UserUnavailable; one retry in %ss",
        run.id, UNAVAILABLE_RETRY_DELAY_S,
    )
    db.commit()  # no transaction held open across the wait
    await asyncio.sleep(UNAVAILABLE_RETRY_DELAY_S)
    db.refresh(run)
    if run.cancel_requested:
        raise runs.XDataRunCancelled()
    posts = await walk()
    posts.notes.append(RETRIED_UNAVAILABLE)
    return posts


async def _transient_unavailable(db: Session, run: XImportRun, connection, posts) -> bool:
    """Whether ``posts`` is a connect walk's page-0 ``UserUnavailable`` worth one retry."""
    if run.trigger != "connect" or connection.platform != "x":
        return False
    if posts is None or posts.pages or posts.stop_reason != USER_UNAVAILABLE:
        return False
    from . import refresh

    if refresh.last_refresh(db, connection.id) is not None:
        return False
    return await never_posted.connect_truth(db, connection, run, [posts]) is None


def _land_connect_refused_by_live_run(db: Session, connection) -> None:
    """Release the connection when a connect is refused by another live run.

    ``upsert_x_connection``'s unhealthy branch and ``retry_x_analysis`` both set
    ``processing_status = "processing"`` and then schedule this ingestion. When
    an import (or an update, or a voice refresh) already owns the connection,
    ``create_run`` raises ``ActiveRunConflict``, this function's caller returns
    None, and nothing else resets the status — ``_finish`` lands it only for
    ``kind == "connect"``. The wizard and the connector card then sat on
    "Learning your voice" until the stale cutoff.

    A live CONNECT run is the one case that must be left alone: that is the
    double-callback contract this returns None for, and the other run will land
    the connection itself.
    """
    live = runs.active_run_for(db, connection.id)
    if live is not None and "connect" in (live.kind, live.trigger):
        return
    if connection.processing_status != "processing":
        return
    from .read import archive_is_empty

    if archive_is_empty(db, connection.id):
        # Nothing to show. `error` is what "Try again" needs to stay reachable.
        connection.processing_status = "error"
        set_issue(connection, Issue(
            pi.CONNECT_IMPORT_RUNNING,
            "A refresh is already running for this account. Wait for it to "
            "finish, then try again.",
        ))
    else:
        # The archive already holds this account's posts — whatever is running
        # is only adding to it, so the connection is usable now.
        connection.processing_status = "completed"
        clear_issue(connection)
    connection.processing_stage = None
    db.commit()


def _land_free_refresh_used(db: Session, connection) -> None:
    """Land an X connection whose free connect refresh was already used.

    Its connect path set ``processing``/``fetching_posts``; no run will land
    it, so it lands here as an ordinary account — ``completed``, no issue —
    whose next refresh is the paid one. A retry of it (``retry_x_analysis``
    on an empty archive) comes back here, never to a free walk.
    """
    connection.processing_status = "completed"
    connection.processing_stage = None
    clear_issue(connection)
    db.commit()


def _connect_refusal_reason(exc: Exception) -> Issue:
    """The issue the welcome wizard shows for a refused connect run."""
    from app.services.plan_limits import LimitExceeded
    from app.services.guest_guard_core import AtCapacity

    if isinstance(exc, AtCapacity):
        return Issue(
            pi.CONNECT_AT_CAPACITY, "X is temporarily unavailable. Please try again shortly."
        )
    if isinstance(exc, LimitExceeded):
        return Issue(pi.CONNECT_PLAN_LIMIT, getattr(exc, "upgrade_message", None) or str(exc) or (
            "This account cannot be analysed on your current plan."
        ))
    return Issue(
        pi.CONNECT_START_FAILED,
        "Could not start the first import for this account. Please try again.",
    )


def _owner(db: Session, connection):
    from app.models.user import User

    return db.query(User).filter(User.id == connection.user_id).one_or_none()


#: How many posts `last_posts` mirrors — one page's worth, as it always was.
LAST_POSTS_LIMIT = 20


def _write_last_posts(db: Session, connection, *, fetched: Optional[list] = None) -> None:
    """Mirror the newest posts into ``last_posts`` for the detail page and the audit.

    The RAW parser dicts the walk received, when we have them — newest-first,
    because the walk goes down from the head. Re-serialising the archive row
    instead (``content.serialize_post``) drops every key its readers ask for that
    is not a column: ``views_available``, ``is_repost``, ``author_username``,
    ``author_display_name``, ``is_thread_reply``, ``platform_label``,
    ``possibly_sensitive`` — so ``profile_audit/fetchers/x.py:normalize_post``
    read every connect-time post as view-less and unlabelled.

    The archive query stays as the fallback when the walk brought nothing (a
    reposter's head, a failed stream): lossy beats an empty array.
    """
    if fetched:
        connection.last_posts = [dict(item) for item in fetched[:LAST_POSTS_LIMIT]]
        db.commit()
        return

    from .read import serialize_post
    from app.models.x_import import XImportedPost

    rows = (
        db.query(XImportedPost)
        .filter(XImportedPost.social_connection_id == connection.id)
        .order_by(XImportedPost.posted_at.desc().nulls_last())
        .limit(LAST_POSTS_LIMIT)
        .all()
    )
    if not rows:
        return
    connection.last_posts = [serialize_post(row) for row in rows]
    db.commit()


async def run_connect_refresh_task(connection_id) -> None:
    """BackgroundTask: the free connect refresh of a Threads, Bluesky,
    Instagram or Facebook account.

    Queued by their connect, reconnect and retry paths right AFTER the connect
    analysis (``BackgroundTasks`` run in order), so the archive, the follower day
    row and the comments land behind the card the analysis already filled. Owns
    its session. Free only as the account's FIRST successful refresh, on every
    path (``run_connect_ingestion(first_only=True)``, checked under the
    connection fence): a reconnect, retry or disconnect-and-reconnect of an
    account that was ever refreshed is no free refresh — the user refreshes.
    Never raises: the connection's state is the analysis's, not this run's.
    """
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.services.networks.registry import supports

    db = SessionLocal()
    try:
        connection = db.query(SocialConnection).filter(SocialConnection.id == connection_id).first()
        # Free only where Postory reads the archive itself; X's walk is paid
        # X API reads, and its connect runs its own import.
        if connection is None or connection.platform == "x" or not supports(connection.platform, "archive"):
            return
        await run_connect_ingestion(db, connection, first_only=True)
    except FreeRefreshUsed:
        logger.info("x_data: connect refresh skipped for %s: its free refresh was used", connection_id)
    except ConnectIngestionFailed as exc:
        logger.warning("x_data: connect refresh refused for %s: %s (%s)", connection_id, exc, exc.code)
    except Exception:
        db.rollback()
        logger.error("x_data: connect refresh failed for %s", connection_id, exc_info=True)
    finally:
        db.close()
