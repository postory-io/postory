"""What the Plan tab's cards show and move: each post whole (plan, stage 2).

``studio_plan.week_plan`` lists the asked accounts' rows. A card is a post at one
time on every account it goes to, so :func:`plan_group` adds the same post's rows
at that time on the accounts outside the list (another of the user's accounts, or
one the filter hides), and each row's own facts: the files, who made it and
its exact status. The Plan moves a card only with all of them
(``UpdateDeliveryPlanRequest.expect_whole_group``), and an account outside the list
never adds a post or a free slot of its own.

Reads only, a fixed number of queries whatever the week holds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence
from uuid import UUID

from sqlalchemy.orm import Session, lazyload

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User


@dataclass
class PlanGroup:
    """The shown rows with their facts, and the same posts' rows outside the list."""

    items: list[dict]
    group_items: list[dict] = field(default_factory=list)
    group_connections: list[SocialConnection] = field(default_factory=list)


def _instant(value: datetime) -> datetime:
    """``value`` to the millisecond, as the browser reads it: a card's one time."""
    at = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return at.astimezone(timezone.utc).replace(microsecond=at.microsecond // 1000 * 1000)


def source_rows(rows: Iterable[ScheduledPost], moved: Iterable[ScheduledPost]) -> list[ScheduledPost]:
    """The rows of ``rows`` sharing a time with a ``moved`` one that the Plan shows
    on its card: the group a whole-group move must name."""
    from app.services.studio_plan import _PLAN_STATUSES

    times = {_instant(row.scheduled_at) for row in moved if row.scheduled_at}
    return [row for row in rows
            if row.status in _PLAN_STATUSES and row.scheduled_at and _instant(row.scheduled_at) in times]


def _media_facts(m) -> dict:
    return {
        "url": m.public_url,
        "media_type": m.media_type,
        "mime_type": m.mime_type,
        "duration_seconds": m.duration_seconds,
        "width": m.width,
        "height": m.height,
    }


def _post_media(post: Post | None) -> list[dict]:
    """Part 1's files, else the first thread part's that has any (``lib/postMedia.ts``)."""
    if post is None:
        return []
    parts = [post.media] + [seg.media for seg in sorted(post.segments, key=lambda s: s.position)]
    for media in parts:
        shown = [m for m in sorted(media or [], key=lambda x: x.position) if m.status == "uploaded"]
        if shown:
            return [_media_facts(m) for m in shown]
    return []


def _frozen_parts(sp: ScheduledPost) -> list[list[str]]:
    """The media ids of each part of a frozen copy (``_approved_delivery``'s condition); none: the live draft."""
    if sp.parts_confirmed_at is None:
        return []
    return [[str(v) for v in (item.get("media_ids") or [])]
            for item in (sp.resolved_parts or []) if isinstance(item, dict)]


def _frozen_media(db: Session, user: User, rows: Sequence[ScheduledPost]) -> dict[Any, list[dict]]:
    """Each frozen row's files, read by the ids its approved copy names (one query)."""
    parts = {row.id: _frozen_parts(row) for row in rows}
    ids = {mid for row_parts in parts.values() for part in row_parts for mid in part}
    by_id: dict[str, dict] = {}
    if ids:
        from app.models.post_media import PostMedia

        found = db.query(PostMedia).filter(
            PostMedia.id.in_(ids), PostMedia.user_id == user.id, PostMedia.status == "uploaded")
        by_id = {str(m.id): _media_facts(m) for m in found}
    out = {}
    for row_id, row_parts in parts.items():
        if row_parts:
            shown = [[by_id[mid] for mid in part if mid in by_id] for part in row_parts]
            out[row_id] = next((part for part in shown if part), [])
    return out


def _delivery_facts(sp: ScheduledPost, frozen: dict[Any, list[dict]]) -> dict:
    from app.services.mcp_client_names import client_identity_for_row, identity_fields
    from app.services.publish import async_delivery
    from app.services.publish.waiting import next_part
    from app.services.scheduled_posts_serialize import _platform_deleted, _superseded

    tiktok = (sp.confirmed_settings or {}).get("tiktok_state") or {}
    return {
        "mode": sp.mode,
        "failure_code": sp.failure_code,
        "media_reason": sp.media_reason,
        "published_part_count": sp.published_part_count,
        "delivery_stage": (async_delivery.stage(sp)
                           if sp.status == "publishing" and not sp.published_part_count else None),
        "next_part": next_part(sp),
        "platform_deleted": _platform_deleted(sp),
        "superseded": _superseded(sp),
        "tiktok_inbox": sp.status == "published" and tiktok.get("phase") == "inbox",
        "created_via": sp.created_via,
        "media": frozen[sp.id] if sp.id in frozen else _post_media(sp.post),
        **identity_fields(client_identity_for_row(sp)),
    }


def _draft_facts(post: Post) -> dict:
    from app.services.mcp_client_names import client_identity_for_row, identity_fields

    return {"created_via": post.created_via, "media": _post_media(post),
            **identity_fields(client_identity_for_row(post))}


def plan_group(
    db: Session, user: User, items: list[dict], connections: Sequence[SocialConnection]
) -> PlanGroup:
    """``week_plan``'s ``items`` with each post row's facts, and the rows of the same
    posts at the same time on accounts not in ``connections`` (module docstring)."""
    from app.services.mcp_client_names import prime_client_names
    from app.services.scheduled_posts_serialize import prime_platform_deleted, prime_superseded
    from app.services.studio_plan import _PLAN_STATUSES, _delivery_text, _preview

    post_items = [item for item in items if item["kind"] != "slot"]
    if not post_items:
        return PlanGroup(items)
    listed = {c.id for c in connections}
    cards: dict[tuple, dict] = {}
    for item in post_items:
        cards.setdefault((item["kind"], item["post_id"], _instant(item["at"])), item)

    queued = {UUID(item["post_id"]) for item in post_items if item["kind"] == "scheduled"}
    rows = (
        db.query(ScheduledPost)
        .options(lazyload(ScheduledPost.social_connection))
        .filter(ScheduledPost.user_id == user.id, ScheduledPost.post_id.in_(queued),
                ScheduledPost.status.in_(_PLAN_STATUSES))
        .order_by(ScheduledPost.scheduled_at.asc(), ScheduledPost.id.asc())
        .all()
    ) if queued else []
    rows = [row for row in rows if ("scheduled", str(row.post_id), _instant(row.scheduled_at)) in cards]
    draft_ids = {UUID(item["post_id"]) for item in post_items if item["kind"] == "draft"}
    drafts = db.query(Post).filter(Post.user_id == user.id, Post.id.in_(draft_ids)).all() if draft_ids else []

    prime_platform_deleted(db, rows)
    prime_superseded(db, rows)
    prime_client_names(db, [row.mcp_grant_id for row in rows] + [post.mcp_grant_id for post in drafts])
    frozen = _frozen_media(db, user, rows)
    by_delivery = {str(row.id): row for row in rows}
    by_post = {str(post.id): post for post in drafts}

    shown: list[dict] = []
    for item in items:
        facts: dict = {}
        if item["kind"] == "scheduled" and item["id"] in by_delivery:
            facts = _delivery_facts(by_delivery[item["id"]], frozen)
        elif item["kind"] == "draft" and item["post_id"] in by_post:
            facts = _draft_facts(by_post[item["post_id"]])
        shown.append({**item, **facts})

    from app.services.plan_limits import paused_connection_ids

    paused = paused_connection_ids(db, user.id)  # a channel paused until paid for is no account
    group_items: list[dict] = []
    for row in rows:
        if row.social_connection_id in listed or row.social_connection_id in paused:
            continue
        card = cards[("scheduled", str(row.post_id), _instant(row.scheduled_at))]
        group_items.append({
            "id": str(row.id),
            "kind": "scheduled",
            "connection_id": str(row.social_connection_id),
            "at": row.scheduled_at,
            "post_id": str(row.post_id),
            "scheduled_post_id": str(row.id),
            "status": row.status,
            "text": _preview(_delivery_text(row), 140),
            "from_this_chat": card["from_this_chat"],
            **_delivery_facts(row, frozen),
        })
    group_items += _draft_rows(db, user, post_items, by_post, listed | paused)
    wanted = {UUID(item["connection_id"]) for item in group_items}
    group_connections = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == user.id, SocialConnection.id.in_(wanted))
        .order_by(SocialConnection.id.asc())
        .all()
    ) if wanted else []
    return PlanGroup(shown, group_items, group_connections)


def _draft_rows(db, user, post_items, by_post, listed) -> list[dict]:
    """Each shown dated draft's live accounts outside the list, as rows of its card."""
    from app.services.post_variants import draft_target_ids
    from app.services.studio_plan import _draft_text, _preview

    cards = {item["post_id"]: item for item in post_items if item["kind"] == "draft"}
    targets = {pid: draft_target_ids(by_post[pid]) for pid in cards if pid in by_post}
    ids = {cid for found in targets.values() for cid in found}
    live = {
        str(row.id): row.id
        for row in db.query(SocialConnection.id).filter(
            SocialConnection.user_id == user.id, SocialConnection.id.in_(ids))
    } if ids else {}
    return [
        {
            "id": f"draft:{pid}:{cid}",
            "kind": "draft",
            "connection_id": cid,
            "at": cards[pid]["at"],
            "post_id": pid,
            "text": _preview(_draft_text(by_post[pid]), 140),
            "from_this_chat": cards[pid]["from_this_chat"],
            **_draft_facts(by_post[pid]),
        }
        for pid, found in targets.items()
        for cid in found
        if cid in live and live[cid] not in listed
    ]


def disconnected_ids(db: Session, user: User, connection_ids: Iterable) -> list[str]:
    """The ids among ``connection_ids`` that are no longer an account of the user's (or are paused until paid for)."""
    wanted = list(dict.fromkeys(str(cid) for cid in connection_ids if cid))
    uuids = []
    for raw in wanted:
        try:
            uuids.append(UUID(raw))
        except ValueError:
            continue
    if not uuids:
        return []
    from app.services.plan_limits import paused_connection_ids

    paused = paused_connection_ids(db, user.id)  # paused until paid for: as if disconnected
    live = {str(row.id) for row in db.query(SocialConnection.id).filter(
        SocialConnection.user_id == user.id, SocialConnection.id.in_(uuids)) if row.id not in paused}
    return [str(cid) for cid in uuids if str(cid) not in live]


__all__ = ["PlanGroup", "disconnected_ids", "plan_group", "source_rows"]
