"""Shared setup for the part-chain tests.

Only the X connector is faked; the tasks, the session, the locks and the rows
are real. Time is moved by editing ``next_part_at`` / the lease in the DB, the
way the plan's acceptance says.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_post_segment,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)


@pytest.fixture()
def x(db, monkeypatch):
    """A funded user, an X account, the X connector recorded, and the
    continuation dispatches captured instead of queued."""
    import app.services.task_redis as task_redis
    import app.tasks.publisher as publisher
    from app.tasks.publisher.direct import publish_post_task
    from app.tasks.publisher.scheduled import publish_scheduled_post

    from app.config import settings

    monkeypatch.setattr(settings, "publisher_enabled", True)  # off in the test env
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_x_connection(db, user, platform_user_id="7", platform_username="owner")
    calls: list[dict] = []
    dispatched: list[tuple[str, dict]] = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {"tweet_id": f"t{len(calls)}", "permalink": f"https://x.com/owner/status/t{len(calls)}"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(task_redis, "set_publish_result", lambda *a, **k: None)
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr("app.services.publish_failure_alert.notify_publish_failure", lambda *a, **kw: None)
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None)
    monkeypatch.setattr(
        publish_scheduled_post, "apply_async",
        lambda args=None, kwargs=None, **_: dispatched.append(("scheduled", {"args": args, **(kwargs or {})})),
    )
    monkeypatch.setattr(
        publish_post_task, "apply_async",
        lambda args=None, kwargs=None, **_: dispatched.append(("direct", dict(kwargs or {}))),
    )
    return SimpleNamespace(user=user, conn=conn, calls=calls, dispatched=dispatched)


def thread_post(db, x, *, delays=(60, None), comment="first comment", comment_delay=120, **post_kw):
    """Part 1 + one segment per entry of ``delays`` (its delay), and a comment."""
    post = make_post(
        db, x.user, content="part 1", status="scheduled", social_connection_id=x.conn.id,
        is_thread=bool(delays), **post_kw,
    )
    for index, delay in enumerate(delays, start=1):
        make_post_segment(db, post, position=index, content=f"part {index + 1}", delay_seconds=delay)
    post.first_comment = comment
    post.first_comment_delay_seconds = comment_delay
    db.flush()
    db.refresh(post)
    return post


def scheduled_row(db, x, post, **extra):
    row = make_scheduled_post(
        db, x.user, post, x.conn, scheduled_at=datetime.now(timezone.utc), status="publishing", **extra,
    )
    db.commit()
    return row


def direct_row(db, x, post, snapshot, **extra):
    row = make_publish_task(
        db, x.user, connection=x.conn, post=post, status="pending", platform="x",
        resolved_parts=snapshot, **extra,
    )
    db.commit()
    return row


def run_scheduled(row, **kwargs):
    from app.tasks.publisher import publish_scheduled_post

    return publish_scheduled_post.apply(args=[str(row.id)], kwargs=kwargs).get()


def run_direct(x, post, row, **kwargs):
    from app.tasks.publisher import publish_post_task

    return publish_post_task.apply(
        args=[str(x.user.id), str(post.id), "x", str(x.conn.id), post.content],
        kwargs={"publish_task_id": str(row.id), **kwargs},
    ).get()


def run_dispatched(x, kind: str, payload: dict):
    """Run one captured continuation dispatch, as a worker would."""
    from app.tasks.publisher import publish_post_task, publish_scheduled_post

    if kind == "scheduled":
        args = payload["args"]
        return publish_scheduled_post.apply(
            args=args, kwargs={"generation": payload["generation"], "part_index": payload["part_index"]},
        ).get()
    return publish_post_task.apply(kwargs=payload).get()


def tick():
    from app.tasks.publisher import continue_part_chains

    return continue_part_chains.apply().get()


def table(row) -> str:
    return "scheduled_posts" if isinstance(row, ScheduledPost) else "publish_tasks"


def make_due(db, row, *, seconds_ago: int = 1) -> None:
    db.execute(
        text(f"UPDATE {table(row)} SET next_part_at = now() - make_interval(secs => :s) WHERE id = :id"),
        {"s": seconds_ago, "id": row.id},
    )
    db.commit()


def age_lease(db, row, *, seconds: int) -> None:
    db.execute(
        text(f"UPDATE {table(row)} SET continuation_claimed_at = now() - make_interval(secs => :s) WHERE id = :id"),
        {"s": seconds, "id": row.id},
    )
    db.commit()


def fresh(db, row):
    db.expire_all()
    return db.get(type(row), row.id)


def plain_snapshot(*texts, delays=None, comment=None, comment_delay=None):
    """A direct row's snapshot in the stored shape (``post_plan``)."""
    items = []
    for index, value in enumerate(texts):
        item = {"text": value, "media_ids": []}
        if delays and index < len(delays) and delays[index]:
            item["delay_seconds"] = delays[index]
        items.append(item)
    if comment:
        item = {"text": comment, "media_ids": [], "kind": "comment", "reply_to": "root"}
        if comment_delay:
            item["delay_seconds"] = comment_delay
        items.append(item)
    return items


__all__ = [
    "PublishTask",
    "ScheduledPost",
    "age_lease",
    "direct_row",
    "fresh",
    "make_due",
    "plain_snapshot",
    "run_direct",
    "run_dispatched",
    "run_scheduled",
    "scheduled_row",
    "thread_post",
    "tick",
    "timedelta",
    "x",
]
