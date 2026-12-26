"""What Studio reads of the user's calendar: the planner's numbered list
and the work panel's Plan week.

Both read only the user's own rows on the chat's accounts (X, Threads, Bluesky):

* :func:`calendar_items` — deliveries (queued, publishing now or failed, each with
  its ``status``) plus dated drafts for the next :data:`CONTEXT_DAYS` days — the
  horizon a chat may schedule to — then the user's undated drafts (the Drafts tab,
  most recent first, at most :data:`UNDATED_LIMIT` unless the calendar leaves more
  room), at most :data:`CONTEXT_LIMIT` in all, each with a
  :data:`PREVIEW_CHARS` preview. The SCHEDULE branch numbers them for its
  planner; an action may name only an item of this list or a post on the board
  (``agents/graph/pipeline/schedule_ops.py``);
* :func:`week_plan` — one window of the accounts' calendar: their free posting
  slots (``services/publish/queue.SlotQueue``: saved slots, else defaults, each
  free only when the pace lets a post in at that instant), the deliveries and the
  dated drafts, with this chat's posts marked. ``GET /api/sessions/{id}/plan``
  serves it to the Plan tab, and ``show_calendar`` / ``show_slots`` name its range.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional, Sequence
from uuid import UUID

from sqlalchemy import true
from sqlalchemy.orm import Session, lazyload

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.networks.registry import publish_platforms

#: The planner's list: how far ahead (the 30 days a chat schedules to, ``MCP_HORIZON``),
#: how many items, how long a preview. Was 14 days / 20 items on the chat's accounts:
#: "move my Dec 18 post" found nothing.
CONTEXT_DAYS = 30
CONTEXT_LIMIT = 40
PREVIEW_CHARS = 100
#: The undated drafts (the Drafts tab) the list keeps room for, whatever the calendar holds:
#: "put my 4 drafts into next week's free slots" found none — an undated draft's event_date
#: is its creation time, behind the dated window.
UNDATED_LIMIT = 15
#: The Plan tab's longest window (a week view asks for 7).
MAX_PLAN_DAYS = 14
#: Delivery statuses the Plan week shows: queued, out, failed — never a cancel.
_PLAN_STATUSES = ("pending", "publishing", "reminded", "published", "failed")
#: Deliveries the planner's list holds: queued, publishing now (named so, never moved)
#: and failed (a retry re-arms it).
_CONTEXT_STATUSES = ("pending", "reminded", "publishing", "failed")
#: A failed delivery's time is past: the list holds the last week's too ("retry post 2").
FAILED_BACK_DAYS = 7


def studio_platforms(user) -> tuple[str, ...]:
    """The platforms Studio schedules to for ``user`` — the MCP publishing set
    (``mcp/accounts.publish_platforms``): the registry's networks that are not
    paused, a network in preview only for an admin or app reviewer.
    Was a module constant, public networks only."""
    return tuple(publish_platforms(user))


def _uuid(value) -> Optional[UUID]:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _preview(text: Optional[str], limit: int = PREVIEW_CHARS) -> str:
    return " ".join(str(text or "").split())[:limit]


def chat_connections(db: Session, user: User, ids: Iterable) -> list[SocialConnection]:
    """The user's publishing accounts among ``ids``, in ``ids`` order (unknown,
    foreign, off-platform and paused-until-paid ids dropped)."""
    wanted = [cid for cid in (_uuid(raw) for raw in ids or []) if cid is not None]
    if not wanted:
        return []
    rows = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.user_id == user.id,
            SocialConnection.id.in_(wanted),
            SocialConnection.platform.in_(studio_platforms(user)),
        )
        .all()
    )
    from app.services.plan_limits import paused_connection_ids

    paused = paused_connection_ids(db, user.id)  # paused past the plan's channels: not the user's here
    by_id = {row.id: row for row in rows if row.id not in paused}
    return [by_id[cid] for cid in dict.fromkeys(wanted) if cid in by_id]


def in_account_order(db: Session, user: User, connections: Sequence[SocialConnection]) -> list[SocialConnection]:
    """``connections`` in the user's accounts' own order — the order ``GET /api/accounts``
    lists them (``connectors.read.connections_for_list``), which every Studio card and
    receipt names them in (front ``placementNetworks``). A reply line names its
    accounts in this order too ("on Threads, Bluesky"), never in a result's order."""
    from app.services.connectors.read import connections_for_list

    order = {row.id: n for n, row in enumerate(connections_for_list(db, user.id))}
    return sorted(connections, key=lambda row: order.get(row.id, len(order)))


def state_connection_ids(state) -> list[str]:
    """The chat's accounts, the main one first (``sessions.accounts.chat_account_ids``)."""
    from app.services.sessions.accounts import chat_account_ids

    return chat_account_ids(state)


def shown_connection_ids(state) -> list[str]:
    """What the chat shows (the Plan tab, the agent's calendar): its default, then every account its posts go to
    (``sessions.account_set.shown_account_ids``; each post owns its accounts)."""
    from app.services.sessions.account_set import shown_account_ids

    return shown_account_ids(state)


def _delivery_text(sp: ScheduledPost) -> str:
    from app.mcp.delivery_ops import _delivery_parts

    parts = _delivery_parts(sp)
    return parts[0] if parts else ""


def _draft_text(post: Post) -> str:
    from app.services.post_variants import effective_post_parts

    parts = effective_post_parts(post, post.social_connection_id) if post.social_connection_id else None
    return (parts[0] if parts else None) or post.content or ""


def _with_media(db: Session, posts: Sequence[Post]) -> set:
    """The ids of ``posts`` holding any file, on any part (one query)."""
    from app.models.post_media import PostMedia

    ids = [post.id for post in posts]
    if not ids:
        return set()
    rows = (db.query(PostMedia.post_id)
            .filter(PostMedia.post_id.in_(ids), PostMedia.unplaced.is_(False))
            .distinct().all())
    return {row[0] for row in rows}


def _blank(post: Post, with_media: set) -> bool:
    """A draft with nothing to post: no words in any part of any version and no file
    ("schedule a post" picked such a draft and preflight refused it)."""
    from app.services.post_variants import canonical_post_parts, effective_post_parts

    if post.id in with_media:
        return False
    parts = list(canonical_post_parts(post))
    if post.social_connection_id:
        parts += effective_post_parts(post, post.social_connection_id)
    return not any(str(part or "").strip() for part in parts)


def _deliveries(db, user, connection_ids, start, end, statuses) -> list[ScheduledPost]:
    return (
        db.query(ScheduledPost)
        .options(lazyload(ScheduledPost.social_connection))
        .filter(
            ScheduledPost.user_id == user.id,
            ScheduledPost.social_connection_id.in_(connection_ids),
            ScheduledPost.status.in_(statuses),
            ScheduledPost.scheduled_at >= start,
            ScheduledPost.scheduled_at < end,
        )
        .order_by(ScheduledPost.scheduled_at.asc(), ScheduledPost.id.asc())
        .all()
    )


def _dated_drafts(db, user, connection_ids, start, end) -> list[tuple[Post, list[str]]]:
    """The dated drafts in ``[start, end)`` that are for any of ``connection_ids``,
    each with those of its accounts (``post_variants.draft_target_ids``: its
    primary, then the accounts a several-account draft is also for), and those on
    no account (``[]``: an unschedule leaves one when its account lived only on the
    delivery; a schedule asks or takes the chat's, as :func:`_undated_drafts`')."""
    from app.services.post_variants import draft_target_ids

    wanted = [str(cid) for cid in connection_ids]
    rows = (
        db.query(Post)
        .filter(
            Post.user_id == user.id,
            Post.status == "draft",
            Post.event_date.isnot(None),
            # An undated draft: its event_date is only its creation time (the
            # column's default) — no time to show on the Plan or to hold a slot.
            Post.event_date != Post.created_at,
            Post.event_date >= start,
            Post.event_date < end,
        )
        .order_by(Post.event_date.asc(), Post.id.asc())
        .all()
    )
    out = []
    for post in rows:
        targets = draft_target_ids(post)
        ids = [cid for cid in targets if cid in wanted]
        if ids or not targets:  # another network's draft stays out
            out.append((post, ids))
    return out


def _undated_drafts(db, user, connection_ids, limit: int) -> list[tuple[Post, list[str]]]:
    """The user's undated drafts as the Drafts tab lists them (not a reply, most recent
    first), at most ``limit``: those for any of ``connection_ids``, each with those of its
    accounts, and those on no account (``[]``, a schedule asks or takes the chat's)."""
    from app.services.post_variants import draft_target_ids
    from app.services.posts.listing import not_a_reply

    wanted = [str(cid) for cid in connection_ids]
    query = (
        db.query(Post)
        .options(lazyload(Post.media))
        .filter(
            Post.user_id == user.id,
            Post.status == "draft",
            Post.event_date == Post.created_at,  # undated (see _dated_drafts)
            not_a_reply(),
        )
        .order_by(Post.event_date.desc(), Post.id.desc())
    )
    out: list[tuple[Post, list[str]]] = []
    offset, page = 0, max(limit, 1) * 4
    while len(out) < limit:
        rows = query.offset(offset).limit(page).all()
        for post in rows:
            targets = draft_target_ids(post)
            ids = [cid for cid in targets if cid in wanted]
            if ids or not targets:  # another network's draft (Instagram) is not Studio's to schedule
                out.append((post, ids))
        if len(rows) < page:
            break
        offset += page
    return out[:limit]


def calendar_items(
    db: Session,
    user: User,
    connection_ids: Sequence,
    *,
    now: Optional[datetime] = None,
    days: int = CONTEXT_DAYS,
    limit: int = CONTEXT_LIMIT,
) -> list[dict]:
    """The planner's list (module docstring), soonest first: one item per post and time
    (:func:`by_post`), ``{kind: "scheduled"|"draft", post_id, connection_id, connection_ids,
    at, preview}`` plus ``scheduled_post_id``, ``deliveries``, ``status`` and ``mode`` for deliveries;
    then the undated drafts, ``undated: True`` with ``at`` None and ``made_at`` their creation time.
    A draft on no account, dated or not, has ``connection_id`` None and ``connection_ids`` ``[]``. A draft with nothing to
    post (no words, no file: :func:`_blank`) is marked ``blank: True``."""
    ids = [c.id for c in chat_connections(db, user, connection_ids)]
    if not ids:
        return []
    start = _utc(now or datetime.now(timezone.utc))
    end = start + timedelta(days=days)
    items = [
        {
            "kind": "scheduled",
            "scheduled_post_id": str(sp.id),
            "post_id": str(sp.post_id),
            "connection_id": str(sp.social_connection_id),
            "at": _utc(sp.scheduled_at).isoformat(),
            "status": sp.status,
            "mode": sp.mode,
            "preview": _preview(_delivery_text(sp)),
        }
        for sp in _deliveries(db, user, ids, start, end, _CONTEXT_STATUSES)
        + _deliveries(db, user, ids, start - timedelta(days=FAILED_BACK_DAYS), start, ("failed",))
    ]
    dated_drafts = _dated_drafts(db, user, ids, start, end)
    items += [
        {
            "kind": "draft",
            "post_id": str(post.id),
            "connection_id": _accounts[0] if _accounts else None,
            "connection_ids": list(_accounts),
            "at": _utc(post.event_date).isoformat(),
            "preview": _preview(_draft_text(post)),
        }
        for post, _accounts in dated_drafts
    ]
    items.sort(key=lambda item: item["at"])
    dated = by_post(items)
    room = min(limit, max(UNDATED_LIMIT, limit - len(dated)))
    undated_drafts = _undated_drafts(db, user, ids, room)
    undated = [
        {
            "kind": "draft",
            "undated": True,
            "post_id": str(post.id),
            "connection_id": _accounts[0] if _accounts else None,
            "connection_ids": list(_accounts),
            "at": None,
            "made_at": _utc(post.created_at).isoformat() if post.created_at else None,
            "preview": _preview(_draft_text(post)),
        }
        for post, _accounts in undated_drafts
    ]
    drafts = [post for post, _accounts in dated_drafts + undated_drafts]
    with_media = _with_media(db, drafts)
    blank = {str(post.id) for post in drafts if _blank(post, with_media)}
    out = dated[:limit - len(undated)] + by_post(undated)
    for item in out:
        if item["kind"] == "draft" and item["post_id"] in blank:
            item["blank"] = True
    return out


def by_post(items: list[dict]) -> list[dict]:
    """One item per post, time and status: a post's deliveries at one time on X and
    Bluesky are one calendar post, as the Calendar shows it — "my Monday post" is one
    post, never two. Each keeps its first delivery's fields and lists
    every account in ``connection_ids`` and every delivery in ``deliveries``
    (``{scheduled_post_id, connection_id}``)."""
    out: list[dict] = []
    seen: dict[tuple, dict] = {}
    for item in items:
        key = (item["kind"], item["post_id"], item["at"], item.get("status"), item.get("mode"))
        first = seen.get(key)
        if first is None:
            accounts = item["connection_ids"] if "connection_ids" in item else [item["connection_id"]]
            first = seen[key] = {**item, "connection_ids": list(accounts)}
            first["deliveries"] = []
            out.append(first)
        elif item["connection_id"] and item["connection_id"] not in first["connection_ids"]:
            first["connection_ids"].append(item["connection_id"])
        if item.get("scheduled_post_id"):
            first["deliveries"].append({"scheduled_post_id": item["scheduled_post_id"],
                                        "connection_id": item["connection_id"]})
    return out


def _free_slots(db, connection, start: datetime, end: datetime) -> list[datetime]:
    """The account's free posting slots in ``[start, end)`` (none before now's lead)."""
    from app.services.publish.queue import SlotQueue, SlotsOff

    days = max(1, (end - start).days + 1)
    try:
        queue = SlotQueue(db, connection, after=start, horizon_days=days)
    except SlotsOff:
        return []  # slots off: no free-slot markers
    slots: list[datetime] = []
    while True:
        at = queue.take_next()
        if at is None or at >= end:
            return slots
        slots.append(at)


def week_plan(
    db: Session,
    user: User,
    connection_ids: Sequence,
    start: datetime,
    *,
    days: int = 7,
    chat_post_ids: Iterable[str] = (),
) -> list[dict]:
    """The Plan tab's window (module docstring), in time order. Each item
    ``{id, kind: "slot"|"scheduled"|"draft", connection_id, at}``; a post item adds
    ``post_id``, ``text``, ``from_this_chat`` and, for a delivery,
    ``scheduled_post_id`` and ``status``."""
    connections = chat_connections(db, user, connection_ids)
    if not connections:
        return []
    start = _utc(start)
    end = start + timedelta(days=max(1, min(days, MAX_PLAN_DAYS)))
    mine = {str(pid) for pid in chat_post_ids if pid}
    ids = [c.id for c in connections]
    items: list[dict] = []
    for sp in _deliveries(db, user, ids, start, end, _PLAN_STATUSES):
        items.append({
            "id": str(sp.id),
            "kind": "scheduled",
            "connection_id": str(sp.social_connection_id),
            "at": _utc(sp.scheduled_at),
            "post_id": str(sp.post_id),
            "scheduled_post_id": str(sp.id),
            "status": sp.status,
            "text": _preview(_delivery_text(sp), 140),
            "from_this_chat": str(sp.post_id) in mine,
        })
    # A draft for several accounts sits on each of their rows (the first keeps the
    # bare id a receipt points at), and takes that account's slot at its time; one on
    # no account has no row (the planner's list still holds it).
    taken: set[tuple[str, datetime]] = set()
    for post, accounts in _dated_drafts(db, user, ids, start, end):
        for n, cid in enumerate(accounts):
            at = _utc(post.event_date)
            taken.add((cid, at.replace(second=0, microsecond=0)))
            items.append({
                "id": f"draft:{post.id}" if n == 0 else f"draft:{post.id}:{cid}",
                "kind": "draft",
                "connection_id": cid,
                "at": at,
                "post_id": str(post.id),
                "text": _preview(_draft_text(post), 140),
                "from_this_chat": str(post.id) in mine,
            })
    for connection in connections:
        for at in _free_slots(db, connection, start, end):
            if (str(connection.id), _utc(at).replace(second=0, microsecond=0)) in taken:
                continue
            items.append({
                "id": f"slot:{connection.id}:{at.isoformat()}",
                "kind": "slot",
                "connection_id": str(connection.id),
                "at": at,
            })
    items.sort(key=lambda item: (item["at"], item["kind"] != "slot"))
    return items


def chat_first_at(
    db: Session,
    user: User,
    connection_ids: Sequence,
    start: datetime,
    chat_post_ids: Optional[Iterable[str]],
) -> Optional[datetime]:
    """When this chat's first post on the Plan falls at or after ``start``: its
    earliest delivery (a status the week shows) or dated draft on the chat's
    accounts, however far ahead — the Plan tab opens on that week. None when
    the chat has none. ``chat_post_ids`` None: any post on those accounts."""
    connections = chat_connections(db, user, connection_ids)
    mine = None if chat_post_ids is None else [pid for pid in (_uuid(raw) for raw in chat_post_ids) if pid]
    if not connections or mine == []:
        return None
    from app.services.post_variants import draft_target_ids

    start = _utc(start)
    ids = [c.id for c in connections]
    found: list[datetime] = []
    delivery = (
        db.query(ScheduledPost.scheduled_at)
        .filter(
            ScheduledPost.user_id == user.id,
            ScheduledPost.post_id.in_(mine) if mine is not None else true(),
            ScheduledPost.social_connection_id.in_(ids),
            ScheduledPost.status.in_(_PLAN_STATUSES),
            ScheduledPost.scheduled_at >= start,
        )
        .order_by(ScheduledPost.scheduled_at.asc())
        .first()
    )
    if delivery:
        found.append(_utc(delivery[0]))
    wanted = {str(cid) for cid in ids}
    drafts = (
        db.query(Post)
        .filter(
            Post.user_id == user.id,
            Post.id.in_(mine) if mine is not None else true(),
            Post.status == "draft",
            Post.event_date.isnot(None),
            Post.event_date != Post.created_at,  # undated (see _dated_drafts)
            Post.event_date >= start,
        )
        .order_by(Post.event_date.asc())
        .all()
    )
    for post in drafts:
        if wanted.intersection(draft_target_ids(post)):
            found.append(_utc(post.event_date))
            break
    return min(found) if found else None


def chat_post_ids(state) -> list[str]:
    """The saved drafts this chat made: its board posts' ``saved_draft_id`` and the
    posts its action receipts name."""
    ids = [
        str(post.get("saved_draft_id"))
        for post in list(state.get("posts") or []) + list(state.get("archived_posts") or [])
        if isinstance(post, dict) and post.get("saved_draft_id")
    ]
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    for entry in state.get(ACTION_CARDS_LOG_KEY) or []:
        for card in (entry or {}).get("cards") or []:
            if isinstance(card, dict) and card.get("post_id"):
                ids.append(str(card["post_id"]))
    return list(dict.fromkeys(ids))


__all__ = [
    "CONTEXT_DAYS",
    "CONTEXT_LIMIT",
    "MAX_PLAN_DAYS",
    "PREVIEW_CHARS",
    "UNDATED_LIMIT",
    "by_post",
    "calendar_items",
    "chat_connections",
    "chat_first_at",
    "chat_post_ids",
    "shown_connection_ids",
    "state_connection_ids",
    "week_plan",
]
