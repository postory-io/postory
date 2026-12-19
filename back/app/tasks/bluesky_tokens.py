"""Celery task for low-frequency Bluesky OAuth maintenance.

The daily scan rotates each eligible trialing/paid connection at most weekly.
Normal authenticated actions use the same serialized just-in-time refresher.
"""

import logging

from celery import shared_task

from app.database import SessionLocal
from app.services.bluesky.token_refresh import refresh_all_bluesky_tokens
from app.services.llm.litellm_clients import run_closing

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.bluesky_tokens.refresh_bluesky_tokens", ignore_result=True)
def refresh_bluesky_tokens() -> None:
    """Rotate Bluesky OAuth sessions that are eligible and weekly-due."""
    db = SessionLocal()
    try:
        run_closing(refresh_all_bluesky_tokens(db))
    except Exception:
        logger.exception("Bluesky token sweep failed")
        db.rollback()
    finally:
        db.close()
