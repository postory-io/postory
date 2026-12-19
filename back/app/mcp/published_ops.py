"""Read the durable delivery ledger of one connected social account, or of all.

The platform archive loses posts deleted there and can lag a successful
Threads/Bluesky send. Direct publishes live in PublishTask, scheduled sends in
ScheduledPost; neither is inferred from the imported archive.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import lazyload

from app.mcp import links
from app.mcp.accounts import merged_read_connections
from app.mcp.common import (
    publish_platforms, bad_cursor, decode_cursor, encode_cursor, handles_for,
    iso, page_envelope,
)

LIST_DEFAULT = 20
LIST_CAP = 50
TEXT_CAP = 140
COVERAGE = (
    "Postory delivery records of the account or accounts read, including direct "
    "posts later deleted on the platform. A post deleted through Postory has "
    "deleted_from_platform and no permalink; other platform links are not "
    "checked for current availability. Posts made directly on the platform, "
    "deliveries to a disconnected account, and scheduled records deleted with "
    "their Postory draft or connection are not available here."
)


#: Who deletes a sent post from its network (first page only).
DELETE_NOTE = (
    "No tool deletes a post from its network; only the user can, by hand in Postory "
    "(each post's menu on the Published tab): {url}"
)
DELETE_HINT_ID = "delete_from_network"
#: A cursor's account when the page reads every one.
ALL_ACCOUNTS = "all"


def _cursor(cursor: str | None, scope: str, since: datetime, until: datetime):
    if not cursor:
        return None
    payload = decode_cursor(cursor)
    try:
        at = datetime.fromisoformat(payload["a"])
        row_id = UUID(payload["i"])
        if (
            at.tzinfo is None or payload["c"] != scope
            or payload["f"] != iso(since) or payload["t"] != iso(until)
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise bad_cursor()
    return at, row_id


def _text(parts) -> tuple[str, int]:
    if not isinstance(parts, list):
        return "", 0
    first = parts[0] if parts else None
    text = first.get("text") if isinstance(first, dict) else ""
    return text if isinstance(text, str) else "", len(parts)


def _item(row, source: str, at: datetime) -> dict:
    text, count = _text(row.resolved_parts)
    partial = row.status not in ("success", "published")
    active = row.status in ("pending", "publishing", "processing")
    body = {
        "id": str(row.id),
        "source": source,
        "post_id": str(row.post_id),
        "status": "in_progress" if active else "partial" if partial else "published",
        "delivered_at": iso(at),
        "text": text[:TEXT_CAP],
    }
    part_count = count or int(row.published_part_count or 0)
    if part_count:
        body["part_count"] = part_count
    if partial or row.published_part_count:
        body["published_part_count"] = int(row.published_part_count or 0)
    if partial:
        # The exact instant of the first successful thread part is not stored.
        # The DB row's last update is not a claimed platform timestamp.
        body["time_basis"] = "last_attempt_end" if source == "publish_now" and row.completed_at else "record_updated"
    if source == "scheduled":
        body["scheduled_at"] = iso(row.scheduled_at)
    if len(text) > TEXT_CAP:
        body["text_truncated"] = True
    if row.platform_post_url:
        body["permalink"] = row.platform_post_url
    if row.created_via:
        body["created_via"] = row.created_via
    return body


def run_list_published(caller, params: dict) -> dict:
    from app.database import SessionLocal
    from app.mcp.drafts_ops import caller_user
    from app.mcp.user_time import localize
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    db = SessionLocal()
    try:
        user = caller_user(db, caller)
        # One account, or every one when several are connected, none is named
        # and there is no default, as ``list_scheduled`` and ``list_drafts``.
        connections = merged_read_connections(
            db, caller, params["connection_id"], platforms=publish_platforms(),
        )
        account_ids = [c.id for c in connections]
        platforms = {c.platform for c in connections}
        scope = str(account_ids[0]) if len(account_ids) == 1 else ALL_ACCOUNTS
        since, until, limit = params["since"], params["until"], params["limit"]
        cursor = _cursor(params["cursor"], scope, since, until)
        direct_at = func.coalesce(PublishTask.completed_at, PublishTask.updated_at)
        scheduled_at = func.coalesce(ScheduledPost.published_at, ScheduledPost.updated_at)

        direct = db.query(PublishTask).filter(
            PublishTask.user_id == user.id,
            PublishTask.social_connection_id.in_(account_ids),
            PublishTask.platform.in_(platforms),
            or_(PublishTask.status == "success", PublishTask.published_part_count > 0),
            direct_at >= since, direct_at < until,
        )
        scheduled = db.query(ScheduledPost).options(
            lazyload(ScheduledPost.social_connection),
            lazyload(ScheduledPost.post),
        ).filter(
            ScheduledPost.user_id == user.id,
            ScheduledPost.social_connection_id.in_(account_ids),
            ScheduledPost.mode != "reminder",
            or_(ScheduledPost.status == "published", ScheduledPost.published_part_count > 0),
            scheduled_at >= since, scheduled_at < until,
        )
        if cursor is not None:
            at, row_id = cursor
            direct = direct.filter(or_(direct_at < at, and_(direct_at == at, PublishTask.id < row_id)))
            scheduled = scheduled.filter(or_(
                scheduled_at < at, and_(scheduled_at == at, ScheduledPost.id < row_id)
            ))
        direct_rows = direct.order_by(direct_at.desc(), PublishTask.id.desc()).limit(limit + 1).all()
        scheduled_rows = scheduled.order_by(
            scheduled_at.desc(), ScheduledPost.id.desc()
        ).limit(limit + 1).all()
        merged = [
            (_item(row, "publish_now", row.completed_at or row.updated_at),
             row.completed_at or row.updated_at, row.id, row.social_connection_id)
            for row in direct_rows
        ] + [
            (_item(row, "scheduled", row.published_at or row.updated_at),
             row.published_at or row.updated_at, row.id, row.social_connection_id)
            for row in scheduled_rows
        ]
        merged.sort(key=lambda entry: (entry[1], entry[2]), reverse=True)
        page = merged[:limit]
        from app.models.post import Post
        from app.services.posts.published import platform_deleted_ids

        # A delivery may be a reply; the snapshot alone does not say. A draft
        # deleted from Postory has no Post row, so report unknown in that case.
        post_ids = [UUID(entry[0]["post_id"]) for entry in page]
        kinds = {
            str(post_id): "reply" if reply_to else "post"
            for post_id, reply_to in db.query(
                Post.id, Post.reply_to_platform_post_id,
            ).filter(Post.user_id == user.id, Post.id.in_(post_ids)).all()
        } if post_ids else {}
        # Deleted from its platform through Postory: the link would open
        # nothing, so it is dropped and the item says why (the web list's rule,
        # ``services/posts/published.platform_deleted_ids``).
        gone = platform_deleted_ids(db, [entry[2] for entry in page])
        handles = handles_for(connections)
        accounts = {
            c.id: {"id": str(c.id), "platform": c.platform, "handle": handles.get(c.id)}
            for c in connections
        }
        for item, _, row_id, account_id in page:
            if len(connections) > 1:
                item["account"] = accounts[account_id]
            item["kind"] = kinds.get(item["post_id"], "unknown")
            if row_id in gone:
                item.pop("permalink", None)
                item["deleted_from_platform"] = True
        has_more = len(merged) > limit
        next_cursor = None
        if has_more and page:
            _, last_at, last_id, _ = page[-1]
            next_cursor = encode_cursor({
                "a": iso(last_at), "i": str(last_id), "c": scope,
                "f": iso(since), "t": iso(until),
            })
        body = page_envelope(
            [entry[0] for entry in page], has_more=has_more,
            next_cursor=next_cursor,
        )
        if len(connections) == 1:
            body["account"] = accounts[account_ids[0]]
        else:
            body["accounts"] = list(accounts.values())
        body["period"] = {"since": iso(since), "until": iso(until)}
        if params["cursor"] is None:
            body["coverage"] = COVERAGE
            # No AI app deletes a sent post from its network; the
            # user does, by hand (REST words by ``hint_id``: the API may).
            body["note"] = DELETE_NOTE.format(url=links.published_url())
            body["hint_id"] = DELETE_HINT_ID
        return localize(body, user)
    finally:
        db.close()
