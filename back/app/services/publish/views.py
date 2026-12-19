"""The composer's two reads over delivery rows: what failed, and what is live.

Extracted from ``routes/publish_tasks.py`` when step 9's dispatch changes pushed
that module further over the 500-line cap. The seam is the one the layering
standard already draws: a route is HTTP, and neither of these is — they are
queries with rules (which failure is still the latest one, which Redis payload
may be read at all) that belong next to the rest of ``services/publish/``.

Both return response schemas, the way ``services/posts`` does, so the routes
stay three lines and no rule moved with the code.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.publish_tasks import (
    PublishFailureGroup,
    PublishFailuresDismissRequest,
    PublishFailuresDismissResponse,
    PublishFailuresResponse,
    PublishTaskStatus,
    PublishTasksStatusResponse,
)
from app.services import delivery_rearm
# Moved to delivery_supersede; kept importable here for batch.py.
from app.services.delivery_supersede import (
    as_utc,
    live_task_failure_clause,
    scheduled_delivery_times,
    superseded_by_schedule,
)
from app.services.networks.registry import limited_use
from app.services.posts.published import platform_deleted_ids
from app.services.publish import async_delivery
from app.services.publish.error_summary import public_delivery_error
from app.services.task_redis import get_publish_result, get_user_publish_tasks


def failure_groups(db: Session, user: User) -> PublishFailuresResponse:
    """Return the latest unresolved failure per post/account.

    PublishTask rows are the durable source of truth. A later pending,
    publishing, or successful attempt supersedes an older failure, which keeps
    retries from ever offering an account that already succeeded or is already
    in flight. "Later attempt" spans EVERY attempt at that target, not just
    batch ones: a single "Post to @x" that succeeded, or a scheduled delivery
    that published, both clear the failure. Deleted posts are excluded because
    they cannot be retried. Failures the user explicitly dismissed are hidden.
    """
    # One rule with the posts list's Failed tab (``live_task_failure_clause``):
    # the latest attempt per post/account, failed, not dismissed, its account
    # still connected, no scheduled delivery to that account after it.
    # Tasks whose account was disconnected survive with a NULL connection
    # as the per-cycle publish meter; never retryable here.
    failed = (
        db.query(PublishTask, SocialConnection)
        .outerjoin(
            SocialConnection,
            PublishTask.social_connection_id == SocialConnection.id,
        )
        .filter(PublishTask.user_id == user.id, live_task_failure_clause())
        .order_by(PublishTask.attempt_started_at.desc(), PublishTask.id.desc())
        .limit(2000)
        .all()
    )
    if not failed:
        return PublishFailuresResponse(groups=[])

    post_ids = {row.post_id for row, _connection in failed}
    post_statuses = {
        post_id: post_status
        for post_id, post_status in (
            db.query(Post.id, Post.status)
            .filter(Post.user_id == user.id, Post.id.in_(post_ids))
            .all()
        )
    }

    grouped: dict[object, list[PublishTaskStatus]] = {}
    group_created_at: dict[object, datetime] = {}
    for row, connection in failed:
        if row.post_id not in post_statuses:
            continue
        grouped.setdefault(row.post_id, []).append(PublishTaskStatus(
            task_id=row.celery_task_id or f"publish-{row.id}",
            status="failed",
            platform=row.platform,
            # Raw last_error stays in storage for diagnostics.
            error=public_delivery_error(
                row.failure_code, row.last_error, "failed", row.media_reason,
            ),
            failure_code=row.failure_code,
            media_reason=row.media_reason,
            published_part_count=row.published_part_count,
            part_count=len(row.resolved_parts or []) or None,
            publish_task_id=row.id,
            connection_id=row.social_connection_id,
            batch_id=row.batch_id,
            platform_username=connection.platform_username if connection else None,
            # The worker wrote is_auth_error only to Redis (5-minute TTL), so on
            # any page load the Reconnect button disappeared and the user was
            # left with a Retry that 409s. The connection's own state says the
            # same thing and outlives the TTL.
            is_auth_error=delivery_rearm.connection_needs_reconnect(connection),
        ))
        previous = group_created_at.get(row.post_id)
        if previous is None or row.created_at > previous:
            group_created_at[row.post_id] = row.created_at

    return PublishFailuresResponse(groups=[
        PublishFailureGroup(
            post_id=post_id,
            post_status=post_statuses[post_id],
            tasks=tasks,
        )
        for post_id, tasks in sorted(
            grouped.items(),
            key=lambda item: group_created_at[item[0]],
            reverse=True,
        )
    ])


def redis_result_stands(result_status: str, row: PublishTask) -> bool:
    """Whether a task's Redis result may answer for its durable row (D01).

    The row is the record; Redis is the poller's fast cache. A terminal row
    answers for itself unless Redis says the same. A ``completed`` result on a
    row still ``pending``/``publishing`` is never the end: success writes the
    row before Redis, so that is a thread's first turn (part 1 live, the next
    part waiting on ``next_part_at``) or a continuation still sending the rest.
    A ``failed`` result there stands — failure writes Redis first, the row a
    moment later."""
    if row.status in ("success", "failed"):
        return result_status == ("completed" if row.status == "success" else "failed")
    if row.status == "publishing" and row.next_part_at is not None:
        return False
    return result_status == "failed"


def tasks_status(
    db: Session, user: User, *, task_ids: str = "", batch_id: str = ""
) -> PublishTasksStatusResponse:
    """Get status of publish tasks. Accepts comma-separated task_ids query param."""
    # Use frontend-provided task IDs (they know what they're tracking)
    ids = [tid.strip() for tid in task_ids.split(",") if tid.strip()] if task_ids else []

    # Also check the Redis SET for any tasks the frontend might not know about.
    # A batch lookup is scoped exclusively by its durable rows below; including
    # every active Redis task would mix concurrent single publishes/other batches
    # into this batch's progress and keep its frontend poller running too long.
    redis_ids = get_user_publish_tasks(str(user.id))
    all_ids = set(ids) | redis_ids

    durable_rows: dict[str, tuple[PublishTask, SocialConnection | None]] = {}
    if all_ids or batch_id:
        query = (
            db.query(PublishTask, SocialConnection)
            .outerjoin(SocialConnection, PublishTask.social_connection_id == SocialConnection.id)
            .filter(PublishTask.user_id == user.id)
        )
        if batch_id:
            try:
                from uuid import UUID
                query = query.filter(PublishTask.batch_id == UUID(batch_id))
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid batch id")
        else:
            query = query.filter(PublishTask.celery_task_id.in_(all_ids))
        for row, conn in query.all():
            if row.celery_task_id:
                durable_rows[row.celery_task_id] = (row, conn)
                all_ids.add(row.celery_task_id)

    if batch_id:
        all_ids = set(durable_rows)

    # `publish:result:{task_id}` is a GLOBAL Redis key with no user scoping, and the
    # caller supplies task_ids. Without this gate, passing someone else's celery task id
    # returned their status, platform, permalink and error text — the durable-row query
    # is correctly scoped, but the Redis read bypassed it entirely.
    #
    # Deliberately an ownership set rather than stamping user_id into the payload: the
    # payload has a 5-minute TTL, so a version check would reject every result written
    # before the deploy and strand in-flight publishes from their real owners. Both
    # sources here are already user-scoped — `durable_rows` by
    # `PublishTask.user_id == user.id`, `redis_ids` by the `publish:user:{id}`
    # set — and the `else` branch below already uses exactly this predicate.
    owned_ids = set(durable_rows) | redis_ids

    tasks: list[PublishTaskStatus] = []
    for task_id in all_ids:
        result = get_publish_result(task_id) if task_id in owned_ids else None
        if result and task_id in durable_rows and not redis_result_stands(
            result["status"], durable_rows[task_id][0]
        ):
            result = None
        if result:
            durable = durable_rows.get(task_id)
            row, conn = durable if durable else (None, None)
            failed = result["status"] == "failed"
            # A limited-use network's (YouTube) link is the row's alone: Redis never
            # holds it, so a Disconnect that clears the row leaves none (privacy §14k).
            permalink = row.platform_post_url if row and limited_use(row.platform) else result.get("permalink")
            code = (result.get("failure_code") or (row.failure_code if row else None)) if failed else None
            media_reason = (
                result.get("media_reason") or (row.media_reason if row else None)
            ) if failed else None
            tasks.append(PublishTaskStatus(
                task_id=task_id,
                status=result["status"],
                platform=result.get("platform", "unknown"),
                permalink=permalink,
                error=(
                    public_delivery_error(code, result.get("error"), "failed", media_reason)
                    if failed else None
                ),
                failure_code=code,
                media_reason=media_reason,
                published_part_count=result.get("published_part_count") if failed else None,
                part_count=result.get("part_count") if failed else None,
                delivery_note=async_delivery.note(row) if row and result["status"] == "completed" else None,
                is_auth_error=result.get("is_auth_error", False),
                publish_task_id=row.id if row else None,
                connection_id=row.social_connection_id if row else None,
                batch_id=row.batch_id if row else None,
                post_id=row.post_id if row else None,
                platform_username=conn.platform_username if conn else None,
            ))
        elif task_id in durable_rows:
            row, conn = durable_rows[task_id]
            state = "completed" if row.status == "success" else (
                "failed" if row.status == "failed" else "processing"
            )
            # Part i is live and part i+1 waits for its delay: still processing,
            # with how far it got and when the next part goes out. An async
            # transfer (nothing published yet) says what it is doing instead.
            waiting = row.status == "publishing" and row.next_part_at is not None
            stage = async_delivery.stage(row) if state == "processing" and not row.published_part_count else None
            progress = state == "failed" or (waiting and stage is None)
            tasks.append(PublishTaskStatus(
                task_id=task_id,
                status=state,
                platform=row.platform,
                permalink=row.platform_post_url,
                error=(
                    public_delivery_error(
                        row.failure_code, row.last_error, "failed", row.media_reason,
                    )
                    if state == "failed" else None
                ),
                failure_code=row.failure_code if state == "failed" else None,
                media_reason=row.media_reason if state == "failed" else None,
                published_part_count=row.published_part_count if progress else None,
                part_count=(len(row.resolved_parts or []) or None) if progress else None,
                next_part_at=as_utc(row.next_part_at) if waiting else None,
                delivery_stage=stage,
                delivery_note=async_delivery.note(row) if state == "completed" else None,
                # Same reason as /failures: the Redis payload carrying the auth
                # class expires after 5 minutes, the connection's state does not.
                is_auth_error=(
                    state == "failed"
                    and delivery_rearm.connection_needs_reconnect(conn)
                ),
                publish_task_id=row.id,
                connection_id=row.social_connection_id,
                batch_id=row.batch_id,
                post_id=row.post_id,
                platform_username=conn.platform_username if conn else None,
            ))
        else:
            # Only report as processing if it's still in the active SET
            if task_id in redis_ids:
                tasks.append(PublishTaskStatus(
                    task_id=task_id,
                    status="processing",
                    platform="unknown",
                ))

    # A copy Postory deleted from its platform afterwards says so, with no link: the
    # chat's "Published · X View" opened a deleted post.
    gone = platform_deleted_ids(db, [t.publish_task_id for t in tasks if t.status == "completed" and t.publish_task_id])
    for t in tasks:
        if t.publish_task_id in gone:
            t.platform_deleted, t.permalink = True, None

    # The post a failed task was for and where it lives now, so the results
    # dialog can open it for editing; a Studio chat's hidden
    # post has no list to open it in.
    failed_post_ids = {t.post_id for t in tasks if t.status == "failed" and t.post_id}
    if failed_post_ids:
        statuses = dict(
            db.query(Post.id, Post.status)
            .filter(Post.user_id == user.id, Post.id.in_(failed_post_ids))
            .all()
        )
        for t in tasks:
            if t.status == "failed" and t.post_id:
                t.post_status = statuses.get(t.post_id)

    return PublishTasksStatusResponse(tasks=tasks)


__all__ = [
    "as_utc",
    "failure_groups",
    "redis_result_stands",
    "scheduled_delivery_times",
    "superseded_by_schedule",
    "tasks_status",
]


def dismiss_failures(
    data: PublishFailuresDismissRequest,
    current_user: User,
    db: Session,
) -> PublishFailuresDismissResponse:
    """Clear failures the user is not going to retry.

    Needed because a retry is not always possible: an account whose token
    expired is rejected up front by ``/batch``, so without this the badge and
    its modal were permanent. Rows are stamped, never deleted — they are the
    per-cycle direct-publish meter, and dropping them would reset a plan
    counter.
    """
    query = db.query(PublishTask).filter(
        PublishTask.user_id == current_user.id,
        PublishTask.status == "failed",
        PublishTask.dismissed_at.is_(None),
    )
    if data.post_id is not None:
        query = query.filter(PublishTask.post_id == data.post_id)

    now = datetime.now(timezone.utc)
    dismissed = 0
    for row in query.all():
        row.dismissed_at = now
        dismissed += 1
    db.commit()
    return PublishFailuresDismissResponse(dismissed=dismissed)
