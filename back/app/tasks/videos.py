"""AI videos: the worker half of ``POST /api/videos/generate``.

``submit_video`` claims a ``queued`` row, writes the motion prompt, reads the frames and
submits the job (``services/videos/pipeline.run_submit``); ``poll_video`` reads the job
every 15 s and finalises a finished one (``pipeline.run_poll`` → ``finalize``). Both are
short, on the default queue (they hold the OpenRouter key and R2). A duplicate enqueue
or a redelivery runs nothing twice: the submit claims only ``queued``, the finalisation
only a claim of its own (``finalize_claimed_at``), and its ids are fixed before any
storage helper runs. A crash closes a row not yet finalising as ``internal_error`` (no
charge) and re-raises for ``task_failure``; one mid-finalisation is left to the takeover
(the next read's ``revive``). No beat entry: a row a dead worker left open is closed by
the reads (``jobs.get_generation``).
"""

from __future__ import annotations

import logging

from celery import shared_task

from app.database import SessionLocal

logger = logging.getLogger(__name__)

#: The prompt writer's 25 s, the frames and the 60 s submit call; the download's 180 s and
#: the store. ``VIDEO_STALE_AFTER`` (75 min) stays far above the hard limit.
SOFT_TIME_LIMIT_S = 240
TIME_LIMIT_S = 270
#: A submit may write a clip anew first (``videos.encode``): its turn's 240 s wait and 300 s of writing on top.
SUBMIT_SOFT_TIME_LIMIT_S = 600
SUBMIT_TIME_LIMIT_S = 630


def _crashed(db, generation_id: str, *, finalizing_left: bool) -> None:
    from app.models.video_generation import VideoGeneration
    from app.services.videos import pipeline

    try:
        db.rollback()
        row = db.get(VideoGeneration, generation_id)
        if row is None or (finalizing_left and row.status == "finalizing"):
            return
        pipeline.fail(db, generation_id, "internal_error")
    except Exception:  # noqa: BLE001 - the original error is the one to raise
        logger.error("AI video: could not close generation %s", generation_id, exc_info=True)


@shared_task(name="app.tasks.videos.submit_video", ignore_result=True,
             soft_time_limit=SUBMIT_SOFT_TIME_LIMIT_S, time_limit=SUBMIT_TIME_LIMIT_S)
def submit_video(generation_id: str, post_text: str | None = None, auto_skills: bool = False) -> str:
    """``post_text``: a post's video, the composer's unsaved text of its part (never stored);
    ``auto_skills``: a chat's video, whose skills the router may add to."""
    from app.services.videos import pipeline

    db = SessionLocal()
    try:
        return pipeline.run_submit(db, generation_id, post_text=post_text, auto_skills=auto_skills)
    except Exception:
        _crashed(db, generation_id, finalizing_left=False)
        raise
    finally:
        db.close()


@shared_task(name="app.tasks.videos.poll_video", ignore_result=True,
             soft_time_limit=SOFT_TIME_LIMIT_S, time_limit=TIME_LIMIT_S)
def poll_video(generation_id: str) -> str:
    from app.services.videos import pipeline

    db = SessionLocal()
    try:
        return pipeline.run_poll(db, generation_id)
    except Exception:
        _crashed(db, generation_id, finalizing_left=True)
        raise
    finally:
        db.close()
