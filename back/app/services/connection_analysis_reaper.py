"""Recovery for connect-time analyses orphaned by a dead/restarted backend.

Connect-time analysis (fetch posts → LLM style pass → voice embeddings) runs as
an in-process FastAPI BackgroundTask. A deploy or crash kills it without any
exception handler running — SIGKILL runs nothing, and ``asyncio.CancelledError``
is a ``BaseException`` the task's ``except Exception`` never sees — so the row
stays ``processing_status="processing"`` forever, the welcome wizard spins with
no exit, and nothing reaches error tracking. Two consumers share this helper:

- ``app.tasks.connection_reaper.reap_stale_connection_analyses`` (Celery beat)
  sweeps all users on a timer and is the Analytics-visible alert that a run was
  orphaned.
- ``GET /api/accounts`` read-repairs the calling user's own stale rows inline,
  so someone who logs back into a long-dead run sees the retry UI immediately
  instead of after the next beat tick.
"""

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.analytics import capture as analytics_capture
from app.services.connection_processing_issue import ANALYSIS_INTERRUPTED, Issue, issue_values

logger = logging.getLogger(__name__)

# Every stage transition of a live run commits (bumping ``updated_at``); the
# longest silent stretch is a large paginated post fetch or an embeddings batch,
# both well under this. Anything quieter for this long is orphaned.
STALE_PROCESSING_MINUTES = 2 if settings.debug else 15

STALE_ANALYSIS_ERROR = (
    "Account setup was interrupted before it finished. Tap Try again to "
    "restart it, or continue and train your writing voice later."
)
_INTERRUPTED = Issue(ANALYSIS_INTERRUPTED, STALE_ANALYSIS_ERROR)

# A live run heartbeats ``updated_at`` at least this often (stage commits, plus
# the in-fetch heartbeat during long provider pagination). Retry endpoints use
# this to refuse spawning a second run next to one that is demonstrably alive.
ANALYSIS_INFLIGHT_SECONDS = 180


def stale_processing_cutoff() -> datetime:
    return datetime.now(timezone.utc) - timedelta(minutes=STALE_PROCESSING_MINUTES)


def analysis_inflight_cutoff() -> datetime:
    return datetime.now(timezone.utc) - timedelta(seconds=ANALYSIS_INFLIGHT_SECONDS)


def mark_analysis_interrupted(db: Session, connection_id: UUID) -> None:
    """Best-effort terminal write when a background analysis is cancelled.

    Runs inside the graceful-shutdown grace window (SIGTERM → CancelledError),
    so it must be quick and must never raise — if the write loses the race
    against the dying loop, the beat reaper picks the row up instead.
    """
    try:
        db.rollback()
        flipped = (
            db.query(SocialConnection)
            .filter(
                SocialConnection.id == connection_id,
                SocialConnection.processing_status == "processing",
            )
            .update(
                {
                    "processing_status": "error",
                    "processing_stage": None,
                    **issue_values(_INTERRUPTED),
                },
                synchronize_session=False,
            )
        )
        if flipped:
            db.commit()
            logger.error(
                "Connection analysis %s cancelled mid-run (shutdown) — marked "
                "as retryable error",
                connection_id,
            )
    except Exception:
        logger.warning(
            "Could not mark cancelled analysis %s — beat reaper will catch it",
            connection_id,
            exc_info=True,
        )


def mark_stale_connection_analyses(db: Session, *, user_id: UUID | None = None) -> int:
    """Flip orphaned ``processing`` rows to ``error`` so the retry UI appears.

    Commits when anything changed. ERROR log (not warning): this is the only
    signal an orphaned run ever emits, and it must reach Analytics.
    """
    cutoff = stale_processing_cutoff()
    candidates_query = db.query(
        SocialConnection.id,
        SocialConnection.user_id,
        SocialConnection.platform,
        SocialConnection.processing_stage,
    ).filter(
        SocialConnection.processing_status == "processing",
        func.coalesce(SocialConnection.updated_at, SocialConnection.created_at) < cutoff,
    )
    if user_id is not None:
        candidates_query = candidates_query.filter(SocialConnection.user_id == user_id)
    candidates = candidates_query.all()
    if not candidates:
        return 0

    # Re-check status and heartbeat inside the UPDATE: a completion or a fresh
    # stage commit that landed after the candidate SELECT must win — and only
    # the rows the UPDATE actually flipped may be logged/captured as reaped.
    flipped_ids = {
        row.id
        for row in db.execute(
            update(SocialConnection)
            .where(
                SocialConnection.id.in_([c.id for c in candidates]),
                SocialConnection.processing_status == "processing",
                func.coalesce(SocialConnection.updated_at, SocialConnection.created_at)
                < cutoff,
            )
            .values(
                processing_status="error",
                processing_stage=None,
                **issue_values(_INTERRUPTED),
            )
            .returning(SocialConnection.id)
            .execution_options(synchronize_session=False)
        )
    }
    if flipped_ids:
        db.commit()
        reaped_rows = [c for c in candidates if c.id in flipped_ids]
        logger.error(
            "Reaped %d orphaned connection analysis run(s): %s",
            len(reaped_rows),
            "; ".join(
                f"{c.platform}:{c.id} (stage={c.processing_stage})"
                for c in reaped_rows
            ),
        )
        for c in reaped_rows:
            analytics_capture(
                distinct_id=c.user_id,
                event="connection_analysis_reaped",
                properties={
                    "platform": c.platform,
                    "connection_id": str(c.id),
                    "stage": c.processing_stage,
                },
            )
    return len(flipped_ids)
