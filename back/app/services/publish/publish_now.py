"""Rearm and claim scheduled deliveries through the shared publish gates."""

from uuid import UUID
from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.scheduled_post import (
    ReArmConnectionRequest,
    ScheduledPostResponse,
    ScheduledPostsListResponse,
)
from app.services import delivery_rearm, plan_limits
from app.services.scheduled_posts_serialize import _scheduled_post_to_response

PUBLISH_NOW_STATUSES = ("pending", "reminded", "failed")


def re_arm_connection(
    body: ReArmConnectionRequest,
    current_user: User,
    db: Session,
) -> ScheduledPostsListResponse:
    """Queue every failed delivery on one account again, after a reconnect.

    An auth failure sends the user to /accounts; reconnecting used to touch no
    delivery, so the rows stayed failed and nothing led back to them. Overdue
    rows move to now + 60s so the scheduler picks them up on its next tick and
    the user can still cancel.
    """
    conn = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == body.connection_id,
            SocialConnection.user_id == current_user.id,
        )
        .first()
    )
    if conn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Social connection not found",
        )
    plan_limits.require_connection_active(db, current_user, conn.id)
    # Re-arming into an account that still cannot publish would just re-fail every
    # row on the next scheduler tick and alert again.
    if delivery_rearm.connection_needs_reconnect(conn):
        raise delivery_rearm.reconnect_required(conn)

    rows = delivery_rearm.rearm_connection_failures(db, current_user, conn.id)
    responses = [_scheduled_post_to_response(row) for row in rows]
    return ScheduledPostsListResponse(
        scheduled_posts=responses,
        total=len(responses),
        limit=len(responses),
        offset=0,
    )



def publish_now(
    scheduled_post_id: UUID,
    current_user: User,
    db: Session,
    *,
    keep_approved_copy: bool = False,
) -> ScheduledPostResponse:
    """Skip schedule and publish immediately via Celery task dispatch.

    Atomically claims the row (status pending|reminded|failed -> publishing) so
    two concurrent publish-now calls can't both dispatch. ``keep_approved_copy``
    (the calendar's Publish now, a gesture that never shows the copy): 409
    ``approved_copy_review`` rather than release the copy approved in an AI app
    and send the current draft instead.
    """
    sp = (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.id == scheduled_post_id,
            ScheduledPost.user_id == current_user.id,
        )
        .first()
    )
    if sp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled post not found",
        )
    # "This row can't be published at all" outranks every publish gate. Without
    # it a second click after a successful publish answered whatever the gate
    # happened to raise — "Reconnect @h", "out of credits", a content error —
    # instead of the truth, which is that the delivery already went out.
    if sp.status not in PUBLISH_NOW_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot publish; status changed",
        )
    if sp.social_connection and sp.social_connection.platform == "tiktok":
        from app.services.publish.tiktok_consent import preview_required

        raise preview_required(current_user, sp.post_id, sp.social_connection)
    # Everything a real publish checks — account health, content, media, credits,
    # and a delivery already claimed for this (post, account) in `publish_tasks`
    # — runs BEFORE the row is claimed, so the composer refuses instead of
    # answering 200 and letting the worker fail the delivery minutes later.
    #
    # The gate takes the post's row lock, then the advisory delivery lock, and
    # holds both for the rest of this transaction (services/publish/locks.py). The atomic UPDATE below
    # already stops two publish-now calls from both dispatching; the lock is what
    # stops the OTHER writer — a /publish-tasks dispatch or an MCP
    # `publish_draft` for the same (post, account) — from putting a second
    # delivery in flight while this one is being claimed, and it is what makes the
    # gate's cross-table read sound. Rolled back on a refusal so no lock outlives
    # a 4xx (see db_locks.py).
    try:
        delivery_rearm.gate_publish_now(db, current_user, sp)
        if keep_approved_copy:
            # Under the delivery lock the gate took: the snapshot as committed.
            db.refresh(sp)
            delivery_rearm.refuse_approved_copy_release(sp, statuses=None)
    except Exception:
        db.rollback()
        raise

    result = db.execute(
        text(
            """
            UPDATE scheduled_posts
            SET status = 'publishing',
                updated_at = now(),
                -- The attempt starts now, whatever the row's old scheduled_at
                -- (delivery_supersede).
                attempted_at = now(),
                -- A retries-exhausted row carried retry_count=3 into the manual
                -- re-fire and got zero retries on the first transient error.
                retry_count = 0,
                last_error = NULL,
                failure_code = NULL,
                media_reason = NULL,
                next_retry_at = NULL,
                cancel_requested_at = NULL
            WHERE id = :id
              AND user_id = :uid
              AND status IN ('pending', 'reminded', 'failed')
            RETURNING id
            """
        ),
        {"id": str(scheduled_post_id), "uid": str(current_user.id)},
    )
    rows = result.fetchall()
    if rows:
        # The row is live again: re-arm its failure alert and un-archive the
        # parent post so the delivery is visible where the user expects it.
        delivery_rearm.adopt_owner_delivery(sp, user_id=current_user.id)
        delivery_rearm.clear_failure_alert(db, current_user.id, scheduled_post_id)
        delivery_rearm.rearm_parent_post(db, sp.post_id, current_user.id)
    db.commit()

    if not rows:
        # Either not found, not owned by user, or status changed under us.
        existing = (
            db.query(ScheduledPost)
            .filter(
                ScheduledPost.id == scheduled_post_id,
                ScheduledPost.user_id == current_user.id,
            )
            .first()
        )
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Scheduled post not found",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot publish; status changed",
        )

    sp = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.id == scheduled_post_id)
        .first()
    )

    from app.tasks.publisher import publish_scheduled_post

    publish_scheduled_post.delay(str(sp.id))

    return _scheduled_post_to_response(sp)
