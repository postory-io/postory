"""The posts list's ``status=published``: posts with a delivery that went out.

A post that went out has no status of its own (it is ``archived`` once every
delivery settled, ``scheduled`` while another is still due), so the Published
tab asks by delivery instead: a ``scheduled_posts`` row ``published`` or a
``publish_tasks`` row ``success`` — the same set the calendar's publications feed
counts (``services/calendar_history.py``), a direct row only while its account
is still connected. Each post sits at its latest delivery (``published_at``),
which orders the page, keys its cursor and answers the date filter.
"""

from uuid import UUID

from sqlalchemy import func, select, union_all
from sqlalchemy.orm import Load, Session, lazyload

from app.models.platform_deletion import DONE_STATUSES, PlatformDeletion
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.schemas.post import PublishedDeliveryResponse
from app.services.mcp_client_names import client_identity_for_grant, prime_client_names
from app.services.publish import added_comment
from app.services.publish.waiting import next_part

#: The account columns a delivery card reads. The full entity drags its
#: last_posts/last_replies mirrors (up to ~1 MB, repeated on every joined row)
#: and three Fernet decrypts (``posts/listing.py`` does the same).
CARD_CONNECTION_COLUMNS = Load(SocialConnection).load_only(
    SocialConnection.platform,
    SocialConnection.platform_username,
    SocialConnection.platform_display_name,
    SocialConnection.platform_avatar_url,
)


def published_at_subquery(user_id, connection_id: UUID | None = None):
    """``(post_id, published_at)`` for each of the user's posts that went out.

    With ``connection_id`` only deliveries to that account count, so the post
    sits at its latest delivery there.
    """
    scheduled = select(
        ScheduledPost.post_id.label("post_id"),
        func.coalesce(ScheduledPost.published_at, ScheduledPost.scheduled_at).label("at"),
    ).where(ScheduledPost.user_id == user_id, ScheduledPost.status == "published")
    direct = (
        select(
            PublishTask.post_id.label("post_id"),
            func.coalesce(PublishTask.completed_at, PublishTask.created_at).label("at"),
        )
        .join(SocialConnection, SocialConnection.id == PublishTask.social_connection_id)
        .where(
            PublishTask.user_id == user_id,
            PublishTask.status == "success",
            PublishTask.post_id.isnot(None),
        )
    )
    if connection_id is not None:
        scheduled = scheduled.where(ScheduledPost.social_connection_id == connection_id)
        direct = direct.where(PublishTask.social_connection_id == connection_id)
    delivered = union_all(scheduled, direct).subquery("delivered")
    return (
        select(
            delivered.c.post_id.label("post_id"),
            func.max(delivered.c.at).label("published_at"),
        )
        .group_by(delivered.c.post_id)
        .subquery("published")
    )


def _tiktok_phase(row) -> str | None:
    """How a TikTok delivery ended (``tiktok_delivery``): "inbox" for an upload left in the creator's inbox."""
    return ((row.confirmed_settings or {}).get("tiktok_state") or {}).get("phase")


def platform_deleted_ids(db: Session, delivery_ids) -> set[UUID]:
    """Which of these deliveries (``scheduled_posts`` or ``publish_tasks`` ids)
    Postory deleted from their platform, in one query: the root part's
    ``platform_deletions`` row (``part_index`` 0, the last one a delete removes:
    ``publish/platform_delete`` goes newest first) is done. Its permalink would
    open nothing. A post deleted directly on the platform is not known here.
    """
    ids = list(delivery_ids)
    if not ids:
        return set()
    return {
        delivery_id
        for (delivery_id,) in db.query(PlatformDeletion.delivery_id).filter(
            PlatformDeletion.delivery_id.in_(ids),
            PlatformDeletion.part_index == 0,
            PlatformDeletion.status.in_(DONE_STATUSES),
        )
    }


def load_published_deliveries(
    db: Session, user_id, post_ids: list, first_connection_id: UUID | None = None
) -> dict[UUID, list[PublishedDeliveryResponse]]:
    """Each post's copies that went out, newest first, on every account: two
    queries for the page plus one for deletions. An account picked in the list
    chooses its posts, never hides where else they went; its copies
    (``first_connection_id``) come first, so the card's time is the one
    ``published_at_subquery`` placed the post by.

    A copy deleted from its platform (its root part's ``platform_deletions`` row
    done) keeps its row but loses its link: the permalink would open nothing.
    """
    if not post_ids:
        return {}
    scheduled = (
        db.query(ScheduledPost, SocialConnection)
        .join(SocialConnection, SocialConnection.id == ScheduledPost.social_connection_id)
        .filter(
            ScheduledPost.user_id == user_id,
            ScheduledPost.post_id.in_(post_ids),
            ScheduledPost.status == "published",
        )
        # sp.post is never read here: skip its selectin load.
        .options(CARD_CONNECTION_COLUMNS, lazyload(ScheduledPost.post))
    )
    direct = (
        db.query(PublishTask, SocialConnection)
        .join(SocialConnection, SocialConnection.id == PublishTask.social_connection_id)
        .filter(
            PublishTask.user_id == user_id,
            PublishTask.post_id.in_(post_ids),
            PublishTask.status == "success",
        )
        .options(CARD_CONNECTION_COLUMNS)
    )
    rows = [("scheduled", sp, conn, sp.published_at or sp.scheduled_at) for sp, conn in scheduled]
    rows += [("direct", pt, conn, pt.completed_at or pt.created_at) for pt, conn in direct]
    if not rows:
        return {}

    gone = platform_deleted_ids(db, [row.id for _, row, _, _ in rows])
    prime_client_names(db, [row.mcp_grant_id for _, row, _, _ in rows])

    out: dict[UUID, list[PublishedDeliveryResponse]] = {}
    for kind, row, conn, at in sorted(rows, key=lambda r: (r[2].id == first_connection_id, r[3]), reverse=True):
        identity = client_identity_for_grant(db, row.mcp_grant_id)
        out.setdefault(row.post_id, []).append(
            PublishedDeliveryResponse(
                kind=kind,
                id=row.id,
                social_connection_id=conn.id,
                platform=conn.platform,
                username=conn.platform_username,
                display_name=conn.platform_display_name,
                avatar_url=conn.platform_avatar_url,
                published_at=at,
                platform_post_url=None if row.id in gone else (row.platform_post_url or None),
                platform_deleted=row.id in gone,
                created_via=row.created_via,
                client_kind=identity.kind if identity else None,
                client_label=identity.label if identity else None,
                published_part_count=row.published_part_count or 0,
                failure_code=added_comment.shown_code(row),
                tiktok_inbox=_tiktok_phase(row) == "inbox",
                next_part=next_part(row),
            )
        )
    return out
