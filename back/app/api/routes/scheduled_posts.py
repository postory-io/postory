"""Scheduled posts API routes.

The bodies live in services: the row shaper in ``services/scheduled_posts_serialize.py``,
create and PATCH in ``services/scheduled_posts_write.py`` (which also declares the
delivery lock order). ``POST /re-arm`` and ``POST /{id}/publish-now`` are
``routes/scheduled_posts_actions.py``, included at the end of this router.
"""

from datetime import datetime
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.api.routes import scheduled_post_stats, scheduled_posts_actions
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.post import Post
from app.models.post_media import PostMedia  # noqa: F401  # imported for relationship loading side effects
from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from app.schemas.scheduled_post import (
    CreateScheduledPostsRequest,
    CreateScheduledPostsResponse,
    DeliveryPlanMutationResponse,
    ScheduledCountsResponse,
    ScheduledPostResponse,
    ScheduledPostsListResponse,
    UpdateDeliveryPlanRequest,
    UpdateScheduledPostRequest,
)
from app.services.calendar_history import scheduled_delivered_at
from app.services.delivery_supersede import live_failure_clause
from app.services.posts import not_a_reply
from app.services.posts.delivery_tabs import delivery_tab_clause
from app.services.post_status import UNSETTLED_STATUSES
from app.services.publish import ACTIVE_DELIVERY_STATUSES
from app.services.publish.delivery_remove import remove_delivery
from app.services.post_labels import carries_label
from app.services.scheduled_posts_serialize import _scheduled_post_to_response, prime_page
from app.services.scheduled_posts_write import (
    _create_scheduled_posts,
    _update_scheduled_post,
)

router = APIRouter(prefix="/v1/scheduled-posts", tags=["Scheduled Posts"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

# A post has one active future/manual delivery per destination. Keeping this
# invariant independent of mode prevents an automatic publish and a reminder
# for the same account from competing in the composer and at delivery time.
# The tuple itself now lives with the rules, in services/publish/schedule.py,
# and is re-exported here because callers and the drift guard read it from both.
__all__ = ["router", "ACTIVE_DELIVERY_STATUSES"]


@router.post("/", status_code=status.HTTP_201_CREATED)
@limiter.limit("60/minute")
def create_scheduled_posts(
    request: Request,
    body: CreateScheduledPostsRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> CreateScheduledPostsResponse:
    """Schedule a post to one or more social accounts.

    An entry gives a time, or ``when: "next_slot"`` for the account's next free
    posting slot. A time that breaks the account's posting pace is queued and
    named in ``pace_warnings`` (an AI app is refused there instead).
    """
    try:
        return _create_scheduled_posts(body, current_user, db)
    except Exception:
        db.rollback()  # the post row lock must not outlive a 4xx (see db_locks.py)
        raise


@router.put("/plans/{post_id}")
def update_delivery_plan(
    post_id: UUID,
    body: UpdateDeliveryPlanRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> DeliveryPlanMutationResponse:
    """Apply a multi-account schedule edit in one database transaction.

    The legacy create, row update, cancellation, and deletion endpoints remain
    available for focused actions. Composer saves use this endpoint so an error
    in one account cannot leave the rest of the delivery plan partially saved.
    """
    from app.services.scheduled_delivery_plan import apply_delivery_plan
    from app.services.schedule_token_check import (
        plan_auto_connections,
        verify_schedule_tokens,
    )

    from app.services.publish.tiktok_consent import defer_mixed_plan

    try:
        # TikTok beside other changes: those apply, the composer opens the
        # creator's confirmation for TikTok.
        body, preview_url = defer_mixed_plan(db, current_user, post_id, body)
        # The free live token check, before the plan takes any lock.
        connections, retimed_ids = plan_auto_connections(db, current_user, post_id, body)
        verify_schedule_tokens(db, connections, retimed_ids=retimed_ids)
        rows, removed_ids, _, warnings = apply_delivery_plan(
            db, current_user, post_id, body
        )
    except Exception:
        # Keep the session reusable in tests and middleware after any validation,
        # flush, or commit failure. No operation in the plan is reported/applied
        # unless the single commit in apply_delivery_plan succeeds.
        db.rollback()
        raise
    return DeliveryPlanMutationResponse(
        scheduled_posts=[_scheduled_post_to_response(row) for row in rows],
        removed_ids=removed_ids,
        pace_warnings=warnings,
        tiktok_preview_url=preview_url,
    )


# The bare path too (no redirect): the web lists here, since the dev front
# 308-redirects the slashed form (Next's trailingSlash: false) on every read.
@router.get("", include_in_schema=False)
@router.get("/")
def list_scheduled_posts(
    current_user: CurrentUser,
    db: DbSession,
    post_status: Optional[str] = Query(None, alias="status"),
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
    connection_id: Optional[UUID] = Query(None),
    post_id: Optional[UUID] = Query(None),
    post_ids: Optional[str] = Query(
        None,
        max_length=4000,
        description="Comma-separated post ids: only rows of these posts.",
    ),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    include_replies: bool = Query(
        False,
        description=(
            "Also list deliveries of replies (posts answering a received reply). "
            "Off by default: replies are shown on the account's Data page, not "
            "on the calendar. A `post_id` query always returns that post's rows."
        ),
    ),
    label_id: Optional[list[UUID]] = Query(
        None,
        max_length=50,
        description="Repeatable: only rows of posts carrying any of these labels.",
    ),
) -> ScheduledPostsListResponse:
    """List scheduled posts with optional filters and pagination."""
    query = db.query(ScheduledPost).filter(
        ScheduledPost.user_id == current_user.id,
    )
    if not include_replies and not post_id:
        # `not_a_reply` is the Drafts tabs' own clause, so the calendar and the
        # tabs agree on what a post is.
        query = query.filter(
            db.query(Post.id)
            .filter(Post.id == ScheduledPost.post_id, not_a_reply())
            .exists()
        )

    if post_status:
        query = query.filter(ScheduledPost.status == post_status)
    # A row that went out is listed at the moment it did, as the calendar draws
    # it and the Published feed dates it; every other row at its planned time.
    shown_at = case(
        (ScheduledPost.status == "published", scheduled_delivered_at()),
        else_=ScheduledPost.scheduled_at,
    )
    if date_from:
        query = query.filter(shown_at >= date_from)
    if date_to:
        query = query.filter(shown_at <= date_to)
    if connection_id:
        query = query.filter(ScheduledPost.social_connection_id == connection_id)
    if post_id:
        query = query.filter(ScheduledPost.post_id == post_id)
    if post_ids is not None:
        # The posts page asks for the rows of exactly the posts it lists, so a
        # long delivery history can never push a listed post's rows past the
        # page limit. Malformed ids are dropped rather than 422'd; an empty
        # list means "no rows", not "all rows".
        wanted: list[UUID] = []
        for raw in post_ids.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                wanted.append(UUID(raw))
            except ValueError:
                continue
        if not wanted:
            return ScheduledPostsListResponse(
                scheduled_posts=[], total=0, limit=limit, offset=offset
            )
        query = query.filter(ScheduledPost.post_id.in_(wanted))

    if label_id:
        # The calendar's label filter: a post carrying ANY of the chosen labels.
        # Another user's label id matches no link of this user's posts.
        query = query.filter(
            or_(*(carries_label(ScheduledPost.post_id, lid) for lid in dict.fromkeys(label_id)))
        )

    # The id breaks ties: rows at one instant keep one order across pages, so
    # an offset never skips or repeats one (the calendar pages past 500).
    query = query.order_by(shown_at.asc(), ScheduledPost.id.asc())

    # Compute total BEFORE applying limit/offset so the client can paginate.
    total = query.count()
    results = query.offset(offset).limit(limit).all()

    # One query each for the page's labels and platform deletions, not one per row.
    prime_page(db, results)
    responses = [_scheduled_post_to_response(sp) for sp in results]
    return ScheduledPostsListResponse(
        scheduled_posts=responses,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/counts")
def scheduled_counts(
    current_user: CurrentUser,
    db: DbSession,
    connection_id: Optional[UUID] = Query(None),
) -> ScheduledCountsResponse:
    """Delivery counts behind the Scheduled tab badge.

    Counts only rows whose parent post is still ``scheduled`` and is not a
    reply — exactly the posts that tab lists — so the badge can never disagree with the list
    because of a row stranded under a draft or archived post, and never
    depends on a page size. ``connection_id`` scopes it to one account so a
    filtered list gets a matching badge.
    """
    query = (
        db.query(ScheduledPost.status, func.count(ScheduledPost.id))
        .join(Post, Post.id == ScheduledPost.post_id)
        .filter(
            ScheduledPost.user_id == current_user.id,
            Post.status == "scheduled",
            not_a_reply(),
            # A failure a later delivery to its account replaced is no work.
            or_(
                ScheduledPost.status.in_(("pending", "publishing", "reminded")),
                live_failure_clause(),
            ),
        )
    )
    if connection_id:
        query = query.filter(ScheduledPost.social_connection_id == connection_id)
    by_status = {row_status: count for row_status, count in query.group_by(ScheduledPost.status).all()}
    # The badge's number: posts with a delivery still to go out or failed — three
    # deliveries of one post are one ("Scheduled 3" for one post), and
    # a reminder whose nudge already fired leaves it.
    posts_query = (
        db.query(func.count(func.distinct(ScheduledPost.post_id)))
        .join(Post, Post.id == ScheduledPost.post_id)
        .filter(
            ScheduledPost.user_id == current_user.id,
            Post.status == "scheduled",
            not_a_reply(),
            or_(
                ScheduledPost.status.in_(("pending", "publishing")),
                live_failure_clause(),
            ),
        )
    )
    if connection_id:
        posts_query = posts_query.filter(ScheduledPost.social_connection_id == connection_id)
    # The list's Scheduled and Failed tabs count apart, as they list (
    # ``delivery_tabs``): a post with a delivery still to go out (a fired
    # reminder too), and one with a live failure.
    going = ScheduledPost.status.in_(UNSETTLED_STATUSES)
    waiting_posts = query.with_entities(
        func.count(func.distinct(case((going, ScheduledPost.post_id)))),
    ).scalar()
    # Failed counts the posts its tab lists, a failed Publish now's too.
    failed_posts = db.query(func.count(Post.id)).filter(
        Post.user_id == current_user.id,
        Post.status != "session_shadow",
        not_a_reply(),
        delivery_tab_clause("failed", connection_id),
    ).scalar()
    return ScheduledCountsResponse(
        pending=by_status.get("pending", 0),
        publishing=by_status.get("publishing", 0),
        reminded=by_status.get("reminded", 0),
        failed=by_status.get("failed", 0),
        posts=posts_query.scalar() or 0,
        waiting_posts=waiting_posts or 0,
        failed_posts=failed_posts or 0,
    )


@router.get("/status/failed")
def list_failed_posts(
    current_user: CurrentUser,
    db: DbSession,
) -> ScheduledPostsListResponse:
    """List all failed scheduled posts for the current user."""
    results = (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.user_id == current_user.id,
            ScheduledPost.status == "failed",
        )
        .order_by(ScheduledPost.scheduled_at.asc())
        .all()
    )

    responses = [_scheduled_post_to_response(sp) for sp in results]
    return ScheduledPostsListResponse(
        scheduled_posts=responses,
        total=len(responses),
        limit=len(responses),
        offset=0,
    )


@router.get("/{scheduled_post_id}")
def get_scheduled_post(
    scheduled_post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ScheduledPostResponse:
    """Get a single scheduled post."""
    sp = (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.id == scheduled_post_id,
            ScheduledPost.user_id == current_user.id,
        )
        .first()
    )
    if not sp:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled post not found",
        )
    # The calendar peek's read: a file the media settings removed shows as a note.
    return _scheduled_post_to_response(sp, retention_notes=True)


@router.patch("/{scheduled_post_id}")
def update_scheduled_post(
    scheduled_post_id: UUID,
    body: UpdateScheduledPostRequest,
    current_user: CurrentUser,
    db: DbSession,
):
    """Reschedule or cancel a scheduled post.

    Only pending/failed/cancelled posts may be modified. If the user requests
    cancel on a 'publishing' row we record the request (cancel_requested_at)
    and return 202 — mid-publish cancel is best-effort and cannot be guaranteed.
    """
    try:
        return _update_scheduled_post(scheduled_post_id, body, current_user, db)
    except Exception:
        # This path holds the advisory delivery lock from its status read onward;
        # no lock may outlive a 4xx (see db_locks.py), and the create route
        # above ends its transaction on the same grounds.
        db.rollback()
        raise


@router.delete("/{scheduled_post_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_scheduled_post(
    scheduled_post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    """Permanently remove a scheduled post. Only cancelled/failed/skipped posts can be deleted."""
    # One writer with the public API's `POST /api/v1/deliveries/{id}/remove`.
    remove_delivery(db, current_user, scheduled_post_id)


# Last, after every route above: `include_router` copies the sub-router's routes
# onto the end of this table with this router's prefix and tag, so the order is
# the one the single module had — `/re-arm` and `/{id}/publish-now` came last.
router.include_router(scheduled_post_stats.router)
router.include_router(scheduled_posts_actions.router)

