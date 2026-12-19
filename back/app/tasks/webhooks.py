"""Sending webhooks: ``deliver_webhook`` right after the commit that
wrote a delivery, and the beat ``webhooks-sweep`` every 60 s for what is due —
a retry, or a delivery whose enqueue was lost.

Both run on the default queue beside publishing, so each attempt has a 5 s total deadline and a tick
enqueues at most :data:`SWEEP_BATCH`. A delivery is sent by whichever task
claims it first (``services/webhooks/deliver._claim``): a second enqueue of
the same row finds it not due and does nothing. The sweep also drops events
older than :data:`RETENTION` with their deliveries (the log is for debugging,
not a record).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from celery import shared_task
from sqlalchemy import delete, select

from app.database import SessionLocal
from app.models.webhook import WebhookDelivery, WebhookEvent

logger = logging.getLogger(__name__)

SWEEP_BATCH = 50
RETENTION = timedelta(days=30)
PURGE_BATCH = 1000


@shared_task(name="app.tasks.webhooks.deliver_webhook", ignore_result=True, soft_time_limit=30, time_limit=40)
def deliver_webhook(delivery_id: str) -> dict:
    """One attempt at one delivery, if it is still pending and due."""
    from app.services.webhooks import deliver

    db = SessionLocal()
    try:
        outcome = deliver.attempt(db, delivery_id)
        return {"status": outcome.status, "status_code": outcome.status_code}
    finally:
        db.close()


@shared_task(name="app.tasks.webhooks.sweep_webhooks", ignore_result=True)
def sweep_webhooks() -> dict:
    """Enqueue the due deliveries (oldest first, capped) and purge old events."""
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        due = list(db.execute(
            select(WebhookDelivery.id)
            .where(WebhookDelivery.status == "pending", WebhookDelivery.next_attempt_at <= now)
            .order_by(WebhookDelivery.next_attempt_at)
            .limit(SWEEP_BATCH)
            .with_for_update(skip_locked=True)
        ).scalars())
        db.commit()
        for delivery_id in due:
            deliver_webhook.delay(str(delivery_id))
        old = select(WebhookEvent.id).where(WebhookEvent.created_at < now - RETENTION).limit(PURGE_BATCH)
        purged = db.execute(delete(WebhookEvent).where(WebhookEvent.id.in_(old.scalar_subquery()))).rowcount
        db.commit()
        return {"enqueued": len(due), "purged": int(purged or 0)}
    finally:
        db.close()
