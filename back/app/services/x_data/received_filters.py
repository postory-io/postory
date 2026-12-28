"""SQL filters over received replies that look at the user's own answer posts.

``received_read`` owns the archive's rule for "answered"; this module owns the
rules that read the ANSWER the user wrote in Postory — a ``Post`` carrying
``reply_to_platform_post_id`` (``pending_answers``). Kept apart because
``received_read`` is near the file cap and both Home and the Data page need
these clauses to agree.

Every clause is correlated to ``XReceivedReply``, so it composes with any query
over that table — the Data page's keyset feed, its coverage count, Home's
grouped counts — and the same predicate drives the count and the list.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session, aliased

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.x_received_reply import XReceivedReply

from .pending_answers import PENDING_POST_STATUSES, WILL_SEND

#: The Data page's ``answer`` filter values.
ANSWER_FILTERS = ("failed",)


def owner_of(connection_id):
    """SQL scalar: the user who owns this connection (answers are per user)."""
    return (
        select(SocialConnection.user_id)
        .where(SocialConnection.id == connection_id)
        .scalar_subquery()
    )


def failed_answer_clause(owner_id):
    """``EXISTS`` a failed answer that the page DISPLAYS for this received reply.

    ``pending_answers`` marks an answer ``failed`` when the post is
    ``scheduled``, no delivery row will still send on its own, and one row
    failed. It shows one answer per received reply (``_pick``): scheduled beats
    draft, then the newest. A failed answer is scheduled, so it is the one shown
    unless a NEWER scheduled answer to the same reply exists — an old failure
    already replaced by a healthy queued answer is not something to fix.
    """
    answer = aliased(Post)
    newer = aliased(Post)
    failed_row = aliased(ScheduledPost)
    live_row = aliased(ScheduledPost)
    return exists().where(
        answer.user_id == owner_id,
        answer.reply_to_platform_post_id == XReceivedReply.platform_post_id,
        answer.status == "scheduled",
        exists().where(failed_row.post_id == answer.id, failed_row.status == "failed"),
        ~exists().where(live_row.post_id == answer.id, live_row.status.in_(WILL_SEND)),
        ~exists().where(
            newer.user_id == owner_id,
            newer.reply_to_platform_post_id == answer.reply_to_platform_post_id,
            newer.status == "scheduled",
            newer.created_at > answer.created_at,
        ),
    )


def no_pending_answer_clause(owner_id):
    """No draft or queued answer of the user's to this received reply."""
    pending = aliased(Post)
    return ~exists().where(
        pending.user_id == owner_id,
        pending.reply_to_platform_post_id == XReceivedReply.platform_post_id,
        pending.status.in_(PENDING_POST_STATUSES),
    )


def answer_on_its_way_clause(owner_id):
    """``EXISTS`` an answer of the user's to the received reply that is queued, sending or sent (a live delivery)
    but not yet stored as its answer: it is no longer to answer, on Home, in the chat, over MCP and the API."""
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


def answer_filter(connection_id, answer: Optional[str]):
    """The Data page's ``answer`` filter, or ``None`` when it is not set.

    ``failed`` keeps the received replies whose displayed answer failed to send
    — the list Home's ``failed_replies`` row opens, counted by the same clause.
    """
    if answer is None:
        return None
    if answer not in ANSWER_FILTERS:
        raise ValueError(f"unknown answer filter: {answer!r}")
    return failed_answer_clause(owner_of(connection_id))


def received_query(
    db: Session, connection_id, *, unanswered_only: bool = True, since=None, until=None,
    post_id: Optional[str] = None, run_id=None, include_low_quality: bool = False,
    under_my_posts_only: bool = False, q: Optional[str] = None,
    author: Optional[str] = None, reply_id: Optional[str] = None,
):
    """The MCP listing's row set — its filters, no order, no page.

    One definition for both readers, so ``count_received`` counts exactly the
    rows ``list_received`` pages through.

    ``under_my_posts_only`` keeps only replies whose thread the user started
    (``root_is_mine``). Without it the distinction is readable only as an
    absence in the payload (``mcp/received_ops._agent_item`` omits ``root``
    there), so "answer everything under my own posts" was a classification the
    agent had to be trusted with rather than a filter it could ask for.
    """
    # Deferred: received_read imports this predicate; it owns answered status.
    from .received_read import unanswered_clause, LOW_QUALITY_SECTIONS
    from .content import text_match_clause
    from sqlalchemy import func

    query = db.query(XReceivedReply).filter(
        XReceivedReply.social_connection_id == connection_id,
        XReceivedReply.unavailable_at.is_(None),
    )
    if unanswered_only:
        # One whose answer waits in the queue is refused a second (``reply_target``): the chat was given nine of them
        # back as "the next 10".
        query = query.filter(unanswered_clause(connection_id), ~answer_on_its_way_clause(owner_of(connection_id)))
    if since is not None:
        query = query.filter(XReceivedReply.posted_at >= since)
    if until is not None:
        query = query.filter(XReceivedReply.posted_at < until)
    if post_id:
        query = query.filter(
            (XReceivedReply.parent_post_id == post_id) | (XReceivedReply.conversation_id == post_id)
        )
    if run_id is not None:
        query = query.filter(XReceivedReply.import_run_id == run_id)
    if under_my_posts_only:
        query = query.filter(XReceivedReply.root_is_mine.is_(True))
    if not include_low_quality:
        query = query.filter(
            (XReceivedReply.section.is_(None)) | (~XReceivedReply.section.in_(LOW_QUALITY_SECTIONS))
        )
    match = text_match_clause(XReceivedReply, q)
    if match is not None:
        query = query.filter(match)
    if author:
        query = query.filter(func.lower(XReceivedReply.author_username) == author)
    if reply_id:
        query = query.filter(XReceivedReply.platform_post_id == reply_id)
    return query



__all__ = [
    "ANSWER_FILTERS",
    "answer_filter",
    "answer_on_its_way_clause",
    "failed_answer_clause",
    "no_pending_answer_clause",
    "owner_of",
]
