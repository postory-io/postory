"""The posts list's Scheduled and Failed tabs: a post by its deliveries.

A post with a failed delivery stays ``scheduled`` (``post_status``), so the
status alone cannot tell the two tabs apart. ``delivery`` (the web's tabs)
asks for a post with a row of that kind: ``waiting`` — a scheduled post
still to go out (pending, publishing, or a reminder awaiting the user; the
calendar's Scheduled filter, ``statusFilter.ts``), ``failed`` — a failure no
later delivery to its account replaced (``delivery_supersede``). With an account
or a date range the row itself must be that account's and fall in the range, so
the tab's day is the day that delivery goes (or went) out.

A failed Publish now has no schedule row and leaves its post ``archived`` (its
other accounts got it) or ``draft`` (none did): Failed lists it by its
``publish_tasks`` row too (``live_task_failure_clause``, the "N failed
publishes" badge's rule), dated by its attempt, while Published keeps the
accounts that went out. ``load_failed_deliveries`` gives the list
each such failure, the account it missed and why.
"""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import Session, aliased

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.schemas.post_delivery import FailedDeliveryResponse, PublishingDeliveryResponse
from app.services.delivery_supersede import (
    live_failure_clause,
    live_task_failure_clause,
    task_attempted_at,
)
from app.services.post_status import UNSETTLED_STATUSES
from app.services.publish.direct import ACTIVE_TASK_STATUSES
from app.services.publish.waiting import next_part

DeliveryTab = Literal["waiting", "failed"]


def direct_failure_clause(
    connection_id: Optional[UUID] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
):
    """SQL: the post has a live failed Publish now (that account's, in the range)."""
    pt = aliased(PublishTask)
    where = [pt.post_id == Post.id, pt.user_id == Post.user_id, live_task_failure_clause(pt)]
    if connection_id is not None:
        where.append(pt.social_connection_id == connection_id)
    if date_from:
        where.append(task_attempted_at(pt) >= date_from)
    if date_to:
        where.append(task_attempted_at(pt) <= date_to)
    return exists().where(*where)


def delivery_tab_clause(
    tab: DeliveryTab,
    connection_id: Optional[UUID] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
):
    """SQL: the post is one the ``tab`` lists (module docstring), its status included."""
    sp = aliased(ScheduledPost)
    kind = sp.status.in_(UNSETTLED_STATUSES) if tab == "waiting" else live_failure_clause(sp)
    where = [sp.post_id == Post.id, sp.user_id == Post.user_id, kind]
    if connection_id is not None:
        where.append(sp.social_connection_id == connection_id)
    if date_from:
        where.append(sp.scheduled_at >= date_from)
    if date_to:
        where.append(sp.scheduled_at <= date_to)
    scheduled = and_(Post.status == "scheduled", exists().where(*where))
    if tab == "waiting":
        return scheduled
    return or_(scheduled, direct_failure_clause(connection_id, date_from, date_to))


def load_failed_deliveries(
    db: Session, user_id, post_ids: list
) -> dict[UUID, list[FailedDeliveryResponse]]:
    """Each post's live failed Publish now deliveries, newest attempt first (one query)."""
    if not post_ids:
        return {}
    # The account's four display fields only: the row carries its token and
    # post caches (``test_posts_list_query_shape``).
    rows = (
        db.query(
            PublishTask,
            SocialConnection.id,
            SocialConnection.platform,
            SocialConnection.platform_username,
            SocialConnection.platform_display_name,
            SocialConnection.platform_avatar_url,
        )
        .join(SocialConnection, SocialConnection.id == PublishTask.social_connection_id)
        .filter(
            PublishTask.user_id == user_id,
            PublishTask.post_id.in_(post_ids),
            live_task_failure_clause(),
        )
        .order_by(task_attempted_at().desc(), PublishTask.id.desc())
        .all()
    )
    out: dict[UUID, list[FailedDeliveryResponse]] = {}
    for task, conn_id, platform, username, display_name, avatar_url in rows:
        out.setdefault(task.post_id, []).append(FailedDeliveryResponse(
            id=task.id,
            social_connection_id=conn_id,
            platform=platform,
            username=username,
            display_name=display_name,
            avatar_url=avatar_url,
            failed_at=task.attempted_at or task.created_at,
            failure_code=task.failure_code,
            media_reason=task.media_reason,
            published_part_count=task.published_part_count or 0,
        ))
    return out


def load_publishing_deliveries(
    db: Session, user_id, post_ids: list
) -> dict[UUID, list[PublishingDeliveryResponse]]:
    """Each post's Publish now deliveries still going out, oldest first (one query):
    its card reads Publishing, and how far a thread waiting between parts got."""
    if not post_ids:
        return {}
    rows = (
        db.query(
            PublishTask,
            SocialConnection.id,
            SocialConnection.platform,
            SocialConnection.platform_username,
            SocialConnection.platform_display_name,
            SocialConnection.platform_avatar_url,
        )
        .join(SocialConnection, SocialConnection.id == PublishTask.social_connection_id)
        .filter(
            PublishTask.user_id == user_id,
            PublishTask.post_id.in_(post_ids),
            PublishTask.status.in_(ACTIVE_TASK_STATUSES),
        )
        .order_by(PublishTask.created_at, PublishTask.id)
        .all()
    )
    out: dict[UUID, list[PublishingDeliveryResponse]] = {}
    for task, conn_id, platform, username, display_name, avatar_url in rows:
        out.setdefault(task.post_id, []).append(PublishingDeliveryResponse(
            id=task.id,
            social_connection_id=conn_id,
            platform=platform,
            username=username,
            display_name=display_name,
            avatar_url=avatar_url,
            started_at=task.created_at,
            published_part_count=task.published_part_count or 0,
            next_part=next_part(task),
        ))
    return out
