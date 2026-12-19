"""Celery tasks for X account data: the run worker, the reaper, the voice task.

``run_x_import_task`` keeps its NAME. The body is now
``x_data.execute.run_x_data_run`` and the row it works is an activity row rather
than an import, but a rename would strand every message already queued at
deploy time — the task name is a wire format.

There is no autoretry, on purpose: a billed run's retry is an accounting event.
The reaper below lands anything a dead worker left behind (settling the items it
had already imported), and a re-click is the retry.
"""

import logging

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded

from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.models.x_import import XImportRun
from app.services import x_read_capacity
from app.services.llm.litellm_clients import run_closing
from app.services.guest_guard_core import AtCapacity
from app.services.x_data import runs as run_state
from app.services.x_data.execute import run_x_data_run

logger = logging.getLogger(__name__)

# A 1,000 + 1,000 item import walks a hundred-odd timeline pages — more when it
# has to push through an archive it already holds — and embeds in batches of
# 100: minutes, not seconds. Generous ceilings so a hung await can't pin a
# worker forever. The soft limit lands the run PARTIAL and settles the items it
# imported, so an overrun costs the user nothing it did not deliver.
IMPORT_SOFT_TIME_LIMIT = 780  # 13 min
IMPORT_HARD_TIME_LIMIT = 840  # 14 min


@shared_task(
    name="app.tasks.x_import.run_x_import_task",
    bind=True,
    soft_time_limit=IMPORT_SOFT_TIME_LIMIT,
    time_limit=IMPORT_HARD_TIME_LIMIT,
)
def run_x_import_task(self, run_id: str) -> None:
    db = SessionLocal()
    try:
        pre = db.query(XImportRun.status).filter(XImportRun.id == run_id).one_or_none()
        if pre is None:
            logger.info("run_x_import_task: run %s no longer exists, skipping", run_id)
            return
        if pre.status in run_state.TERMINAL_STATUSES:
            logger.info(
                "run_x_import_task: run %s already terminal (%s), skipping duplicate delivery",
                run_id, pre.status,
            )
            return
        # Re-checked HERE, not only at create time: a run sits in the queue
        # while other reads spend the same X allowance, so the wall it cleared
        # minutes ago may be gone. This is what makes the `except AtCapacity`
        # below reachable at all. X only: a Threads or Bluesky run never meets
        # that wall.
        if _platform_of(db, run_id) == "x":
            x_read_capacity.ensure_available()
        run_closing(run_x_data_run(db, run_id))
    except SoftTimeLimitExceeded:
        # Roll back FIRST, always: the commonest failure in this body is a
        # broken transaction (a connection disconnected mid-walk breaks the
        # archive insert's foreign key), and every statement after that —
        # `finalize_run` included — is refused until the session is reset. The
        # landing would then be lost and the row left for the reaper.
        db.rollback()
        logger.warning(
            "run_x_import_task exceeded soft time limit for run %s",
            run_id, extra={"task_name": "run_x_import_task"},
        )
        run_state.finalize_run(
            db, run_id, status="partial", error_code="timeout",
            # Not delivered, so it settles 0 (`pricing.settle_amount`); what
            # the walk saved before the limit stays in the archive.
            error_message=(
                "This refresh took too long and was stopped. What it fetched is "
                "kept."
            ),
        )
    except AtCapacity as e:
        db.rollback()
        logger.warning("run_x_import_task: at capacity for run %s", run_id)
        run_state.finalize_run(
            db, run_id, status="failed", error_code="at_capacity", error_message=str(e)
        )
    except Exception:
        db.rollback()
        logger.exception(
            "run_x_import_task failed for run %s",
            run_id, extra={"task_name": "run_x_import_task"},
        )
        run_state.finalize_run(
            db, run_id, status="failed", error_code="internal",
            error_message="This refresh failed unexpectedly.",
        )
    finally:
        db.close()


def _platform_of(db, run_id: str):
    """The run's connection platform (None when it has none any more)."""
    return (
        db.query(SocialConnection.platform)
        .join(XImportRun, XImportRun.social_connection_id == SocialConnection.id)
        .filter(XImportRun.id == run_id)
        .scalar()
    )


@shared_task(name="app.tasks.x_import.reap_stale_x_data_runs")
def reap_stale_x_data_runs() -> int:
    """Land runs nobody is working any more, settling what they fetched.

    Imports had no reaper before: the import route read-repaired at create time,
    which never fires for a scheduled run — a stale hold would then be metered at
    its full budget until the billing window rolled.
    """
    db = SessionLocal()
    try:
        return run_state.reap_stale_runs_once(db)
    except Exception:
        logger.exception(
            "reap_stale_x_data_runs failed",
            extra={"task_name": "reap_stale_x_data_runs"},
        )
        return 0
    finally:
        db.close()


@shared_task(name="app.tasks.x_import.refresh_threads_media_task")
def refresh_threads_media_task(connection_id: str) -> int:
    """Re-read an account's expiring media links (``x_data/threads_media``).

    Queued by a read that met an expired or expiring link; the read itself
    already hid the dead one. Free: these networks' APIs cost Postory nothing.
    """
    db = SessionLocal()
    try:
        connection = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == connection_id)
            .one_or_none()
        )
        from app.services.x_data import threads_media

        if not threads_media.has_expiring_media(connection):
            return 0

        return threads_media.refresh_media(db, connection)
    except Exception:
        db.rollback()
        logger.exception(
            "refresh_threads_media_task failed for connection %s",
            connection_id, extra={"task_name": "refresh_threads_media_task"},
        )
        return 0
    finally:
        db.close()
