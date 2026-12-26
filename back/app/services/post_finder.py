"""Find any of the user's posts for the Postory Agent.

The SCHEDULE planner sees the board and a 30-day CALENDAR list (``studio_plan.calendar_items``);
a post the user names that is in neither — on another account, published, archived, dated
in the past or further ahead — is found here from the planner's structured search: the
accounts, statuses, local dates and topic keywords it read (``SchedulePlan.find``). Code only
narrows; the model picks the post from the candidates by meaning: keywords
are a substring filter (``posts.listing.list_posts``'s ``q``), and when they match nothing
the same filters run without them, the most recent first.

Each candidate is a calendar-list item (``studio_plan.calendar_items``'s shape) with
``found: True`` and its standing read from its deliveries, never ``Post.status`` alone — a
post that went out is ``archived`` in the posts table (``post_status``):

* ``kind="scheduled"`` — queued, publishing now or failed (``status`` the delivery's), with
  its live ``deliveries`` (what a move or cancel acts on);
* ``kind="published"`` — went out (``at`` its latest delivery, ``connection_ids`` where);
* ``kind="archived"`` — archived by hand, never sent;
* ``kind="draft"`` — a draft, ``undated`` when it has no date.

A post that failed on an account and still waits on the user (the "failed publishes" badge's
rule, ``delivery_supersede.live_task_failure_clause`` and ``live_failure_clause``) carries
``failed_connection_ids`` beside its kind — partly published or still queued, partly failed, or
a draft none of whose accounts got it — and a ``failed`` search finds it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.user import User

#: Most candidates one search gives the planner.
FIND_LIMIT = 12
#: The statuses a search may ask for.
STATUSES = ("draft", "scheduled", "published", "failed", "archived")
#: Keywords one search runs (each its own ``q``).
MAX_KEYWORDS = 3
_LIVE = ("pending", "reminded", "publishing")


def _uuid(value: Any) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _iso(value: Optional[datetime]) -> Optional[str]:
    from app.services.studio_actions import _iso as iso

    return iso(value)


#: A found line's preview: longer than a calendar line's first words, so the planner picks by meaning
#: ("evening walks" sat past a draft's first 100 characters).
FOUND_PREVIEW_CHARS = 300


def _standing(post: Post, rows: list[ScheduledPost], delivered: list, published_at: Optional[datetime],
              failed_direct: Sequence = (), failed_rows: Sequence = ()) -> dict:
    """One post as a calendar-list item (module docstring)."""
    from app.services.post_variants import draft_target_ids
    from app.services.studio_plan import _draft_text, _preview

    item: dict[str, Any] = {"found": True, "post_id": str(post.id),
                            "preview": _preview(_draft_text(post), FOUND_PREVIEW_CHARS)}
    live = sorted((r for r in rows if r.status in _LIVE), key=lambda r: r.scheduled_at)
    failed = sorted((r for r in rows if r.status == "failed"), key=lambda r: r.scheduled_at)
    on_rows = live or (failed if not delivered else [])
    if on_rows:
        ids = list(dict.fromkeys(str(r.social_connection_id) for r in on_rows))
        status = "publishing" if any(r.status == "publishing" for r in on_rows) else on_rows[0].status
        item.update(kind="scheduled", status=status, at=_iso(on_rows[0].scheduled_at), connection_ids=ids,
                    scheduled_post_id=str(on_rows[0].id),
                    # Each its own status, mode and time: one line holds them all, an op takes only the ones it fits.
                    deliveries=[{"scheduled_post_id": str(r.id), "connection_id": str(r.social_connection_id),
                                 "status": r.status, "mode": r.mode, "at": _iso(r.scheduled_at)} for r in on_rows])
    elif delivered:
        if published_at is None:
            out = [r.published_at or r.scheduled_at for r in rows if r.status == "published"]
            published_at = max(out) if out else None
        item.update(kind="published", at=_iso(published_at),
                    connection_ids=list(dict.fromkeys(str(c) for c in delivered)))
    else:
        ids = draft_target_ids(post) or list(dict.fromkeys(str(r.social_connection_id) for r in rows))
        dated = post.event_date is not None and post.event_date != post.created_at
        kind = "archived" if post.status == "archived" else "draft"
        item.update(kind=kind, at=_iso(post.event_date) if dated else None, connection_ids=ids)
        if kind == "draft" and not dated:
            item["undated"] = True
    # A line that is itself the failed deliveries says so by its status; any other names where it failed.
    missed = [*failed_direct, *(() if item.get("status") == "failed" else failed_rows)]
    if missed:
        item["failed_connection_ids"] = list(dict.fromkeys(str(c) for c in missed))
    item["connection_id"] = (item.get("connection_ids") or [None])[0]
    return item


def _matches(item: dict, wanted: set) -> bool:
    """Whether a found item is of a status the search asked for (a live failed Publish now is ``failed``)."""
    own = "failed" if item.get("status") == "failed" else item["kind"]
    return own in wanted or ("failed" in wanted and bool(item.get("failed_connection_ids")))


def _items(db: Session, user: User, posts: Sequence[Post], delivered: dict, published_at: dict) -> list[dict]:
    """``posts`` as items, in order (one query for all their deliveries)."""
    from app.models.publish_task import PublishTask
    from app.services.delivery_supersede import live_failure_clause, live_task_failure_clause

    ids = [p.id for p in posts]
    rows: dict = {}
    failed_direct: dict = {}
    failed_rows: dict = {}
    if ids:
        for row in db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id, ScheduledPost.post_id.in_(ids)):
            rows.setdefault(row.post_id, []).append(row)
        for post_id, connection_id in db.query(PublishTask.post_id, PublishTask.social_connection_id).filter(
                PublishTask.user_id == user.id, PublishTask.post_id.in_(ids), live_task_failure_clause()):
            failed_direct.setdefault(post_id, []).append(connection_id)
        for post_id, connection_id in db.query(ScheduledPost.post_id, ScheduledPost.social_connection_id).filter(
                ScheduledPost.user_id == user.id, ScheduledPost.post_id.in_(ids),
                ScheduledPost.social_connection_id.isnot(None), live_failure_clause()):
            failed_rows.setdefault(post_id, []).append(connection_id)
    return [_standing(p, rows.get(p.id, []), delivered.get(p.id) or [], published_at.get(p.id),
                      failed_direct.get(p.id, ()), failed_rows.get(p.id, ())) for p in posts]


def _search(db: Session, user: User, connection_ids: Sequence, wanted: set, date_from, date_to,
            words: Sequence[str], limit: int) -> list[dict]:
    from app.schemas.post import PostListFilters
    from app.services.posts.listing import list_posts

    # A sent post is read from the Published tab's own query too: All's one page holds the newest drafts and
    # queued posts first, so a post that went out before them was never among its rows.
    # A failed search reads the Failed tab's own query too: a failed Publish now's post is a draft or went
    # out elsewhere, and All's one page may not reach it.
    groups = ([("all", None)] if wanted - {"archived", "published"} else []) + (
        [("published", None)] if "published" in wanted else []) + (
        [("archived", None)] if "archived" in wanted else []) + (
        [("scheduled", "failed")] if "failed" in wanted else [])
    accounts = [str(c) for c in connection_ids] or [None]
    posts: dict = {}
    delivered: dict = {}
    published_at: dict = {}
    for group, delivery in groups:
        for account in accounts:
            for word in list(words) or [None]:
                page = list_posts(db, user, PostListFilters(
                    status=group, delivery=delivery, connection_id=account, q=word, date_from=date_from,
                    date_to=date_to, limit=limit,
                ))
                for post, _conn in page.rows:
                    posts.setdefault(post.id, post)
                delivered.update(page.delivered_by_post)
                published_at.update({k: v for k, v in page.published_at_by_post.items() if v is not None})
    items = [i for i in _items(db, user, list(posts.values()), delivered, published_at) if _matches(i, wanted)]
    # Soonest-ahead and latest-past both near the top: by time, newest first; undated last.
    items.sort(key=lambda i: i.get("at") or "", reverse=True)
    return items[:limit]


def find_posts(
    db: Session,
    user: User,
    *,
    connection_ids: Iterable = (),
    statuses: Iterable[str] = (),
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    keywords: Iterable[str] = (),
    limit: int = FIND_LIMIT,
) -> tuple[list[dict], bool]:
    """``(items, matched)``: the user's posts the filters fit (module docstring), at most
    ``limit``; ``matched`` False when keywords were given and found nothing, so the items are the
    same filters' most recent posts. Accounts not the user's are dropped (none left: every account)."""
    from app.models.social_connection import SocialConnection

    wanted = {s for s in statuses if s in STATUSES} or set(STATUSES)
    asked = [u for u in (_uuid(c) for c in connection_ids) if u is not None]
    accounts = [str(c) for (c,) in db.query(SocialConnection.id).filter(
        SocialConnection.user_id == user.id, SocialConnection.id.in_(asked))] if asked else []
    words = list(dict.fromkeys(w.strip() for w in keywords if isinstance(w, str) and len(w.strip()) >= 2))
    words = words[:MAX_KEYWORDS]
    found = _search(db, user, accounts, wanted, date_from, date_to, words, limit)
    if not found and words and wanted != set(STATUSES):
        # The planner's status is its guess at where the post stands ("reschedule" → scheduled); one that
        # went out reads published, not that: the words on any status, the planner then answers honestly.
        found = _search(db, user, accounts, set(STATUSES), date_from, date_to, words, limit)
    if found or not words:
        return found, bool(found) or not words
    return _search(db, user, accounts, wanted, date_from, date_to, [], limit), False


def post_items(db: Session, user: User, post_ids: Iterable) -> list[dict]:
    """The user's posts ``post_ids`` as items (the posts the last turn acted on), in order."""
    from app.services.posts.serialize import load_delivered_connection_ids

    ids = [u for u in (_uuid(i) for i in post_ids) if u is not None]
    if not ids:
        return []
    found = {p.id: p for p in db.query(Post).filter(Post.user_id == user.id, Post.id.in_(ids),
                                                     Post.status != "session_shadow")}
    posts = [found[i] for i in dict.fromkeys(ids) if i in found]
    return _items(db, user, posts, load_delivered_connection_ids(db, [p.id for p in posts]), {})


def published_links(db: Session, user: User, post_ids: Iterable) -> dict[str, list[dict]]:
    """``{post id: [{"connection_id", "link"}]}`` of each post's newest copy on each account it went out on, for a
    chat's tool result; ``{"connection_id", "deleted": True}`` for a copy deleted from its network through Postory;
    nothing for a copy whose link is not known. A ``limited_use`` network's copy (YouTube) is linked at its page in
    Postory: a tool result stays in the chat's events, so the network's own link never goes in (privacy §14k)."""
    from app.mcp.links import draft_url
    from app.services.networks.registry import limited_use
    from app.services.posts.published import load_published_deliveries

    out: dict[str, list[dict]] = {}
    ids = [u for u in (_uuid(i) for i in post_ids) if u is not None]
    for post_id, copies in load_published_deliveries(db, user.id, ids).items():
        seen: set = set()
        for copy in copies:
            if copy.social_connection_id in seen:
                continue
            seen.add(copy.social_connection_id)
            link = draft_url(post_id) if limited_use(copy.platform) else copy.platform_post_url
            if copy.platform_deleted:
                fact: dict[str, Any] = {"deleted": True}
            elif link:
                fact = {"link": link}
            else:
                continue
            out.setdefault(str(post_id), []).append({"connection_id": str(copy.social_connection_id), **fact})
    return out


__all__ = ["FIND_LIMIT", "MAX_KEYWORDS", "STATUSES", "find_posts", "post_items", "published_links"]
