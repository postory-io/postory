"""The Threads background analysis run: fetch, enrich, embed, persist.

``run_threads_background_analysis`` reads its fetchers and the enrichment
helper from THIS module's namespace at call time, so a test fakes
``fetch_threads_*`` here (``app.services.connectors.background_analysis``);
the LLM call itself is faked in ``connectors.analysis``.
"""

import asyncio
import logging
from datetime import datetime, timezone
from uuid import UUID

import httpx

from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.services import connection_processing_issue as pi
from app.services.analytics import capture as analytics_capture
from app.services.connection_analysis_reaper import mark_analysis_interrupted
from app.services.connection_processing_issue import Issue, set_internal, set_issue
from app.services.connectors.analysis import (
    await_with_heartbeat,
    connection_vanished,
    enrich_bio_best_effort,
)
from app.services.connectors.errors import (
    THREADS_API_BASE,
    ThreadsTokenExpired,
    _threads_oauth_error_code,
)
from app.services.x_data.metric_days import record_followers
from app.services.connectors.threads_fetch import (
    fetch_threads_followers_count,
    fetch_threads_posts_and_insights,
    fetch_threads_replies,
)

logger = logging.getLogger(__name__)

_TOKEN_EXPIRED = Issue(
    pi.THREADS_TOKEN_EXPIRED,
    "Threads authorization expired. Please reconnect your account.",
)
_FOLLOWERS_STALE = Issue(
    pi.THREADS_FOLLOWERS_STALE,
    "Could not refresh your Threads follower count. "
    "Follower-based numbers, like engagement rate, may be out of date.",
)


async def run_threads_background_analysis(
    user_id: UUID,
    connection_id: UUID,
    *,
    skip_profile_fetch: bool = False,
    skip_enrichment: bool = False,
    capture_analytics: bool = False,
) -> dict[str, str] | None:
    """Background task: fetch posts, run LLM analysis, save results.

    ``capture_analytics=True`` emits the ``connection_analysis_*`` analytics
    events. Only the connect/retry paths set it — other callers reuse this
    runner and must not count as a new connection.

    ``skip_profile_fetch=True`` skips the ``GET /me`` profile re-fetch — used by
    ``connect_threads``, which already fetched the profile during the token
    exchange. The follower-count fetch + ``profile_refreshed_at`` stamp still run
    (followers aren't returned by the token-exchange /me call).

    ``skip_enrichment=True`` keeps the live profile/posts/replies refresh but
    omits bio rewriting and post embeddings, for a caller that needs only the
    fresh account-data snapshot.
    """
    db = SessionLocal()
    replies_task: asyncio.Future | None = None
    try:
        connection = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == connection_id)
            .first()
        )
        if not connection or not connection.access_token:
            logger.error("Background analysis: connection %s not found", connection_id)
            return
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_started",
                properties={"platform": "threads", "connection_id": str(connection_id)},
            )

        def _capture_terminal(event: str, **props) -> None:
            # Every return path must emit exactly one terminal event, or the
            # funnel shows a started-but-never-finished run that did finish.
            if capture_analytics:
                analytics_capture(
                    distinct_id=user_id,
                    event=event,
                    properties={
                        "platform": "threads",
                        "connection_id": str(connection_id),
                        **props,
                    },
                )

        # Lazy-refresh the long-lived token before hitting Threads. If the
        # connection is unrecoverable, surface a friendly error and bail —
        # don't waste API calls on a corpse.
        from app.services.token_refresh import ensure_threads_token_fresh

        if not await ensure_threads_token_fresh(connection, db):
            connection.processing_status = "error"
            set_issue(connection, _TOKEN_EXPIRED)
            connection.processing_stage = None
            db.commit()
            _capture_terminal("connection_analysis_failed", error="threads_token_expired")
            return {"profile_status": "failed"}

        freshness_warnings: list[Issue] = []

        # Refresh profile (username, avatar, bio, verified). connect_threads
        # passes skip_profile_fetch=True since the token exchange already fetched
        # /me — skipping avoids a redundant call right after connecting.
        if not skip_profile_fetch:
            try:
                async with httpx.AsyncClient() as client:
                    profile_resp = await client.get(
                        f"{THREADS_API_BASE}/me",
                        params={
                            "fields": "id,username,name,threads_profile_picture_url,threads_biography,is_verified",
                            "access_token": connection.access_token,
                        },
                    )
                    if profile_resp.status_code == 200:
                        p = profile_resp.json()
                        if p.get("username"):
                            connection.platform_username = p.get("username")
                        if p.get("name"):
                            connection.platform_display_name = p.get("name")
                        if p.get("threads_profile_picture_url"):
                            connection.platform_avatar_url = p.get("threads_profile_picture_url")
                        connection.verified_type = "blue" if p.get("is_verified") else None
                        if p.get("threads_biography") is not None:
                            connection.bio = p.get("threads_biography")
                    elif _threads_oauth_error_code(profile_resp) in (102, 190):
                        connection.token_status = "expired"
                        connection.processing_status = "error"
                        set_issue(connection, _TOKEN_EXPIRED)
                        connection.processing_stage = None
                        db.commit()
                        _capture_terminal(
                            "connection_analysis_failed", error="threads_token_expired"
                        )
                        return {"profile_status": "failed"}
            except Exception:
                logger.warning("Failed to refresh Threads profile for connection %s", connection_id)

        # Persist follower count + stamp the refresh time so the detail/insights
        # page reads the count from the DB (no live call there). Threads /me
        # doesn't expose followers — it comes from the user-insights endpoint.
        # Keep the cached count on a transient failure, but report that it was
        # not refreshed: per-follower engagement rates read it.
        profile_status = "failed"
        if connection.platform_user_id:
            try:
                fc = await fetch_threads_followers_count(
                    connection.access_token, connection.platform_user_id
                )
            except ThreadsTokenExpired:
                connection.token_status = "expired"
                connection.processing_status = "error"
                set_issue(connection, _TOKEN_EXPIRED)
                connection.processing_stage = None
                db.commit()
                _capture_terminal(
                    "connection_analysis_failed", error="threads_token_expired"
                )
                return {"profile_status": "failed"}
            if fc is not None:
                record_followers(connection, fc)
                profile_status = "fresh"
            else:
                freshness_warnings.append(_FOLLOWERS_STALE)
        else:
            freshness_warnings.append(_FOLLOWERS_STALE)
        connection.profile_refreshed_at = datetime.now(timezone.utc)

        # Stage 1: Fetching posts
        connection.posts_fetched_count = 0
        connection.processing_stage = "fetching_posts"
        db.commit()

        # Replies (their walk + one insights call each) run beside the posts walk
        # instead of after it: the same calls, about half the wall time (~400 Graph
        # calls on a full account). Pure HTTP, so it never touches `db`; every
        # connection write below keeps its old order. It is awaited at the replies
        # step (its errors handled there); any exit before that cancels it (the
        # `finally` at the end).
        replies_task = asyncio.ensure_future(
            fetch_threads_replies(connection.access_token)
        )

        all_posts = await await_with_heartbeat(
            db, connection, fetch_threads_posts_and_insights(connection.access_token)
        )
        posts_source_complete = getattr(all_posts, "source_complete", True)
        posts_insights_complete = getattr(all_posts, "insights_complete", True)

        connection.posts_fetched_count = len(all_posts)
        connection.processing_stage = "analyzing_style"
        db.commit()

        # A provider failure and a successful empty account are different states.
        # Never replace a good cache with a partial page walk. With no prior cache,
        # fail the refresh so a paid scanner can refund instead of scoring broken
        # input as an empty account.
        if not posts_source_complete:
            had_prior = bool(connection.last_posts)
            set_issue(connection, Issue(
                pi.THREADS_POSTS_FETCH_FAILED_STALE,
                "Could not fetch fresh posts from Threads right now. "
                "Showing your last successful sync — try again in a few minutes.",
            ) if had_prior else Issue(
                pi.THREADS_POSTS_FETCH_FAILED_EMPTY,
                "Could not fetch fresh posts from Threads right now. "
                "Try again in a few minutes, or reconnect if the issue persists.",
            ))
            connection.processing_status = "completed" if had_prior else "error"
            connection.processing_stage = None
            # The refresh returned before reaching /me/replies, so any stored
            # reply cache is not fresh evidence for this run.
            connection.replies_fetched_count = None
            db.commit()
            # ERROR, not warning: this is the terminal give-up of the post walk,
            # and with a prior cache the run still reports "completed" — a later
            # reader would score a stale corpus.
            logger.error(
                "Threads post fetch incomplete for connection %s "
                "(collected=%d, had_prior=%s)",
                connection_id,
                len(all_posts),
                had_prior,
                extra={
                    "connection_id": str(connection_id),
                    "platform": "threads",
                    "failure_kind": "threads_posts_incomplete",
                },
            )
            _capture_terminal(
                "connection_analysis_completed"
                if had_prior
                else "connection_analysis_failed",
                posts=len(all_posts),
                posts_status="incomplete",
                **({} if had_prior else {"error": "threads_posts_incomplete"}),
            )
            return {"profile_status": profile_status}

        # A successful empty response proves the account currently has no posts.
        if not all_posts:
            connection.last_posts = []
            logger.info(
                "Threads fetch returned a successful empty feed for connection %s",
                connection_id,
            )

        if not posts_insights_complete:
            prior_by_id = {
                str(row.get("id")): row
                for row in (connection.last_posts or [])
                if isinstance(row, dict) and row.get("id") is not None
            }
            for post in all_posts:
                prior = prior_by_id.get(str(post.get("id")))
                if not prior:
                    continue
                available = set(post.get("insights_metrics_available") or [])
                for metric in (
                    "views", "likes", "replies",
                    "reposts", "quotes", "shares",
                ):
                    if metric not in available:
                        post[metric] = prior.get(metric, 0)
            freshness_warnings.append(Issue(
                pi.THREADS_POST_INSIGHTS_PARTIAL,
                "Some Threads post insights could not be refreshed. "
                "Reach is shown as inconclusive if required view data is missing.",
            ))

        if all_posts and not skip_enrichment:
            # Phase 2b: Run bio+niches analysis (uses bio refreshed at start).
            await enrich_bio_best_effort(connection, all_posts[:50], db=db)
        if all_posts:
            connection.last_posts = list(all_posts)

        # Fetch recent replies for reply-cadence scoring + the insights tab.
        # Stored whole (like posts) but not vectorized. Best-effort: never fail
        # the whole sync if the reply endpoint hiccups.
        connection.processing_stage = "fetching_replies"
        db.commit()
        try:
            replies, reply_perm = await await_with_heartbeat(
                db, connection, replies_task
            )
            replies_source_complete = getattr(replies, "source_complete", True)
            replies_insights_complete = getattr(replies, "insights_complete", True)
            # Only overwrite the stored flag on a definite verdict; a transient
            # error returns None and must not clobber a known True/False.
            if reply_perm is not None:
                connection.reply_permission = reply_perm

            if replies_source_complete:
                if not replies_insights_complete:
                    # Preserve metrics from the last good cache for matching reply
                    # ids; cadence uses timestamps/parents and remains fresh.
                    prior_by_id = {
                        str(row.get("id")): row
                        for row in (connection.last_replies or [])
                        if isinstance(row, dict) and row.get("id") is not None
                    }
                    for reply in replies:
                        prior = prior_by_id.get(str(reply.get("id")))
                        if prior:
                            available = set(
                                reply.get("insights_metrics_available") or []
                            )
                            for metric in (
                                "views", "likes", "replies",
                                "reposts", "quotes", "shares",
                            ):
                                if metric not in available:
                                    reply[metric] = prior.get(metric, 0)
                    freshness_warnings.append(Issue(
                        pi.THREADS_REPLY_METRICS_PARTIAL,
                        "Some Threads reply metrics could not be refreshed. "
                        "Their last available values are shown where possible.",
                    ))
                connection.last_replies = list(replies)
                connection.replies_fetched_count = len(replies)
            else:
                # Keep the prior cache for Connector Insights, but mark its count
                # unknown so no reader takes it for a fresh reply corpus.
                connection.replies_fetched_count = None
                freshness_warnings.append(Issue(
                    pi.THREADS_REPLIES_PARTIAL,
                    "Could not fully refresh Threads replies. "
                    "Some reply data may be incomplete.",
                ))

            if replies and replies_source_complete:
                logger.info(
                    "Threads replies fetched for connection %s: count=%d, newest=%s, oldest=%s",
                    connection_id,
                    len(replies),
                    replies[0].get("timestamp"),
                    replies[-1].get("timestamp"),
                )
            elif replies_source_complete:
                logger.info(
                    "Threads replies fetched for connection %s: 0 replies (account has no recent replies)",
                    connection_id,
                )
        except Exception:
            # ERROR: the whole /me/replies pipeline died; the run still
            # completes, and a later reader gets a stale reply corpus.
            logger.error(
                "Failed to fetch Threads replies for connection %s",
                connection_id,
                exc_info=True,
                extra={
                    "connection_id": str(connection_id),
                    "platform": "threads",
                    "failure_kind": "threads_replies_fetch",
                },
            )
            connection.replies_fetched_count = None
            freshness_warnings.append(Issue(
                pi.THREADS_REPLIES_FAILED,
                "Could not refresh Threads replies. "
                "The last available reply data is shown.",
            ))

        if not skip_enrichment:
            # Stage 3: the voice profile was built with the bio above; no
            # embeddings are written any more.
            connection.processing_stage = "building_voice"
            # No per-post training count: the connect toast says the style is ready.
            connection.new_posts_trained = None
            db.commit()

        # Done
        connection.processing_status = "completed"
        set_issue(connection, *freshness_warnings)
        connection.processing_stage = None
        db.commit()

        logger.info("Background analysis completed for connection %s", connection_id)
        _capture_terminal("connection_analysis_completed", posts=len(all_posts))
        return {"profile_status": profile_status}

    except asyncio.CancelledError:
        # Graceful shutdown cancels in-process background tasks with a
        # BaseException the handler below never sees — without this, the row
        # stays "processing" forever. SIGKILL still skips this; the beat
        # reaper covers that path.
        mark_analysis_interrupted(db, connection_id)
        raise
    except Exception as e:
        db.rollback()
        if connection_vanished(db, connection_id):
            logger.info(
                "Threads background analysis aborted: connection %s was removed mid-run",
                connection_id,
            )
            return None
        logger.exception("Background analysis failed for connection %s", connection_id)
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_failed",
                properties={
                    "platform": "threads", "connection_id": str(connection_id),
                    "error": str(e)[:300],
                },
            )
        try:
            connection = (
                db.query(SocialConnection)
                .filter(SocialConnection.id == connection_id)
                .first()
            )
            if connection:
                connection.processing_status = "error"
                set_internal(connection, e)
                db.commit()
        except Exception:
            logger.exception("Failed to save error status for connection %s", connection_id)
    finally:
        _settle_replies_task(replies_task)
        db.close()


def _settle_replies_task(task: asyncio.Future | None) -> None:
    """Stop a replies fetch the run left before awaiting (a post failure, an error)."""
    if task is None:
        return
    if not task.done():
        task.cancel()
    elif not task.cancelled():
        task.exception()  # retrieved: no "exception was never retrieved" at GC
