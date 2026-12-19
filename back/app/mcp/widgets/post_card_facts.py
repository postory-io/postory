"""What the ``post_cards`` card reads from the database.

A write's answer is lean (``drafts_ops.draft_body(lean=True)`` carries no
text) and a schedule, cancel or bulk answer names ids only, so the card's
builder (``payloads_post_cards``) looks the posts up here, by the ids the
answer named, for the CALLER alone: every query filters on ``user_id``, a
post on another account's draft, a hidden ``session_shadow`` row or a post
aimed off the publishing platforms is simply absent. Bounded: at most
``MAX_POSTS`` posts and a constant number of queries for any page (no N+1).

The facts are plain dicts so the dev harness and the tests can hand the
builder their own (``FACTS_SHAPE`` below). Nothing here is the model's: the
card payload rides the result ``_meta`` only.

``FACTS_SHAPE``::

    {"tz": "Europe/Kyiv",
     "connections": {cid: {"platform", "handle", "name", "avatar_url"}},
     "posts": {post_id: {
         "status": "draft", "event_date": iso | None (``planned_date``),
         "text": "part 1", "parts": 3, "rest": ["part 2", "part 3"],
         "first_comment": bool, "accounts": [cid, ...] (primary first),
         "versions": {cid: {"text": "its part 1", "parts": n, "rest": [...], "own": bool}},
         "media": [{"url", "type"}],
         "deliveries": [{"id", "connection_id", "status", "at", "published_at",
                         "permalink", "error", "kind": "schedule"|"publish"}]}},
     "delivery_posts": {scheduled_post_id: post_id}}
"""

from __future__ import annotations

from typing import Iterable
from uuid import UUID

#: The most posts one card draws, and the deliveries it reads per card.
MAX_POSTS = 10
MAX_DELIVERIES = 30
#: The longest part read (an X Premium post's limit). The card shows a few lines
#: and "Show more"; the builder bounds what all its cards carry together.
TEXT_MAX = 25_000
#: The pictures a card carries per post (the kit shows the first and "+N").
MEDIA_MAX = 4
#: Delivery rows read per card at most (retries can leave several per account).
_ROW_CAP = 200
#: A draft's ``event_date`` this close to its ``created_at`` is the column's
#: default (``now()`` on create), not a date anyone planned.
_DEFAULT_SLACK_S = 60


def empty_facts() -> dict:
    return {"tz": "UTC", "connections": {}, "posts": {}, "delivery_posts": {}}


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def load_facts(user_id: UUID, post_ids: Iterable[str], delivery_ids: Iterable[str] = (),
               connection_ids: Iterable[str] = ()) -> dict:
    """The caller's own posts among ``post_ids`` (and the posts of the
    deliveries ``delivery_ids`` — a reschedule answer names those only), and
    the caller's own accounts among ``connection_ids`` even when no post row
    is found (a published post whose draft was deleted still shows its
    account). Runs on a worker thread; opens and closes its own session."""
    from sqlalchemy.orm import load_only

    from app.database import SessionLocal
    from app.mcp import networks
    from app.models.post import Post
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection
    from app.models.user import User
    from app.services.calendar_timezone import user_zone

    posts_wanted = [UUID(p) for p in list(dict.fromkeys(post_ids))[:MAX_POSTS]]
    deliveries_wanted = [UUID(d) for d in list(dict.fromkeys(delivery_ids))[:MAX_DELIVERIES]]
    accounts_named = {str(UUID(c)) for c in list(dict.fromkeys(connection_ids))[:MAX_POSTS]}
    facts = empty_facts()
    db = SessionLocal()
    try:
        user = db.query(User).options(load_only(User.id, User.calendar_preferences)).filter(
            User.id == user_id).first()
        if user is None:
            return facts
        facts["tz"] = user_zone(user)[0]
        if deliveries_wanted:
            for sp_id, post_id in db.query(ScheduledPost.id, ScheduledPost.post_id).filter(
                ScheduledPost.user_id == user_id, ScheduledPost.id.in_(deliveries_wanted),
            ).all():
                facts["delivery_posts"][str(sp_id)] = str(post_id)
                if post_id not in posts_wanted and len(posts_wanted) < MAX_POSTS:
                    posts_wanted.append(post_id)
        if not posts_wanted and not accounts_named:
            return facts
        connections = {
            str(c.id): c for c in db.query(SocialConnection).options(load_only(
                SocialConnection.id, SocialConnection.platform, SocialConnection.platform_username,
                SocialConnection.platform_display_name, SocialConnection.platform_avatar_url,
            )).filter(
                SocialConnection.user_id == user_id,
                SocialConnection.platform.in_(networks.publish_platforms()),
            ).all()
        }
        rows = db.query(Post).filter(
            Post.user_id == user_id, Post.id.in_(posts_wanted), Post.status != "session_shadow",
        ).all() if posts_wanted else []
        found = [p for p in rows if _in_scope(p, connections)]
        for post in found:
            facts["posts"][str(post.id)] = _post_facts(post, connections)
        _deliveries(db, user_id, [p.id for p in found], facts)
        used = {cid for p in facts["posts"].values() for cid in p["accounts"]}
        used |= {d["connection_id"] for p in facts["posts"].values() for d in p["deliveries"]}
        used |= accounts_named
        facts["connections"] = {cid: _connection(connections[cid]) for cid in used if cid in connections}
        return facts
    finally:
        db.close()


def _in_scope(post, connections: dict) -> bool:
    """A post with no account yet, or aimed at one of the caller's X, Threads
    or Bluesky accounts (``common.require_post_in_scope``'s rule)."""
    return post.social_connection_id is None or str(post.social_connection_id) in connections


def planned_date(event_date, created_at) -> str | None:
    """A draft's planned day, or None when ``event_date`` is only the create
    default (``models.post.Post.event_date``: ``now()`` on create, so every
    draft has one). A draft card shows "Draft" then, never its creation time
    as if it were a slot."""
    if event_date is None:
        return None
    if created_at is not None and abs((event_date - created_at).total_seconds()) <= _DEFAULT_SLACK_S:
        return None
    return _iso(event_date)


def _connection(conn) -> dict:
    return {
        "platform": conn.platform,
        "handle": conn.platform_username,
        "name": conn.platform_display_name,
        "avatar_url": conn.platform_avatar_url,
    }


def _post_facts(post, connections: dict) -> dict:
    from app.services.post_variants import (
        canonical_post_parts,
        draft_target_ids,
        effective_post_parts,
        has_own_version,
    )

    shared = canonical_post_parts(post)
    accounts = draft_target_ids(post, connections)
    settings = post.per_connection_settings or {}
    versions = {}
    for cid in accounts:
        texts = effective_post_parts(post, connections.get(cid) or cid)
        versions[cid] = {
            "text": (texts[0] if texts else "")[:TEXT_MAX],
            "parts": len(texts) or 1,
            "rest": [t[:TEXT_MAX] for t in texts[1:]],
            "own": has_own_version(settings.get(cid)),
        }
    media = [
        {"url": m.public_url, "type": m.media_type}
        for m in sorted(post.media or [], key=lambda m: m.position)
        if getattr(m, "status", None) != "deleted"
    ][:MEDIA_MAX]
    return {
        "status": post.status,
        "event_date": planned_date(post.event_date, post.created_at),
        "text": (shared[0] if shared else "")[:TEXT_MAX],
        "parts": len(shared) or 1,
        "rest": [t[:TEXT_MAX] for t in shared[1:]],
        "first_comment": bool(post.first_comment),
        "accounts": accounts,
        "versions": versions,
        "media": media,
        "deliveries": [],
    }


def _deliveries(db, user_id: UUID, post_ids: list, facts: dict) -> None:
    """Each post's scheduled deliveries and publish-now tasks, one query each."""
    if not post_ids:
        return
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services.publish.error_summary import public_delivery_error

    sp = ScheduledPost
    for row in db.query(
        sp.id, sp.post_id, sp.social_connection_id, sp.status, sp.scheduled_at, sp.published_at,
        sp.platform_post_url, sp.failure_code, sp.last_error, sp.media_reason,
    ).filter(sp.user_id == user_id, sp.post_id.in_(post_ids)).order_by(sp.scheduled_at).limit(_ROW_CAP):
        facts["posts"][str(row.post_id)]["deliveries"].append({
            "id": str(row.id), "kind": "schedule",
            "connection_id": str(row.social_connection_id) if row.social_connection_id else None,
            "status": row.status, "at": _iso(row.scheduled_at), "published_at": _iso(row.published_at),
            "permalink": row.platform_post_url,
            "error": public_delivery_error(row.failure_code, row.last_error, row.status, row.media_reason),
        })
    pt = PublishTask
    for row in db.query(
        pt.id, pt.post_id, pt.social_connection_id, pt.status, pt.completed_at, pt.created_at,
        pt.platform_post_url, pt.failure_code, pt.last_error, pt.media_reason,
    ).filter(pt.user_id == user_id, pt.post_id.in_(post_ids)).order_by(pt.created_at).limit(_ROW_CAP):
        facts["posts"][str(row.post_id)]["deliveries"].append({
            "id": str(row.id), "kind": "publish",
            "connection_id": str(row.social_connection_id) if row.social_connection_id else None,
            "status": row.status, "at": _iso(row.completed_at or row.created_at),
            "published_at": _iso(row.completed_at), "permalink": row.platform_post_url,
            "error": public_delivery_error(row.failure_code, row.last_error, row.status, row.media_reason),
        })
    # Deleted from its platform through Postory: the card opens no dead link.
    from app.services.posts.published import platform_deleted_ids

    rows = [d for post in facts["posts"].values() for d in post["deliveries"]]
    gone = {str(i) for i in platform_deleted_ids(db, [UUID(d["id"]) for d in rows if d["permalink"]])}
    for delivery in rows:
        if delivery["id"] in gone:
            delivery["permalink"] = None


__all__ = ["MAX_DELIVERIES", "MAX_POSTS", "TEXT_MAX", "empty_facts", "load_facts", "planned_date"]
