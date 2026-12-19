"""AI images: the worker half of ``POST /api/images/generate``.

``generate_image`` runs one generation (``services/images/jobs.run_generation``)
on the default queue (it holds the OpenRouter key and R2). It claims only a
``queued`` row, so a duplicate enqueue or a redelivery runs nothing twice; a
crash closes the row as ``internal_error`` (no charge) and re-raises for
``task_failure``. No beat entry: a row a dead worker left open is closed by the
read the dialog polls (``jobs.get_generation``).
"""

from __future__ import annotations

import logging

from celery import shared_task

from app.database import SessionLocal

logger = logging.getLogger(__name__)


#: The provider's deadline is at most 180 s (a ``slow`` model, ``generate.TIMEOUT_WITH_REFERENCES_S``),
#: plus reading the photos and storing the image; ``jobs.STALE_AFTER`` (5 min) stays above
#: the hard limit, so a row the poll closes is never one a worker still draws.
SOFT_TIME_LIMIT_S = 240
TIME_LIMIT_S = 270


@shared_task(name="app.tasks.images.generate_image", ignore_result=True,
             soft_time_limit=SOFT_TIME_LIMIT_S, time_limit=TIME_LIMIT_S)
def generate_image(generation_id: str, source: str | None = None, guidance: str = "",
                   skill_ids: list[str] | None = None, write_prompt: bool = False,
                   post_text: str | None = None, auto_skills: bool = False) -> str:
    """``source``: where it was asked from, for its event (a task queued before it existed has none).
    ``guidance``: a skill's text for the image model after the stored prompt (an AI app's
    ``generate_image`` with ``skill``, ``mcp/image_ops``); the row keeps the prompt alone.
    ``skill_ids``: those skills, stamped used as the provider is called — never for a row
    closed in the queue before it ran.
    ``write_prompt``: the fast model writes the prompt drawn from the stored one and the post's
    text — ``post_text``, the editor's unsaved text of the part, else the stored.
    ``auto_skills``: no skill was named, so the worker picks those that fit (``images.skills``)."""
    from app.services.images import jobs

    db = SessionLocal()
    try:
        if guidance:
            logger.info("AI image: generation %s with skill guidance chars=%d", generation_id, len(guidance))
        return jobs.run_generation(db, generation_id, source=source, guidance=guidance,
                                   on_call=(lambda: _stamp_used(skill_ids)) if skill_ids else None,
                                   write_prompt=write_prompt, post_text=post_text, auto_skills=auto_skills)
    except Exception:
        try:
            jobs.mark_failed(db, generation_id, "internal_error")
        except Exception:  # noqa: BLE001 - the original error is the one to raise
            logger.error("AI image: could not close generation %s", generation_id, exc_info=True)
        raise
    finally:
        db.close()


def _stamp_used(skill_ids: list[str]) -> None:
    """The skills' ``last_used_at`` (``services.skills.mark_used``), in a session of its own:
    nothing stays open across the provider call; a lost stamp never fails the image."""
    from app.services.skills import mark_used

    db = SessionLocal()
    try:
        mark_used(db, skill_ids)
    except Exception:  # noqa: BLE001
        logger.error("[SKILLS] last_used_at not stamped for an image", exc_info=True)
    finally:
        db.close()
