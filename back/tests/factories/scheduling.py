"""Factories for the scheduling layer: ScheduledPost + PublishTask.

Status vocabulary comes from ``app/services/post_status.py`` and the model
docstrings — do not invent values:

* ``ScheduledPost.status``  — ``pending`` / ``publishing`` / ``failed`` /
  ``reminded`` (all "active", see ``post_status.ACTIVE_STATUSES``), plus the
  terminal ``published`` / ``cancelled`` / ``skipped``.
* ``ScheduledPost.mode``    — ``auto`` (Celery scheduler dispatches it) or
  ``reminder`` (never auto-dispatched; user publishes on demand).
* ``PublishTask.status``    — ``pending`` -> ``publishing`` -> ``success`` |
  ``failed``. Only ``failed`` releases a plan slot.

Both columns are plain ``String(20)`` (no native PG enum), but the app filters on
these exact literals, so a typo silently produces a row nothing ever selects.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from tests.factories.clock import created_stamp

__all__ = ["make_scheduled_post", "make_publish_task"]


def make_scheduled_post(
    db: Session,
    user: Any,
    post: Any,
    connection: Any,
    *,
    scheduled_at: Optional[datetime] = None,
    status: str = "pending",
    mode: str = "auto",
    retry_count: int = 0,
    next_retry_at: Optional[datetime] = None,
    platform_post_ids: Optional[list] = None,
    published_part_count: int = 0,
    last_error: Optional[str] = None,
    published_at: Optional[datetime] = None,
    platform_post_id: Optional[str] = None,
    platform_post_url: Optional[str] = None,
    cancel_requested_at: Optional[datetime] = None,
    created_at: Optional[datetime] = None,
    **extra: Any,
) -> ScheduledPost:
    """One schedule row: ``post`` -> ``connection``, owned by ``user``.

    ``scheduled_at`` defaults to one hour in the future, i.e. the row is NOT yet
    due — a scheduler test that wants a due row must pass an explicit past
    ``scheduled_at``.
    """
    now = created_stamp()
    row = ScheduledPost(
        id=uuid.uuid4(),
        user_id=user.id,
        post_id=post.id,
        social_connection_id=connection.id,
        scheduled_at=scheduled_at or now + timedelta(hours=1),
        status=status,
        mode=mode,
        retry_count=retry_count,
        last_error=last_error,
        published_at=published_at,
        platform_post_id=platform_post_id,
        platform_post_url=platform_post_url,
        platform_post_ids=list(platform_post_ids) if platform_post_ids else [],
        published_part_count=published_part_count,
        next_retry_at=next_retry_at,
        cancel_requested_at=cancel_requested_at,
        created_at=created_at or now,
        updated_at=now,
        **extra,
    )
    db.add(row)
    db.flush()
    return row


def make_publish_task(
    db: Session,
    user: Any,
    *,
    status: str = "pending",
    platform: str = "x",
    post: Any = None,
    post_id: Optional[uuid.UUID] = None,
    connection: Any = None,
    social_connection_id: Optional[uuid.UUID] = None,
    batch_id: Optional[uuid.UUID] = None,
    celery_task_id: Optional[str] = None,
    last_error: Optional[str] = None,
    platform_post_id: Optional[str] = None,
    platform_post_url: Optional[str] = None,
    completed_at: Optional[datetime] = None,
    created_at: Optional[datetime] = None,
    attempt_started_at: Optional[datetime] = None,
    attempted_at: Optional[datetime] = None,
    **extra: Any,
) -> PublishTask:
    """One direct ("publish now") dispatch row for ``user``.

    ``post_id`` is deliberately NOT a FK on the model (direct publish allows
    session-only posts), so it defaults to a free-standing uuid4 when no ``post``
    is given. ``social_connection_id`` *is* a FK: pass ``connection=`` (or
    ``social_connection_id=``), otherwise one is created for ``user`` on
    ``platform``.
    """
    now = created_stamp()

    if social_connection_id is None:
        if connection is not None:
            social_connection_id = connection.id
        else:
            # Local import: the connections factory is a sibling module and
            # importing it at module scope would make this file unimportable
            # until that one exists.
            from tests.factories.connections import make_connection

            social_connection_id = make_connection(db, user, platform=platform).id

    if post_id is None:
        post_id = post.id if post is not None else uuid.uuid4()

    task = PublishTask(
        id=uuid.uuid4(),
        user_id=user.id,
        post_id=post_id,
        social_connection_id=social_connection_id,
        platform=platform,
        batch_id=batch_id,
        status=status,
        celery_task_id=celery_task_id,
        last_error=last_error,
        platform_post_id=platform_post_id,
        platform_post_url=platform_post_url,
        completed_at=completed_at,
        created_at=created_at or now,
        attempt_started_at=attempt_started_at or created_at or now,
        # The dispatch and the re-arm stamp both clocks; a Celery retry moves
        # ``attempt_started_at`` alone (pass ``attempted_at`` to model one).
        attempted_at=attempted_at or attempt_started_at or created_at or now,
        updated_at=now,
        **extra,
    )
    db.add(task)
    db.flush()
    return task
