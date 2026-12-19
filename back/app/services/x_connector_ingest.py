"""Connect-time X account-data ingestion: the background task and its analytics.

The connect / reconnect / retry routes used to run ``run_x_background_analysis``
as their FastAPI BackgroundTask. They now run the ``connect`` run of the account
data lifecycle (``app.services.x_data``), which fetches page 0 of the posts and
replies timelines, writes the archive, refreshes the profile from the timeline
author object and rebuilds the voice.

This glue lives here rather than in ``x_connector.py``: that module is already
over the 500-line cap, and the plan forbids growing it.
"""

import asyncio
import logging
from datetime import datetime, timezone
from uuid import UUID

from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.services.analytics import capture as analytics_capture
from app.services.connection_analysis_reaper import mark_analysis_interrupted
from app.services.connection_processing_issue import set_internal
from app.services.connectors import connection_vanished

logger = logging.getLogger(__name__)


async def run_connect_ingestion_task(
    user_id: UUID,
    connection_id: UUID,
    *,
    capture_analytics: bool = True,
) -> None:
    """BackgroundTask for the connect / reconnect / retry paths.

    Owns its own session (BackgroundTasks run after the request session is
    closed) and the ``connection_analysis_*`` funnel; everything else — the run
    row, the fetches, ``processing_status`` / ``processing_stage`` /
    ``processing_error``, ``last_posts`` and the voice — belongs to
    ``x_data.execute.run_connect_ingestion``.
    """
    from app.services.x_data.execute import (
        ConnectIngestionFailed,
        FreeRefreshUsed,
        run_connect_ingestion,
    )

    db = SessionLocal()
    started_at = datetime.now(timezone.utc)
    try:
        connection = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == connection_id)
            .first()
        )
        if connection is None:
            logger.error("X connect ingestion: connection %s not found", connection_id)
            return
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_started",
                properties={"platform": "x", "connection_id": str(connection_id)},
            )

        run = await run_connect_ingestion(db, connection)
        if run is None:
            # Another run for this connection is already active, so this one
            # ingested nothing. Deliberately terminal-event-free: the run that
            # IS active reports the outcome, and a synthetic "failed" here would
            # read as a broken connect in the funnel. Effectively unreachable on
            # a net-new row.
            logger.warning(
                "X connect ingestion skipped for connection %s: a run is already active",
                connection_id,
            )
            return

        if capture_analytics:
            succeeded = run.status in ("completed", "partial")
            analytics_capture(
                distinct_id=user_id,
                event=(
                    "connection_analysis_completed"
                    if succeeded
                    else "connection_analysis_failed"
                ),
                properties={
                    "platform": "x",
                    "connection_id": str(connection_id),
                    "posts": run.new_posts or 0,
                    "replies": run.new_replies or 0,
                    "posts_status": run.status,
                    "duration_s": (
                        datetime.now(timezone.utc) - started_at
                    ).total_seconds(),
                    **({} if succeeded else {"error": run.error_code or "unknown"}),
                },
            )
    except FreeRefreshUsed:
        # The account had its one free connect walk on an earlier, deleted
        # connection: `run_connect_ingestion` landed the row
        # `completed` with nothing fetched; the next refresh is the paid one.
        logger.info(
            "X connect ingestion skipped for connection %s: its free refresh was used",
            connection_id,
        )
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_completed",
                properties={
                    "platform": "x",
                    "connection_id": str(connection_id),
                    "posts": 0,
                    "replies": 0,
                    "skipped": "free_refresh_used",
                },
            )
    except ConnectIngestionFailed as e:
        # The run was refused before it started — out of credits, a suspended
        # connection, the provider at capacity. `run_connect_ingestion` has
        # already written `processing_status='error'` with the reason the wizard
        # shows, so this branch only reports it. A warning, not an error: the
        # refusals are expected states, not defects.
        logger.warning(
            "X connect ingestion refused for connection %s: %s (%s)",
            connection_id, e, e.code,
        )
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_failed",
                properties={
                    "platform": "x",
                    "connection_id": str(connection_id),
                    "error": e.code,
                    "error_message": str(e)[:300],
                },
            )
    except asyncio.CancelledError:
        # Graceful shutdown cancels in-process background tasks with a
        # BaseException the handler below never sees — without this the row
        # stays "processing" forever. SIGKILL still skips this; the beat reaper
        # covers that path.
        mark_analysis_interrupted(db, connection_id)
        raise
    except Exception as e:
        db.rollback()
        if connection_vanished(db, connection_id):
            logger.info(
                "X connect ingestion aborted: connection %s was removed mid-run",
                connection_id,
            )
            return
        logger.error(
            "X connect ingestion failed for connection %s",
            connection_id,
            exc_info=True,
        )
        if capture_analytics:
            analytics_capture(
                distinct_id=user_id,
                event="connection_analysis_failed",
                properties={
                    "platform": "x",
                    "connection_id": str(connection_id),
                    "error": str(e)[:300],
                },
            )
        try:
            conn = (
                db.query(SocialConnection)
                .filter(SocialConnection.id == connection_id)
                .first()
            )
            if conn:
                conn.processing_status = "error"
                set_internal(conn, e)
                conn.processing_stage = None
                db.commit()
        except Exception:
            logger.error(
                "Failed to save error status for X connection %s",
                connection_id,
                exc_info=True,
            )
    finally:
        db.close()
