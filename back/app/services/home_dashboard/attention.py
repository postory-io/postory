"""What needs the user's attention: the start page's strip,
``GET /api/home/attention``."""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.home import (
    HomeAttention,
    HomeAttentionAccount,
    HomeAttentionRead,
    HomeFailedReplies,
    HomeStaleStyle,
    HomeUnansweredComments,
)
from app.services.connectors import connections_for_list
from app.services.home_dashboard.content import scheduled_attention_counts
from app.services.home_dashboard.coverage import resolve_scope
from app.services.home_dashboard.extras import archive_ids_in_scope, failed_replies_section
from app.services.home_dashboard.sections import accounts_section
from app.services import plan_limits
from app.services.home_dashboard.style import stale_styles_section


def scope_or_404(
    connections: list[SocialConnection], connection_id: Optional[uuid.UUID]
) -> Optional[SocialConnection]:
    """The caller's own connection named by ``connection_id``; a foreign or
    unknown id is a 404, never a silently unscoped answer."""
    scope = resolve_scope(connections, connection_id)
    if connection_id is not None and scope is None:
        raise HTTPException(status_code=404, detail="Connection not found")
    return scope


#: How far back the strip counts comments still to answer.
UNANSWERED_DAYS = 7


def _answer_on_its_way(owner_id):
    """``EXISTS`` an answer of the user's to the received reply that is queued,
    sending or sent (a live delivery) but not yet stored as its answer."""
    from sqlalchemy import exists, or_

    from app.models.post import Post
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.models.x_received_reply import XReceivedReply

    live_task = exists().where(
        PublishTask.post_id == Post.id, PublishTask.status.in_(("pending", "publishing", "success")),
    )
    live_slot = exists().where(
        ScheduledPost.post_id == Post.id,
        ScheduledPost.status.in_(("pending", "publishing", "reminded", "published")),
    )
    return exists().where(
        Post.user_id == owner_id,
        Post.social_connection_id == XReceivedReply.social_connection_id,
        Post.reply_to_platform_post_id == XReceivedReply.platform_post_id,
        or_(live_task, live_slot),
    )


def unanswered_comments_section(
    db: Session, user: User, connections: list[SocialConnection],
    scope: Optional[SocialConnection], *, now: Optional[datetime] = None,
) -> list[HomeUnansweredComments]:
    """Per channel in scope whose comments Postory reads (``RECEIVED_PLATFORMS``): comments of the last
    :data:`UNANSWERED_DAYS` days in threads rooted at the user's own post, with
    no answer (stored or on its way) and no failed one (``failed_replies`` counts
    those, so one comment is never two rows). Read from what is stored: no refresh, no
    charge — the chat's ``get_replies_to_answer`` refreshes when the user asks."""
    from sqlalchemy import func

    from app.mcp.accounts import RECEIVED_PLATFORMS
    from app.models.x_received_reply import XReceivedReply
    from app.services.x_data.received_filters import failed_answer_clause, received_query

    since = (now or datetime.now(timezone.utc)) - timedelta(days=UNANSWERED_DAYS)
    in_scope = [c for c in connections if (scope is None or c.id == scope.id) and c.platform in RECEIVED_PLATFORMS]
    out: list[HomeUnansweredComments] = []
    for conn in in_scope:
        count = (
            received_query(db, conn.id, unanswered_only=True, since=since, under_my_posts_only=True)
            .filter(~_answer_on_its_way(user.id))
            # A comment whose answer failed is the `failed_replies` row's, not a second row here.
            .filter(~failed_answer_clause(user.id))
            .with_entities(func.count(XReceivedReply.id))
            .scalar()
        ) or 0
        if count:
            out.append(HomeUnansweredComments(
                connection_id=conn.id, handle=conn.platform_username, platform=conn.platform, count=int(count),
            ))
    return sorted(out, key=lambda row: str(row.handle or ""))


def attention_section(
    db: Session,
    user: User,
    *,
    connections: list[SocialConnection],
    scope: Optional[SocialConnection],
    accounts: list[HomeAttentionAccount],
) -> tuple[
    list[HomeAttention], list[HomeFailedReplies], list[HomeStaleStyle], list[HomeUnansweredComments]
]:
    """The attention keys in scope, and the per-account rows behind three of them."""
    scope_id = scope.id if scope else None
    # Counts things to FIX, not delivery rows: one post that failed on three
    # accounts is one failed post. The bulletin says "N failed posts" and opens
    # the Scheduled tab, so it counts only what that tab can list — a failed
    # direct publish stays on its own tab (or in Studio) and is surfaced by the
    # app-wide "N failed publishes" button instead of a link to a list without it.
    failed, overdue = scheduled_attention_counts(db, user, scope_id)

    # X, Threads and Bluesky: every platform with an Account data archive.
    handles = {c.id: c.platform_username for c in connections}
    platforms = {c.id: c.platform for c in connections}
    failed_replies = failed_replies_section(
        db, user, archive_ids_in_scope(connections, scope), handles, platforms
    )

    scoped_accounts = [a for a in accounts if scope is None or a.connection_id == scope.id]
    reconnect = sum(1 for a in scoped_accounts if a.needs_reconnect)
    # Channels paused past the plan's channels are in no roster or scope:
    # one unscoped "N channels paused" prompt, by count only, leads to payment.
    suspended = len(plan_limits.paused_connection_ids(db, user.id)) if scope is None else 0
    stale_styles = stale_styles_section(db, connections, scope, accounts)
    unanswered = unanswered_comments_section(db, user, connections, scope)

    attention: list[HomeAttention] = []
    if failed:
        attention.append(HomeAttention(key="failed_posts", count=failed))
    if failed_replies:
        attention.append(
            HomeAttention(key="failed_replies", count=sum(f.count for f in failed_replies))
        )
    if overdue:
        attention.append(HomeAttention(key="overdue_reminders", count=overdue))
    if reconnect:
        attention.append(HomeAttention(key="reconnect", count=reconnect))
    if suspended:
        attention.append(HomeAttention(key="suspended_accounts", count=suspended))
    if stale_styles:
        attention.append(HomeAttention(key="stale_style", count=len(stale_styles)))
    if unanswered:
        attention.append(
            HomeAttention(key="unanswered_comments", count=sum(u.count for u in unanswered))
        )
    return attention, failed_replies, stale_styles, unanswered


def attention_read(
    db: Session, user: User, connection_id: Optional[uuid.UUID] = None
) -> HomeAttentionRead:
    """The start page's "needs attention" strip, scoped to one account or all.

    An account on a network the user may not use (a preview network after their
    access ended, ``registry.network_available``) is not one of their channels:
    no row, no count — the calendar's channel list drops it too."""
    from app.services.networks.registry import network_available

    connections = [c for c in connections_for_list(db, user.id) if network_available(user, c.platform)]
    scope = scope_or_404(connections, connection_id)
    accounts = accounts_section(db, user, connections=connections)
    attention, failed_replies, stale_styles, unanswered = attention_section(
        db, user, connections=connections, scope=scope, accounts=accounts
    )
    return HomeAttentionRead(
        scope_connection_id=scope.id if scope else None,
        attention=attention,
        accounts=accounts,
        failed_replies=failed_replies,
        stale_styles=stale_styles,
        unanswered_comments=unanswered,
    )
