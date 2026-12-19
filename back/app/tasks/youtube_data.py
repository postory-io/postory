"""Celery tasks: the YouTube data passes (``services/connectors/youtube_data``), on beat, and the
late repeat of a chat clearing.

The daily sweep re-reads each live channel's data and stored video ids inside
YouTube's 30-day rule and removes a channel that could not be re-read in that time.
It and the probe between, every 6 hours together, ask Google whether each grant
lives and remove a channel an earlier pass found revoked, so one whose owner ended
Postory's access at Google is gone within a day.
"""

import logging

from celery import shared_task

from app.services.llm.litellm_clients import run_closing
from app.services.task_heartbeat import record_heartbeat
from app.tasks.connector_revoke import MAX_RETRIES, retry_delay

logger = logging.getLogger(__name__)

SWEEP_TASK = "app.tasks.youtube_data.sweep_youtube_data"
PROBE_TASK = "app.tasks.youtube_data.probe_youtube_grants"


def _pass(task_name: str, run) -> None:
    """A pass and its heartbeat (alarms on one that did not run or failed)."""
    error = "did not finish"
    try:
        counts = run_closing(run())
        error = f"{counts['failed']} failed" if counts.get("failed") else None
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        record_heartbeat(task_name, ok=error is None, error=error)


@shared_task(name=SWEEP_TASK, ignore_result=True)
def sweep_youtube_data() -> None:
    from app.services.connectors.youtube_data import sweep

    _pass(SWEEP_TASK, sweep)


@shared_task(name=PROBE_TASK, ignore_result=True)
def probe_youtube_grants() -> None:
    from app.services.connectors.youtube_data import probe

    _pass(PROBE_TASK, probe)


@shared_task(bind=True, name="app.tasks.youtube_data.repeat_chat_forget", ignore_result=True,
             max_retries=MAX_RETRIES)
def repeat_chat_forget(self, sealed: str) -> None:
    """The chat clearing of a Disconnect, a dead grant or a gone video, once more after every turn that
    was running has written its reply (``youtube_chats._repeat_after_commit``, which seals the
    ids as ``connector_revoke`` seals its snapshot). It clears what it finds: twice is once. One that fails
    is tried again for about a day, as a revoke is."""
    from app.database import SessionLocal
    from app.services.connectors import youtube_chats

    try:
        with SessionLocal() as db:
            cleared = youtube_chats.run_repeat(db, sealed)
            db.commit()
    except Exception as exc:  # noqa: BLE001 — its text may hold the ids (a SQL statement's parameters)
        failed = type(exc).__name__
    else:
        logger.info("YouTube: the repeat of a chat clearing changed %d row(s)", cleared)
        return
    if self.request.retries < MAX_RETRIES:
        raise self.retry(countdown=retry_delay(self.request.retries))
    logger.error("YouTube: the repeat of a chat clearing failed %d times (%s)", MAX_RETRIES + 1, failed)
