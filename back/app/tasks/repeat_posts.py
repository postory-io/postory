"""Beat ``spawn-repeat-posts``: make each repeating post's next copy.

Every 5 minutes; a copy is made once its occurrence is within a day. The rules
— what is copied, idempotency under concurrent ticks, the pause, the end — are
``services/posts/repeat.py``; this is only the session around one tick.
"""

from __future__ import annotations

from celery import shared_task

from app.database import SessionLocal
from app.services.posts.repeat import spawn_due


@shared_task(name="app.tasks.repeat_posts.spawn_repeat_posts", ignore_result=True)
def spawn_repeat_posts() -> dict:
    """Spawn the due occurrence of every repeating post."""
    db = SessionLocal()
    try:
        made = spawn_due(db)
        return {"spawned": len(made)}
    finally:
        db.close()
