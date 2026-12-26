"""The calendar's Published feed: every delivery that went out.

A publication is either a ``scheduled_posts`` row or a direct ``publish_tasks``
row (``models/publish_task.py``: the two never record the same delivery). The
feed lists both, through one query each, each by when it went out
(``scheduled_delivered_at``, ``_delivered_at``), not when it was planned: a
reminder marked published days early, or a delivery that went out after
midnight, sits on its real day.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import and_, func, tuple_
from sqlalchemy.orm import Query, Session, selectinload

from app.models.platform_deletion import DONE_STATUSES, PlatformDeletion
from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.schemas.calendar import (
    DirectPublication,
    DirectPublicationMedia,
    Publication,
    PublicationsPage,
)
from app.schemas.post_label import PostLabelResponse
from app.services.mcp_client_names import author_fields, prime_client_names
from app.services.networks.catalog import delivery_post_type
from app.services.post_labels import labels_for_row, prime_labels
from app.services.post_variants import effective_post_content, effective_post_parts
from app.services.posts import not_a_reply
from app.services.posts.published import CARD_CONNECTION_COLUMNS
from app.services.publish import added_comment
from app.services.publish.direct import ACTIVE_TASK_STATUSES
from app.services.publish.waiting import next_part
from app.services.scheduled_posts_serialize import _scheduled_post_to_response, prime_page


def _delivered_at():
    """When a direct delivery went out; a row from before ``completed_at`` was
    written falls back to when it was asked for (``publisher/reply_gate``)."""
    return func.coalesce(PublishTask.completed_at, PublishTask.created_at)


def scheduled_delivered_at():
    """When a scheduled row went out; one with no ``published_at`` recorded
    falls back to its planned time."""
    return func.coalesce(ScheduledPost.published_at, ScheduledPost.scheduled_at)


def _direct_publications(
    db: Session,
    user_id: UUID,
    social_connection_id: Optional[UUID],
    publishing: bool = False,
) -> Query:
    """The user's successful direct deliveries, with ``publishing`` those still
    going out too (a thread waiting on its next part).

    Joined to the post and the account, like a scheduled row (which cascades
    with both): a meter-only row of a session publish (no saved post), a reply
    to a received reply (``not_a_reply``, the calendar's own clause) and a row
    whose account was disconnected have no card, so they are not counted either.
    """
    q = (
        db.query(PublishTask, Post, SocialConnection)
        .join(Post, and_(Post.id == PublishTask.post_id, Post.user_id == user_id))
        .join(SocialConnection, SocialConnection.id == PublishTask.social_connection_id)
        .filter(
            PublishTask.user_id == user_id,
            PublishTask.status.in_(("success", *ACTIVE_TASK_STATUSES) if publishing else ("success",)),
            not_a_reply(),
        )
        .options(CARD_CONNECTION_COLUMNS)
    )
    if social_connection_id is not None:
        q = q.filter(PublishTask.social_connection_id == social_connection_id)
    return q


def _scheduled_publications(
    db: Session,
    user_id: UUID,
    social_connection_id: Optional[UUID],
) -> Query:
    """The user's published scheduled rows, posts only (the scheduled-posts
    list's own reply clause). Its card reads the account's display columns only."""
    q = db.query(ScheduledPost).options(
        selectinload(ScheduledPost.social_connection).load_only(
            SocialConnection.platform,
            SocialConnection.platform_username,
            SocialConnection.platform_display_name,
            SocialConnection.platform_avatar_url,
        )
    ).filter(
        ScheduledPost.user_id == user_id,
        ScheduledPost.status == "published",
        db.query(Post.id).filter(Post.id == ScheduledPost.post_id, not_a_reply()).exists(),
    )
    if social_connection_id is not None:
        q = q.filter(ScheduledPost.social_connection_id == social_connection_id)
    return q


#: The Published feed's page size: the default, and the most one request reads.
PUBLICATIONS_PAGE = 30
PUBLICATIONS_PAGE_MAX = 100


class InvalidCursor(ValueError):
    """A ``cursor`` this service did not write."""


def encode_cursor(delivered_at: datetime, row_id: UUID) -> str:
    return f"{delivered_at.isoformat()}|{row_id}"


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw_at, raw_id = cursor.split("|", 1)
        at = datetime.fromisoformat(raw_at)
        row_id = UUID(raw_id)
    except ValueError as exc:
        raise InvalidCursor(cursor) from exc
    if at.tzinfo is None:
        raise InvalidCursor(cursor)
    return at, row_id


def list_publications(
    db: Session,
    user_id: UUID,
    cursor: Optional[str] = None,
    limit: int = PUBLICATIONS_PAGE,
    social_connection_id: Optional[UUID] = None,
    no_account_only: bool = False,
    *,
    direct_only: bool = False,
    publishing: bool = False,
    delivered_from: Optional[datetime] = None,
    delivered_to: Optional[datetime] = None,
) -> PublicationsPage:
    """The Published feed, newest delivery first, one page after ``cursor``.

    Scheduled and "Publish now" deliveries in one order, by when each went
    out (``(delivered_at, id)`` descending; the ids are UUIDs, unique across
    both tables). Keyset paging with no date floor: the feed reaches the
    user's first publication, one bounded read per page (a
    183-day window stopped it before).

    The calendar grid asks for ``direct_only`` within its window
    (``delivered_from``/``delivered_to``, inclusive): it reads its scheduled
    rows from the scheduled-posts list, and a "Publish now" delivery has no
    such row, so without this it never drew one. ``publishing``
    adds the ones still going out, at the moment they started: a thread with an
    hour between its parts was on no calendar until its last part went out.
    """
    if no_account_only:
        # Every delivery has an account, so the "no account" scope is empty.
        return PublicationsPage(publications=[])
    limit = max(1, min(limit, PUBLICATIONS_PAGE_MAX))
    after = decode_cursor(cursor) if cursor else None

    sched_at = scheduled_delivered_at()
    sched_q = _scheduled_publications(db, user_id, social_connection_id)
    direct_at = _delivered_at()
    direct_q = _direct_publications(db, user_id, social_connection_id, publishing)
    if after is not None:
        sched_q = sched_q.filter(tuple_(sched_at, ScheduledPost.id) < tuple_(*after))
        direct_q = direct_q.filter(tuple_(direct_at, PublishTask.id) < tuple_(*after))
    if delivered_from is not None:
        sched_q = sched_q.filter(sched_at >= delivered_from)
        direct_q = direct_q.filter(direct_at >= delivered_from)
    if delivered_to is not None:
        sched_q = sched_q.filter(sched_at <= delivered_to)
        direct_q = direct_q.filter(direct_at <= delivered_to)
    scheduled = (
        []
        if direct_only
        else sched_q.order_by(sched_at.desc(), ScheduledPost.id.desc()).limit(limit + 1).all()
    )
    direct = direct_q.order_by(direct_at.desc(), PublishTask.id.desc()).limit(limit + 1).all()

    entries: list[tuple[datetime, UUID, object]] = [
        (sp.published_at or sp.scheduled_at, sp.id, sp) for sp in scheduled
    ] + [(row[0].completed_at or row[0].created_at, row[0].id, row) for row in direct]
    entries.sort(key=lambda e: (e[0], e[1]), reverse=True)
    page, more = entries[:limit], len(entries) > limit

    page_scheduled = [obj for _, _, obj in page if isinstance(obj, ScheduledPost)]
    page_direct = [obj for _, _, obj in page if not isinstance(obj, ScheduledPost)]
    prime_page(db, page_scheduled)
    cards = dict(zip((task.id for task, _, _ in page_direct), _direct_cards(db, page_direct)))
    publications = [
        Publication(delivered_at=at, scheduled_post=_scheduled_post_to_response(obj))
        if isinstance(obj, ScheduledPost)
        else Publication(delivered_at=at, direct=cards[row_id])
        for at, row_id, obj in page
    ]
    last_at, last_id, _ = page[-1] if page else (None, None, None)
    return PublicationsPage(
        publications=publications,
        next_cursor=encode_cursor(last_at, last_id) if more else None,
    )


def _direct_cards(db: Session, rows: list) -> list[DirectPublication]:
    """The cards of ``(task, post, conn)`` rows, in their order."""
    if not rows:
        return []
    prime_labels(db, {post.id for _, post, _ in rows})
    prime_client_names(db, {who.mcp_grant_id for task, post, _ in rows for who in (task, post)})
    gone = {
        delivery_id
        for (delivery_id,) in db.query(PlatformDeletion.delivery_id).filter(
            PlatformDeletion.delivery_id.in_([task.id for task, _, _ in rows]),
            # The root part goes last (``publish/platform_delete``: newest first).
            PlatformDeletion.part_index == 0,
            PlatformDeletion.status.in_(DONE_STATUSES),
        )
    }
    return [_direct_publication(task, post, conn, task.id in gone, labels_for_row(post))
            for task, post, conn in rows]


def _direct_publication(
    task: PublishTask, post: Post, conn: SocialConnection, deleted: bool, labels
) -> DirectPublication:
    """One card: the copy that went out (the dispatch's frozen snapshot), else
    the post's current copy for the account, as a scheduled card reads it."""
    snapshot = [p for p in (task.resolved_parts or []) if isinstance(p, dict)]
    parts = effective_post_parts(post, conn)
    content = (snapshot[0].get("text") if snapshot else None) or effective_post_content(post, conn)
    media = next(
        (m for m in sorted(post.media or [], key=lambda m: m.position) if m.status == "uploaded"),
        None,
    )
    ids = [pid for pid in (task.platform_post_ids or []) if pid] or (
        [task.platform_post_id] if task.platform_post_id else []
    )
    return DirectPublication(
        id=task.id,
        post_id=post.id,
        social_connection_id=conn.id,
        social_connection_platform=conn.platform,
        social_connection_username=conn.platform_username,
        social_connection_display_name=conn.platform_display_name,
        social_connection_avatar_url=conn.platform_avatar_url,
        delivered_at=task.completed_at or task.created_at,
        content=content,
        is_thread=len(parts) > 1,
        part_count=len(parts),
        published_part_count=task.published_part_count or 0,
        publishing=task.status != "success",
        next_part=next_part(task),
        failure_code=added_comment.shown_code(task),
        platform_post_url=task.platform_post_url,
        has_platform_ids=bool(ids),
        platform_deleted=deleted,
        preview_media=(
            DirectPublicationMedia(url=media.public_url, media_type=media.media_type)
            if media is not None and media.public_url
            else None
        ),
        **author_fields(post, task),
        labels=[PostLabelResponse.model_validate(lab) for lab in labels],
        post_type=delivery_post_type(conn.platform, task.resolved_parts, post, conn.id),
    )
