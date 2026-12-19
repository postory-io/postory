"""RSS feeds to Studio drafts: the hourly poll and the drafting chain.

* ``poll_feeds`` (beat ``poll-feeds``, hourly) enqueues ``poll_feed`` for the
  sources due, at most :data:`POLL_BATCH` a tick.
* ``poll_feed`` fetches one source (``services/feeds/ingest``), then
  ``draft_feed`` starts its next new item.
* ``draft_feed`` starts one item's Studio turn (``drafts.draft_next``); a busy
  user (their chat slots, or another feed item writing) is retried in
  :data:`BUSY_RETRY_S`; a capped source when its hourly cap frees.
* ``finish_feed_entry`` saves the turn's post once the turn has ended, asking
  again every :data:`FINISH_POLL_S` until :data:`FINISH_MAX_TRIES`; then the
  next item of the same source starts.
* ``reap_lost_feed_drafts`` (beat ``feeds-reap-lost-drafts``) finishes the items
  whose finish chain was lost with a killed or restarted worker: saves the post
  their turn wrote, or fails a turn still running past its bound
  (``drafts.reap_entry``), then starts the source's next item.

The turn itself runs on the turn worker as any chat turn does
(``app.turn_worker``); these run on the default queue.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from celery import shared_task

from app.database import SessionLocal

logger = logging.getLogger(__name__)

POLL_BATCH = 200
BUSY_RETRY_S = 600
#: A capped source is tried this long after its cap frees.
CAP_RETRY_SLACK_S = 5
FINISH_POLL_S = 20
#: 40 × 20 s = past the agent task's 600 s hard limit.
FINISH_MAX_TRIES = 40
REAP_BATCH = 100


@shared_task(name="app.tasks.feeds.poll_feeds", ignore_result=True)
def poll_feeds() -> dict:
    """Enqueue a poll for every due source (capped, the longest-waiting first)."""
    from app.services.feeds.drafts import due_source_ids

    db = SessionLocal()
    try:
        due = due_source_ids(db, datetime.now(timezone.utc), POLL_BATCH)
        db.commit()
    finally:
        db.close()
    for source_id in due:
        poll_feed.delay(str(source_id))
    return {"enqueued": len(due)}


@shared_task(name="app.tasks.feeds.poll_feed", ignore_result=True, soft_time_limit=60, time_limit=90)
def poll_feed(source_id: str) -> dict:
    """Fetch one source, then start drafting its new items."""
    from app.models.feed import FeedSource
    from app.models.user import User
    from app.services.feeds import drafts, ingest

    db = SessionLocal()
    try:
        source = db.get(FeedSource, source_id)
        if source is None:
            return {"status": "gone"}
        drafts.settle_plan(db, db.get(User, source.user_id))
        db.refresh(source)
        if source.paused_reason == "plan":
            source.next_poll_at = datetime.now(timezone.utc) + ingest.POLL_INTERVAL
            db.commit()
            return {"status": "plan"}
        result = ingest.poll_source(db, source)
    finally:
        db.close()
    draft_feed.delay(source_id)
    return {"status": result.status, "new": result.new_entries, "seeded": result.seeded}


@shared_task(name="app.tasks.feeds.draft_feed", ignore_result=True, soft_time_limit=120, time_limit=150)
def draft_feed(source_id: str) -> dict:
    """Start the Studio turn of the source's next new item, if it may start."""
    from app.services.feeds import drafts
    from app.services.feeds.studio import run_async

    db = SessionLocal()
    try:
        step = run_async(drafts.draft_next(db, source_id))
    finally:
        db.close()
    if step.status == "started":
        if step.finished:
            finish_feed_entry.delay(str(step.entry_id))
        else:
            finish_feed_entry.apply_async(args=[str(step.entry_id)], countdown=FINISH_POLL_S)
    elif step.status == "busy":
        draft_feed.apply_async(args=[source_id], countdown=BUSY_RETRY_S)
    elif step.status == "capped" and step.retry_at is not None:
        # Waiting items start when the hourly cap frees, not at the next hourly poll.
        wait_s = (step.retry_at - datetime.now(timezone.utc)).total_seconds()
        draft_feed.apply_async(args=[source_id], countdown=max(1, int(wait_s) + CAP_RETRY_SLACK_S))
    elif step.status == "failed":
        draft_feed.delay(source_id)  # one item failed; the next may not
    return {"status": step.status, "entry_id": str(step.entry_id) if step.entry_id else None}


@shared_task(name="app.tasks.feeds.finish_feed_entry", ignore_result=True, soft_time_limit=120, time_limit=150)
def finish_feed_entry(entry_id: str, attempt: int = 1) -> dict:
    """Save the item's post once its turn has ended; then draft the next item."""
    from app.models.feed import FeedEntry
    from app.services.feeds import drafts
    from app.services.feeds.studio import run_async

    db = SessionLocal()
    try:
        outcome = run_async(drafts.finish_entry(db, entry_id))
        if outcome == "running" and attempt >= FINISH_MAX_TRIES:
            entry = db.get(FeedEntry, entry_id)
            if entry is not None and entry.status == "drafting":
                entry.status, entry.error = "failed", "timeout"
                db.commit()
            outcome = "failed"
        entry = db.get(FeedEntry, entry_id)
        source_id = str(entry.source_id) if entry is not None else None
    finally:
        db.close()
    if outcome == "running":
        finish_feed_entry.apply_async(args=[entry_id, attempt + 1], countdown=FINISH_POLL_S)
    elif source_id:
        draft_feed.delay(source_id)
    return {"status": outcome}


@shared_task(name="app.tasks.feeds.reap_lost_feed_drafts", ignore_result=True, soft_time_limit=240, time_limit=270)
def reap_lost_feed_drafts() -> dict:
    """Finish the ``drafting`` items no live chain finishes; then draft each source's next item."""
    from app.models.feed import FeedEntry
    from app.services.feeds import drafts
    from app.services.feeds.studio import run_async

    db = SessionLocal()
    moved: list[str] = []
    try:
        for entry_id in drafts.reapable_entry_ids(db, datetime.now(timezone.utc), REAP_BATCH):
            try:
                outcome = run_async(drafts.reap_entry(db, entry_id))
            except Exception:
                db.rollback()
                logger.error("[FEEDS] reap failed entry=%s", entry_id, exc_info=True)
                continue
            entry = db.get(FeedEntry, entry_id)
            if outcome != "running" and entry is not None:
                moved.append(str(entry.source_id))
    finally:
        db.close()
    for source_id in dict.fromkeys(moved):
        draft_feed.delay(source_id)
    return {"moved": len(moved)}
