"""Fanning one saved post version out to several accounts — the batch body.

Extracted verbatim from ``routes/publish_tasks.py::create_publish_batch`` to get
that module back under the 500-line cap. The
route keeps its HTTP concerns — request parsing, auth, the response — and calls
:func:`dispatch_batch`; nothing about the behaviour moved with it, so every
status code, ``detail`` string and the order they fire in are unchanged.

Two seams the route tests patch live here now, because this is where the batch
reads them at call time: ``publish_post_task`` (the Celery task object),
``try_acquire_publish_task`` (the Redis in-flight slot) — plus
:func:`refuse_if_in_flight`, which no test patches and the route’s session-only
branch shares. ``get_user_publish_tasks`` did NOT move — the
five-slot ceiling is the single dispatch's gate and stays on the route.

:func:`refuse_if_in_flight` is shared with the route's session-only branch
(there is no ``posts`` row there, so that branch cannot use
``dispatch_direct_publish``) and lives beside its heaviest user: the batch takes
it once per destination inside the loop.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.publish_tasks import (
    PublishBatchRequest,
    PublishBatchResponse,
    PublishTaskResponse,
)
from app.services import plan_limits, publish_credits
from app.services.delivery_rearm import connection_needs_reconnect, reconnect_required
from app.services.delivery_supersede import task_delivered_at
from app.services import publish_failure_codes as failure_codes
from app.services.publish import views
from app.services.publish import reply_target
from app.services.publish.claims import live_schedule_claim
from app.services.publish.direct import (
    AlreadyPublishing,
    active_task_for,
    rearm_publish_task,
)
from app.services.publish.locks import take_delivery_lock
from app.services.task_redis import try_acquire_publish_task
from app.services.x_connector import require_x_oauth2

# Imported for the batch path's own dispatch — and kept as a module attribute
# because the route tests monkeypatch `batch.publish_post_task.delay`, which is
# the same task object `services/publish/direct.py` dispatches through.
from app.tasks.publisher import publish_post_task

logger = logging.getLogger(__name__)


def refuse_if_in_flight(
    db: Session, user: User, post_id, connection_id, *, exclude=None
) -> None:
    """Take the delivery lock and refuse if this target already has one queued.

    The lock is held for the rest of the request's transaction, so the check
    cannot go stale between here and the insert — that is the whole point, and
    it is why the batch takes it per destination inside its loop rather than
    checking everything up front.

    Both tables, as in ``dispatch_direct_publish``: a delivery already queued in
    ``scheduled_posts`` for this pair would go out on its own, so fanning a
    direct publish onto that account — or re-arming a failed row there — is the
    same double send (``services/publish/claims.py``).
    """
    take_delivery_lock(db, user.id, post_id, connection_id)
    existing = active_task_for(db, post_id, connection_id)
    if existing is not None and existing.id != exclude:
        raise AlreadyPublishing(existing.id)
    queued = live_schedule_claim(db, post_id, connection_id)
    if queued is not None:
        raise AlreadyPublishing(queued.id, claim=queued)


def dispatch_batch(
    db: Session, user: User, body: PublishBatchRequest
) -> PublishBatchResponse:
    """Validate and dispatch one saved post version to several accounts."""
    connection_ids = list(dict.fromkeys(body.connection_ids))
    if len(connection_ids) != len(body.connection_ids):
        raise HTTPException(status_code=400, detail="Duplicate publish targets are not allowed")

    # The post's row lock first, held to the one commit below (post row →
    # delivery locks, `dispatch_direct_publish`'s order): every deleter locks
    # this row and refuses while a delivery is pending, so a delete from
    # another tab lands before this read or waits and is refused — never a
    # queued send for a post deleted meanwhile.
    from app.services.posts.locking import lock_post

    post = (
        db.query(Post).filter(Post.id == body.post_id).populate_existing().first()
        if lock_post(db, user.id, body.post_id)
        else None
    )
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    connections = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.user_id == user.id,
            SocialConnection.id.in_(connection_ids),
        )
        .all()
    )
    by_id = {conn.id: conn for conn in connections}
    if set(by_id) != set(connection_ids):
        raise HTTPException(status_code=404, detail="One or more social accounts were not found")

    retry_by_connection: dict = {}
    if body.retry_task_ids is not None:
        if len(body.retry_task_ids) != len(connection_ids):
            raise HTTPException(
                status_code=400,
                detail="Retry tasks must match the selected publish targets",
            )
        retry_rows = (
            db.query(PublishTask)
            .filter(
                PublishTask.id.in_(body.retry_task_ids),
                PublishTask.user_id == user.id,
                PublishTask.post_id == post.id,
            )
            .with_for_update()
            .all()
        )
        retry_by_connection = {
            row.social_connection_id: row
            for row in retry_rows
            if row.status == "failed" and row.social_connection_id is not None
        }
        if set(retry_by_connection) != set(connection_ids):
            raise HTTPException(
                status_code=409,
                detail="One or more failed publishes can no longer be resumed",
            )
        # The failure row can be stale: the user may have published to that same
        # account since, from the card ("Post to @x") or on a schedule. Retrying
        # then posts the identical content a second time.
        delivered_at = views.scheduled_delivery_times(
            db, user.id, {post.id}
        )
        succeeded_after = {
            (task_post_id, task_conn_id): views.as_utc(at)
            for task_post_id, task_conn_id, at in db.query(
                PublishTask.post_id,
                PublishTask.social_connection_id,
                func.max(task_delivered_at()),
            )
            .filter(
                PublishTask.user_id == user.id,
                PublishTask.post_id == post.id,
                PublishTask.status == "success",
                PublishTask.social_connection_id.in_(retry_by_connection),
            )
            .group_by(PublishTask.post_id, PublishTask.social_connection_id)
            .all()
        }
        for retry_row in retry_by_connection.values():
            if views.superseded_by_schedule(retry_row, delivered_at) or (
                views.superseded_by_schedule(retry_row, succeeded_after)
            ):
                raise HTTPException(
                    status_code=409,
                    detail="This post already went out to that account.",
                )

    from app.services.post_variants import effective_connection_settings
    from app.services.publish_media_preflight import validate_publish_media

    from app.services.networks.registry import PROVIDERS, require_publishing_enabled

    from app.services.post_delivery_validation import validate_effective_parts
    from app.services.post_plan import (
        delivery_texts,
        effective_delivery_plan,
        plan_to_snapshot,
    )

    resolved: list[tuple[SocialConnection, list[str], dict]] = []
    # Connections whose frozen retry snapshot still decides what goes out. Every
    # other destination — a fresh target, or a retry that never posted a part —
    # publishes the CURRENT post, so it is the current copy that must pass the
    # content and media gates. Same condition as publisher.snapshot_wins; a
    # retry validated against the old copy made "fix it and retry" a dead end
    # (the fixed text 400'd on the old error) and let an edited post reach the
    # platform with no media validation at all.
    frozen: set = set()
    for connection_id in connection_ids:
        conn = by_id[connection_id]
        if conn.platform not in PROVIDERS:
            raise HTTPException(
                status_code=400,
                detail=f"{conn.platform.title()} is not supported in multi-publish",
            )
        if conn.id not in retry_by_connection:
            require_publishing_enabled(conn.platform)
        if conn.platform == "tiktok":
            from app.services.publish.tiktok_consent import preview_required

            raise preview_required(user, post.id, conn)
        plan_limits.require_connection_active(db, user, conn.id)
        if conn.platform == "x":
            require_x_oauth2(conn)
        # A non-valid status, or a LinkedIn token past its expiry.
        if connection_needs_reconnect(conn):
            raise reconnect_required(conn)

        retry_row = retry_by_connection.get(conn.id)
        snapshot_wins = (
            retry_row is not None
            and bool(retry_row.resolved_parts)
            and (retry_row.published_part_count or 0) > 0
        )
        if snapshot_wins:
            frozen.add(conn.id)
        parts = (
            [item["text"] for item in retry_row.resolved_parts]
            if snapshot_wins
            # The whole plan (``services/post_plan.py``): a finisher and a
            # first comment go out too, so they pass the same gates.
            else delivery_texts(db, post, conn)
        )
        validate_effective_parts(post, conn, parts)
        # The database half of the reply rules (``publish/reply_target.py``).
        # A fan-out of a reply post is refused per destination, which is what
        # keeps a reply from leaving an account that never received it — the
        # frozen retry snapshot does not change the target, so it is checked on
        # every destination, retry or not. Costs no query for an ordinary post.
        reply_target.require_post_target(db, post, conn, user_id=user.id)

        entry = effective_connection_settings(post, conn.id)
        resolved.append((conn, parts, entry))

    # Validate every destination before creating any durable rows so a batch is
    # all-or-nothing and no connector can truncate an incompatible media set.
    media_targets = [
        conn for conn, _parts, _entry in resolved if conn.id not in frozen
    ]
    if media_targets:
        validate_publish_media(db, post, media_targets)

    plan_limits.check_direct_publishes_limit(
        db, user, adding=len(resolved)
    )
    # Checked against the WHOLE fan-out, not one destination: the ordinary credit
    # gate is a soft ceiling that lets a single request cross the line, which
    # would let one credit buy every account in the batch. Retried rows are
    # included — a retry re-publishes, and the first attempt was never charged
    # (only successful deliveries are).
    publish_credits.require_publish_credits(db, user, prices=[
        publish_credits.delivery_row_cost(user, retry_by_connection[conn.id]) if conn.id in frozen else
        publish_credits.post_price(db, user, post, conn, parts=parts)
        for conn, parts, _entry in resolved])
    batch_id = uuid4()
    rows: list[PublishTask] = []
    from app.services.threads_util import get_thread_parts_media

    # The post's media is the same for every destination, so read it once per
    # request — lazily, because the retry path usually needs none of it.
    canonical_media: list[tuple[str, list]] | None = None

    if body.retry_task_ids is not None:
        for conn, _parts, _entry in resolved:
            row = retry_by_connection[conn.id]
            # One active delivery per (post, account), same lock and same guard
            # the single dispatch takes: re-arming a failed row while
            # another delivery to that account is already queued is exactly the
            # double-post the unique index now refuses, and a 409 here is what
            # turns that into something the composer can say.
            refuse_if_in_flight(db, user, post.id, conn.id, exclude=row.id)
            row.batch_id = batch_id
            # `created_at` untouched — it is the per-cycle meter's timestamp.
            # `attempt_started_at` is what says this attempt starts now, so the
            # reaper does not fail a retry the moment it is dispatched.
            rearm_publish_task(row)
            # This attempt is the USER'S, whoever queued the first one. A row
            # that keeps `created_via="mcp"` and its grant id would notify
            # "An AI app published to @x" (and could trigger the first-publish
            # email) for a delivery the user retried by hand, re-resolved from
            # the current draft, which no agent ever previewed. Cleared here
            # and not in `rearm_publish_task`, because who is retrying is the
            # caller's fact, not the re-arm's: an MCP retry tool would re-arm
            # a row the same way and must keep its grant id.
            row.mcp_grant_id = None
            row.created_via = "web"
            if conn.id not in frozen:
                row.confirmed_settings = publish_credits.priced_settings(db, user, post, conn,
                    parts=_parts, settings=row.confirmed_settings)
                # Nothing of this row is live, so the row's record must be the
                # copy that is about to go out — the worker re-resolves it the
                # same way, and a stale snapshot here made the row disagree with
                # the platform.
                if canonical_media is None:
                    canonical_media = get_thread_parts_media(db, post)
                row.resolved_parts = plan_to_snapshot(
                    effective_delivery_plan(db, post, conn, canonical=canonical_media)
                )
            rows.append(row)
    else:
        for conn, _parts, _entry in resolved:
            refuse_if_in_flight(db, user, post.id, conn.id)
            if canonical_media is None:
                canonical_media = get_thread_parts_media(db, post)
            # With each part's delay, kind and reply target (``post_plan``).
            snapshot = plan_to_snapshot(
                effective_delivery_plan(db, post, conn, canonical=canonical_media)
            )
            row = PublishTask(
                user_id=user.id,
                post_id=post.id,
                social_connection_id=conn.id,
                platform=conn.platform,
                batch_id=batch_id,
                status="pending",
                created_via="web",
                confirmed_settings=publish_credits.priced_settings(db, user, post, conn, parts=snapshot),
                resolved_parts=snapshot,
            )
            db.add(row)
            rows.append(row)
    db.commit()
    for row in rows:
        db.refresh(row)

    tasks: list[PublishTaskResponse] = []
    for row, (conn, parts, entry) in zip(rows, resolved):
        try:
            result = publish_post_task.delay(
                user_id=str(user.id),
                post_id=str(post.id),
                platform=conn.platform,
                connection_id=str(conn.id),
                text=parts[0],
                topic_tag=entry["topic_tag"],
                community_id=entry["community_id"],
                share_with_followers=entry["share_with_followers"],
                is_ghost=entry["is_ghost"],
                parts=parts,
                publish_task_id=str(row.id),
            )
            row.celery_task_id = result.id
            # The durable batch rows are the polling source of truth. Redis
            # tracks at most five live task IDs, while Celery safely queues the
            # remaining destinations (the request schema caps batches at 20).
            try_acquire_publish_task(str(user.id), result.id)
            tasks.append(PublishTaskResponse(
                task_id=result.id,
                platform=conn.platform,
                publish_task_id=row.id,
                connection_id=conn.id,
                batch_id=batch_id,
            ))
        except Exception as exc:
            logger.exception("Failed to dispatch batch publish task %s", row.id)
            synthetic_task_id = f"dispatch-{row.id}"
            row.celery_task_id = synthetic_task_id
            row.status = "failed"
            row.failure_code = failure_codes.DISPATCH_FAILED
            row.last_error = str(exc)[:1000]
            row.completed_at = datetime.now(timezone.utc)
            tasks.append(PublishTaskResponse(
                task_id=synthetic_task_id,
                platform=conn.platform,
                publish_task_id=row.id,
                connection_id=conn.id,
                batch_id=batch_id,
            ))
    db.commit()
    return PublishBatchResponse(batch_id=batch_id, tasks=tasks)
