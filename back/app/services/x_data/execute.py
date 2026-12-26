"""Executing one refresh run: what it fetches and how it lands.

One refresh of one connected account fetches, in this order:

1. **posts** of the last :data:`REFRESH_DAYS` days, newest first, at most
   :data:`REFRESH_MAX_POSTS` looked at, with their counts — new rows saved,
   held rows' counts re-read (``walk._walk_stream`` with ``window_since``, the
   metrics refresh's walk). Rows the network no longer shows inside the walked
   stretch are pruned (``prune``: X by its ids; Threads and Bluesky by date,
   only when the walk read the whole window).
2. **profile** with its follower count (``refresh_profile.read_profile``).
3. **comments** — replies other people left under the posts of the last
   ``received_anchors.DEFAULT_WINDOW_DAYS`` days (``received_stream.walk_received``,
   anchored on posts only; the user's own answers are read off the same comment
   pages, so "answered" keeps working without a walk of their replies timeline).

**Provider ceilings.** X: :data:`X_POSTS_MAX_REQUESTS` timeline pages + one
search + at most 40 conversations, a few comment pages each, in
the worst case (a real one takes 1-2 pages each; ``x_read_capacity`` stops a
refresh while X limits reads). Threads and Instagram, whose counts
cost a call per post (``pages_platform.per_post_insights``): insights are read
for every post younger than :data:`INSIGHTS_FRESH_DAYS` days; an older post's
are re-read once every :data:`INSIGHTS_OLD_EVERY` (a run that did so carries
:data:`OLD_INSIGHTS_READ`), and in between it keeps its stored counts. A post
whose insights read fails keeps the archive's counts, never a 0. A Facebook Page's
counts ride on its list call. Bluesky has no views.

**Landing** is always ``finalize_run``: the whole hold when the posts AND the
profile landed (``delivered``; comments that failed land ``partial`` and still
charge), else 0 and ``failed`` — a failed walk, a dead token, a cancel, a
profile that did not come (``_land_undelivered``): only a delivered run is a
successful refresh to the cache clock and every reader of it.

The connect-time refresh (``trigger="connect"``) is the same run, free; only it
touches the voice (``_finish``) and, on X, lands the connection's connect state
(``walk._lands_connection``). A paid refresh never calls a model.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.x_import import XImportedPost, XImportRun
from app.services import connection_processing_issue as pi
from app.services.connection_processing_issue import Issue, clear_issue, set_issue

# `execute.pages` is a test seam.
from . import (  # noqa: F401
    never_posted, pages, platform_run, received_stream, refresh_profile, runs, voice,
)
from .classify import RECEIVED_STREAM, refresh_streams  # noqa: F401 — `execute.refresh_streams` callers
from .pages_platform import REPLY_PERMISSION_MISSING, per_post_insights
from .walk import (  # noqa: F401 — `execute.<name>` stays the one import
    StreamOutcome,
    _lands_connection,
    _walk_stream,
)

logger = logging.getLogger(__name__)

#: How far back a refresh reads the account's posts.
REFRESH_DAYS = 90
#: The most posts one refresh looks at inside that window.
REFRESH_MAX_POSTS = 200
#: X timeline pages one refresh may spend on posts (~15 originals a
#: page): 200 posts, with the comment walks, inside the ~40-call ceiling.
X_POSTS_MAX_REQUESTS = 14
#: Posts younger than this get their insights read on every refresh (where a
#: post's counts cost a call: ``pages_platform.per_post_insights``).
INSIGHTS_FRESH_DAYS = 30
#: An older post's counts are re-read at most this often.
INSIGHTS_OLD_EVERY = timedelta(days=1)
#: The ``result_json`` mark of a refresh that re-read older posts' insights.
OLD_INSIGHTS_READ = "old_insights_read"

#: The streams a refresh walks, in walk order, per platform.
_POSTS = "posts"

_CANCELLED = Issue(pi.CONNECT_CANCELLED, "The first import was cancelled.")
_UNAVAILABLE = (
    "X isn't showing this account's posts publicly — it may be protected or "
    "restricted.",
    "X isn't showing this account's posts publicly — it may be protected or "
    "restricted.",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# One run
# --------------------------------------------------------------------------- #
async def run_x_data_run(db: Session, run_id) -> None:
    """Execute one run end-to-end. Every exit lands the row."""
    run = db.query(XImportRun).filter(XImportRun.id == run_id).one_or_none()
    if run is None:
        logger.info("run_x_data_run: run %s no longer exists, skipping", run_id)
        return
    if run.status in runs.TERMINAL_STATUSES:
        return
    if run.kind != "refresh":
        # A retired kind still queued at deploy, or a run another worker
        # executes itself (`voice`): nothing here may walk it.
        if run.kind != "voice":
            runs.finalize_run(
                db, run_id, status="failed", error_code="retired",
                error_message="This kind of run is retired.",
            )
        return
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == run.social_connection_id)
        .one_or_none()
    )
    if not platform_run.walkable(connection):
        runs.finalize_run(
            db, run_id, status="failed", error_code="internal",
            error_message="The connection was removed before this run could start.",
        )
        return
    if not runs.mark_running(db, run_id):
        return
    db.refresh(run)
    if await platform_run.land_if_token_dead(db, run_id, connection):
        return
    await _execute(db, run, connection)


def _kept_counts(db: Session, connection, now: datetime) -> Optional[dict]:
    """``{post id: counts}`` an older post keeps this time, or None.

    Where a post's counts cost a call (Threads, Instagram), a post older than
    :data:`INSIGHTS_FRESH_DAYS` days keeps its stored counts (no insights call)
    while a refresh that actually re-read them — marked
    :data:`OLD_INSIGHTS_READ`, landed ``completed``/``partial`` — started within
    :data:`INSIGHTS_OLD_EVERY`. None: this refresh re-reads them (and carries the
    mark). Any refresh alone is no proof: one that kept the counts would extend
    the window forever under refreshes within each day.
    """
    if not per_post_insights(connection.platform):
        return None
    recent = (
        db.query(XImportRun.id)
        .filter(
            XImportRun.social_connection_id == connection.id,
            XImportRun.kind == "refresh",
            XImportRun.status.in_(("completed", "partial")),
            XImportRun.started_at >= now - INSIGHTS_OLD_EVERY,
            XImportRun.result_json.contains({OLD_INSIGHTS_READ: True}),
        )
        .first()
    )
    if recent is None:
        return None
    rows = (
        db.query(
            XImportedPost.platform_post_id, XImportedPost.views, XImportedPost.likes,
            XImportedPost.replies, XImportedPost.reposts, XImportedPost.quotes,
        )
        .filter(
            XImportedPost.social_connection_id == connection.id,
            XImportedPost.provisional.is_(False),
            XImportedPost.posted_at < now - timedelta(days=INSIGHTS_FRESH_DAYS),
            XImportedPost.posted_at >= now - timedelta(days=REFRESH_DAYS),
        )
        .all()
    )
    return {
        str(pid): {"views": v, "likes": lk, "replies": rp, "reposts": rs, "quotes": q}
        for pid, v, lk, rp, rs, q in rows
    }


def _covered_since(
    db: Session, run_id, posts: StreamOutcome, since: datetime, started: datetime,
) -> datetime:
    """Where this refresh's post history starts (``history_coverage.held_since``).

    The walk's proven floor when it proved one (``StreamOutcome.proven_since``,
    ``walk._proven_floor``): the window's start for a whole window, else the
    oldest own post a proven window end reached. Any other stop — the 200-post
    cap, the page cap, the provider wall, a failed page, a stalled cursor —
    covers only down to the oldest post the walk reached; a walk that reached
    none covers nothing (its start).
    """
    if posts is not None and posts.proven_since is not None:
        return posts.proven_since
    oldest = (
        db.query(func.min(XImportedPost.posted_at))
        .filter(XImportedPost.import_run_id == run_id)
        .scalar()
    )
    return max(oldest, since) if oldest is not None else started


def _everything_read(streams, posts: Optional[StreamOutcome], outcomes: list) -> bool:
    """Whether a refresh with no failed stream proves the card's "could not
    fetch" warning old: it read the posts and, where the network has comments,
    their walk landed ``complete`` and was not skipped — by the provider wall
    (no outcome at all) or a missing reply permission."""
    if posts is None:
        return False
    if RECEIVED_STREAM not in streams:
        return True
    comments = next((o for o in outcomes if o.stream == RECEIVED_STREAM), None)
    return (
        comments is not None
        and comments.status == "complete"
        and REPLY_PERMISSION_MISSING not in (
            comments.stop_reason, *comments.details.get("walks", {}).values(),
        )
    )


async def _execute(
    db: Session, run: XImportRun, connection, *, collect_posts: Optional[list] = None
) -> None:
    """Walk the refresh and land it.

    ``collect_posts`` is the X connect path's only extra: a list that receives
    the RAW parser dicts of the posts walk, for ``last_posts``
    (``connect._write_last_posts``).
    """
    # Read before the try: an expired/detached instance must not raise inside
    # the generic handler, which is the one place that has to land the row.
    run_id = run.id
    started = run.started_at or _now()
    since = started - timedelta(days=REFRESH_DAYS)
    is_x = connection.platform == "x"
    outcomes: list[StreamOutcome] = []
    profile_state = refresh_profile.FAILED
    posts: Optional[StreamOutcome] = None
    raw_posts: list = collect_posts if collect_posts is not None else []
    cancelled = False
    old_read = False
    streams = refresh_streams(connection.platform, connection)
    profile_only = not streams
    if profile_only and "user.info.stats" not in (connection.granted_scopes or "").split():
        runs.finalize_run(db, run_id, status="failed", error_code="scope_not_authorized",
                          error_message="Reconnect TikTok to refresh account statistics.")
        return
    try:
        if profile_only:
            if run.cancel_requested:
                raise runs.XDataRunCancelled()
            profile_state = await refresh_profile.read_profile(db, connection, None)
            db.refresh(run)
            cancelled = bool(run.cancel_requested)
        else:
            kept = _kept_counts(db, connection, started)
            old_read = kept is None and per_post_insights(connection.platform)
            posts = await walk_posts(db, run, connection, lambda: _walk_stream(
                db, run, connection, _POSTS,
                max_seen=REFRESH_MAX_POSTS, run_target=REFRESH_MAX_POSTS,
                max_requests=X_POSTS_MAX_REQUESTS if is_x else None,
                rewrite=True, window_since=since,
                collect=raw_posts,
                page_context=_page_context(db, connection, since, kept),
            ))  # an X connect's page-0 UserUnavailable is walked twice
            outcomes.append(posts)
            if posts.pages > 0:
                profile_state = await refresh_profile.read_profile(db, connection, posts)
            if (
                RECEIVED_STREAM in streams
                and posts.pages > 0
                and posts.stop_reason != "at_capacity"
            ):
                outcomes.append(await received_stream.walk_received(
                    db, run, connection,
                    run_target=REFRESH_MAX_POSTS, done_before=posts.seen,
                    timeline_items={_POSTS: raw_posts},
                ))
    except runs.XDataRunCancelled:
        cancelled = True
    except SoftTimeLimitExceeded:
        # The task's own partial/timeout landing keeps what was fetched.
        raise
    except Exception:
        logger.error("x_data: refresh %s failed while fetching", run_id, exc_info=True)
        # The session may sit in a FAILED transaction (a disconnect mid-walk
        # breaks the archive insert's foreign key): roll back, then re-read.
        db.rollback()
        try:
            db.refresh(run)
            cancelled = bool(run.cancel_requested)
        except Exception:
            logger.warning("x_data: could not re-read run %s after a failure", run_id)
        if not cancelled:
            runs.finalize_run(
                db, run_id, status="failed", error_code="internal",
                error_message="This refresh failed unexpectedly.",
                result_json={o.stream: o.as_json() for o in outcomes},
            )
            _fail_connect(db, connection, run, Issue(
                pi.CONNECT_FAILED, "The first import failed unexpectedly. Try again.",
            ))
            return

    result_json = {o.stream: o.as_json() for o in outcomes}
    result_json["profile"] = profile_state
    if old_read:
        result_json[OLD_INSIGHTS_READ] = True
    if profile_state == refresh_profile.FRESH and connection.followers_count is not None:
        # The count this refresh recorded: the run's receipt says it (Activity, the toast).
        result_json["followers"] = int(connection.followers_count)
    if cancelled:
        runs.finalize_run(
            db, run_id, status="cancelled", error_code="cancelled",
            error_message="Cancelled.", result_json=result_json,
        )
        _fail_connect(db, connection, run, _CANCELLED)
        return

    if not profile_only and (posts is None or posts.pages == 0):
        await _land_failed(db, run, connection, posts, result_json)
        return

    if posts is not None:
        result_json["covered_since"] = _covered_since(db, run_id, posts, since, started).isoformat()
    delivered = profile_state not in (refresh_profile.FAILED, refresh_profile.TOKEN_EXPIRED)
    if not delivered:
        await _land_undelivered(db, run, connection, profile_state, outcomes, result_json)
        return
    failed = [o for o in outcomes if o.status == "failed"]
    if failed:
        set_issue(connection, Issue(pi.CONNECT_STREAMS_FAILED, (
            f"Could not fetch {', '.join(o.stream for o in failed)} from "
            f"{platform_run.platform_name(connection.platform)} this time."
        )))
    elif (
        connection.processing_error_code == pi.CONNECT_STREAMS_FAILED
        and _everything_read(streams, posts, outcomes)
    ):
        clear_issue(connection)  # this refresh read what the last one could not
    # Posts landed but a later page or stream (comments) was refused for the
    # token: the connection still asks for a reconnect. The charge is unchanged.
    platform_run.mark_token_expired(db, connection, outcomes)
    complete = (
        not failed
        and all(o.status == "complete" for o in outcomes)
        and profile_state in (refresh_profile.FRESH, refresh_profile.MISSING)
    )
    runs.finalize_run(
        db, run_id, status="completed" if complete else "partial",
        result_json=result_json, delivered=True,
    )
    db.refresh(run)
    await _finish(db, connection, run)


async def _land_undelivered(
    db: Session, run, connection, profile_state: str, outcomes: list, result_json: dict,
) -> None:
    """Posts landed but the profile did not: the refresh did not deliver. 0 credits.

    Landed ``failed`` — never ``partial`` — because every reader of a refresh's
    success reads its status (``refresh.SUCCESS_STATUSES``): the hour's cache
    clock, the card's "Data refreshed", the chat's "refreshed", the free
    connect refresh's "first". A refresh the user was not charged for must not
    stop them retrying for an hour nor read as done. The posts it saved stay
    (as a cancel's do). Only Threads, Bluesky, Instagram and Facebook read a
    profile that can fail (X's rides on its timeline), so this never lands an
    X connect wizard; a connect run still fills a missing voice (``_finish``).
    """
    token = profile_state == refresh_profile.TOKEN_EXPIRED
    platform_run.mark_token_expired(db, connection, outcomes)
    name = platform_run.platform_name(connection.platform)
    words = (
        f"{name} needs to be reconnected before Postory can read this account's "
        "profile."
        if token else
        f"Could not read this account's profile from {name}."
    )
    runs.finalize_run(
        db, run.id, status="failed",
        error_code=platform_run.TOKEN_EXPIRED if token else "fetch_failed",
        error_message=words, result_json=result_json,
    )
    db.refresh(run)
    await _finish(db, connection, run)


def _page_context(db: Session, connection, since: datetime, kept: Optional[dict]) -> dict:
    """What a non-X page fetcher reads beyond the connection: the refresh window
    (no insights call for a post outside it), the counts older posts keep
    (``_kept_counts``) and, where a post's counts cost a call, the archive's
    counts a failed insights read keeps."""
    context: dict = {"window_since": since}
    if kept:
        context["kept_counts"] = kept
    if per_post_insights(connection.platform):
        context["stored_counts"] = _stored_counts(db, connection, since)
    return context


def _stored_counts(db: Session, connection, since: datetime) -> dict:
    """``{post id: {views, likes, replies, reposts, quotes}}`` the archive holds
    for the window: what a post keeps when its insights read fails
    (``pages_instagram.attach_insights`` reads views/reposts,
    ``pages_threads._attach_insights`` all five)."""
    rows = (
        db.query(
            XImportedPost.platform_post_id, XImportedPost.views, XImportedPost.likes,
            XImportedPost.replies, XImportedPost.reposts, XImportedPost.quotes,
        )
        .filter(
            XImportedPost.social_connection_id == connection.id,
            XImportedPost.provisional.is_(False),
            XImportedPost.posted_at >= since,
        )
        .all()
    )
    return {
        str(pid): {"views": v, "likes": lk, "replies": rp, "reposts": rs, "quotes": q}
        for pid, v, lk, rp, rs, q in rows
    }


async def _land_failed(db: Session, run, connection, posts, result_json: dict) -> None:
    """No posts page landed: the account's truth, a dead token, or unreachable. 0 credits."""
    failed = [posts] if posts is not None else []
    truth = await never_posted.connect_truth(db, connection, run, failed)
    if truth == never_posted.EMPTY:
        # X's /2/users says 0 posts and none are archived: an empty account,
        # not a failure. Nothing to charge for.
        if posts is not None:
            posts.notes.append("never_posted")
            result_json[posts.stream] = posts.as_json()
        runs.finalize_run(db, run.id, status="completed", result_json=result_json)
        connection.last_posts = []
        db.refresh(run)
        await _finish(db, connection, run)
        return
    if truth == never_posted.SUSPENDED:  # X's typed 403
        code, words = never_posted.ACCOUNT_SUSPENDED, never_posted.SUSPENDED_WORDS
    else:
        code, words = platform_run.failure_words(db, connection, failed, _UNAVAILABLE)
    runs.finalize_run(
        db, run.id, status="failed", error_code=code, error_message=words[0],
        result_json=result_json,
    )
    _fail_connect(db, connection, run, Issue(f"connect_{code}", words[1]))


def _fail_connect(db: Session, connection, run: XImportRun, issue: Issue) -> None:
    """Land the CONNECTION when X's connect-time refresh does not finish.

    Every non-success exit has to write this, or the welcome wizard sits on
    ``processing`` until the 15-minute reaper. A run whose connection the FK
    already nulled (disconnected mid-walk), or a row another session changed,
    has nothing left to land.
    """
    if not _lands_connection(run, connection) or run.social_connection_id is None:
        return
    from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

    connection.processing_status = "error"
    set_issue(connection, issue)
    connection.processing_stage = None
    try:
        db.commit()
    except (StaleDataError, ObjectDeletedError):
        logger.info(
            "x_data: connection %s vanished before its connect landing could be written",
            run.social_connection_id,
        )
        db.rollback()


async def _finish(db: Session, connection, run: XImportRun) -> None:
    """The voice after a CONNECT landing, then X's connect state.

    Only the connect refresh touches the voice (a paid
    refresh brings data, a voice rebuild is its own 1-credit run,
    ``refresh.start_paid_run(kind="voice")``). X's connect rebuilds it
    (``force=True``: it is X's whole connect); a Threads/Bluesky connect analysis
    has just built it with the bio, so theirs only fills a missing one.
    """
    lands = _lands_connection(run, connection)
    if lands:
        connection.processing_stage = "analyzing_style"
        db.commit()
    if run.trigger == "connect":
        try:
            await voice.refresh_voice_if_due(db, connection, force=lands)
        except Exception:
            logger.error(
                "x_data: voice refresh failed for connection %s", connection.id, exc_info=True
            )
            db.rollback()
    if lands:
        connection.processing_stage = "building_voice"
        connection.processing_status = "completed"
        connection.posts_fetched_count = run.new_posts
        connection.replies_fetched_count = run.new_replies
        db.commit()


# --------------------------------------------------------------------------- #
# Connect — re-exported, not defined here
# --------------------------------------------------------------------------- #
# Imported at the BOTTOM because `connect.run_connect_ingestion` calls `_execute`
# above: a module-level import in both directions is a cycle, so `connect`
# imports this module lazily inside that one function and this line closes the
# loop after `_execute` exists. `execute.run_connect_ingestion` is what
# `x_connector_ingest` and the tests import.
from .connect import (  # noqa: E402,F401
    LAST_POSTS_LIMIT,
    ConnectIngestionFailed,
    FreeRefreshUsed,
    _connect_refusal_reason,
    _land_connect_refused_by_live_run,
    _owner,
    _write_last_posts,
    run_connect_ingestion,
    walk_posts,
)
