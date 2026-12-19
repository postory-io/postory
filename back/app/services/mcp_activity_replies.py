"""The conversation behind an ``answer_replies`` Activity row, joined at read time.

The audit row is a security record with one hard rule — **no content, ever**
(``mcp/audit.py``) — so it stores each delivery's id and nothing it said:
``delivery_03_schedule_scheduled_id = <uuid>`` (``tools_reply._delivery_keys``).
The Activity page still has to say *who* was answered and *with what*, so the
words are read here, when the owner opens their own Activity page, from the
rows those ids name: the delivery (its live status, the platform id once
posted) and its post (the reply's text and the handle it answers, snapshotted
on ``Post.reply_to_*`` when the target was attached). Nothing new is written to
the audit table, and a reply deleted since simply drops out of the list.

Scoped to the reading user on every table. The text is clipped, so a row stays
bounded however long the reply was.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost

#: The one tool whose rows carry replies.
ANSWER_REPLIES = "answer_replies"

#: How much of a reply the row shows.
TEXT_CLIP = 140

#: A ``PublishTask``'s status (``pending -> publishing -> success | failed``,
#: ``models/publish_task.py``) and a ``ScheduledPost``'s, in the product's OWN
#: display vocabulary: the ``post_status.*`` words of ``front/src/locales``,
#: mapped the way ``front/src/lib/postStatusStyle.ts`` maps them. Reused, not
#: invented — the activity row must not grow a second set of status words. A
#: status missing from a map names no outcome at all rather than guessing one.
#: ``tools_reply`` writes its audit keys with these same maps.
TASK_OUTCOME = {
    # A direct publish that is still `pending` is dispatched and about to go
    # out — "posting", never the calendar's "scheduled".
    "pending": "posting", "publishing": "posting",
    "success": "posted", "failed": "error",
}
SCHEDULE_OUTCOME = {
    "pending": "scheduled", "publishing": "posting", "published": "posted",
    "failed": "error", "cancelled": "cancelled", "skipped": "skipped",
    "reminded": "reminded",
}

#: ``delivery_<slot>_<task|schedule>[_<outcome>]_id`` — ``tools_reply._delivery_keys``.
_KEY = re.compile(r"delivery_(\d{2})_(task|schedule)(?:_([a-z]+))?_id\Z")


def _clip(text: Optional[str]) -> str:
    body = (text or "").strip()
    return body if len(body) <= TEXT_CLIP else body[: TEXT_CLIP - 1].rstrip() + "…"


def _uuid(raw) -> Optional[UUID]:
    try:
        return UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _slots(event: dict) -> list[tuple[int, str, UUID, Optional[str]]]:
    """``(slot, table, row id, recorded outcome)`` for every delivery the row names.

    A row written before the per-delivery keys existed names only its first
    reply, through ``target_publish_task_id``.
    """
    out = []
    for key, value in (event.get("metadata") or {}).items():
        match = _KEY.fullmatch(key)
        row_id = _uuid(value) if match else None
        if row_id is not None:
            out.append((int(match.group(1)), match.group(2), row_id, match.group(3)))
    if not out and event.get("target_publish_task_id"):
        row_id = _uuid(event["target_publish_task_id"])
        if row_id is not None:
            out.append((1, "task", row_id, None))
    return sorted(out, key=lambda slot: slot[0])


def stamp_replies(db: Session, user_id: UUID, events: Iterable[dict]) -> None:
    """Set ``replies`` on every ``answer_replies`` event: one line per delivery.

    Three queries for the whole page (tasks, schedules, posts), whatever the
    number of rows.
    """
    wanted = [(e, _slots(e)) for e in events if e.get("tool") == ANSWER_REPLIES]
    wanted = [(e, slots) for e, slots in wanted if slots]
    if not wanted:
        return
    task_ids = {row_id for _, slots in wanted for _, t, row_id, _ in slots if t == "task"}
    schedule_ids = {row_id for _, slots in wanted for _, t, row_id, _ in slots if t == "schedule"}
    rows: dict[tuple[str, UUID], object] = {}
    if task_ids:
        for row in db.query(PublishTask).filter(
            PublishTask.user_id == user_id, PublishTask.id.in_(task_ids)
        ):
            rows[("task", row.id)] = row
    if schedule_ids:
        for row in db.query(ScheduledPost).filter(
            ScheduledPost.user_id == user_id, ScheduledPost.id.in_(schedule_ids)
        ):
            rows[("schedule", row.id)] = row
    post_ids = {row.post_id for row in rows.values() if row.post_id}
    posts = {
        post_id: (handle, target, content)
        for post_id, handle, target, content in (
            db.query(
                Post.id, Post.reply_to_author_username,
                Post.reply_to_platform_post_id, Post.content,
            ).filter(Post.user_id == user_id, Post.id.in_(post_ids))
        )
    } if post_ids else {}

    for event, slots in wanted:
        lines = []
        for slot, table, row_id, recorded in slots:
            row = rows.get((table, row_id))
            if row is None or row.post_id not in posts:
                continue
            handle, target, content = posts[row.post_id]
            vocab = TASK_OUTCOME if table == "task" else SCHEDULE_OUTCOME
            scheduled_at = getattr(row, "scheduled_at", None)
            lines.append({
                "slot": slot,
                "handle": handle,
                "reply_to": target,
                "text": _clip(content),
                "outcome": vocab.get(row.status) or recorded,
                "scheduled_at": scheduled_at.isoformat() if scheduled_at else None,
                "platform_post_id": row.platform_post_id,
                "platform_post_url": row.platform_post_url,
                "connection_id": str(row.social_connection_id) if row.social_connection_id else None,
                "post_id": str(row.post_id),
            })
        event["replies"] = lines
