"""Durable dispatch of a session draft that has no saved Post row."""

import logging
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from app.models.publish_task import PublishTask
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import plan_limits, publish_credits
from app.services.cloud_accounts import ON_CLOUD, on_cloud
from app.services.coded_http_error import CodedHTTPException
from app.schemas.publish_tasks import (
    PublishTaskRequest,
    PublishTaskResponse,
)
from app.services.publish.batch import refuse_if_in_flight
from app.services.task_redis import (
    get_user_publish_tasks,
    try_acquire_publish_task,
)
from app.tasks.publisher import publish_post_task

logger = logging.getLogger("app.api.routes.publish_tasks")


def is_session_draft(db: Session, user_id, post_id) -> bool:
    """Whether ``post_id`` names a board post in one of this user's chat sessions.

    The one way a publish request reaches this module honestly: Studio publishes
    a card that has no saved draft by the card's own id. Any other id with no
    ``posts`` row — a draft deleted since the composer opened, another user's —
    is not a session draft and must never be dispatched as one.
    Synchronous on the caller's session: the ADK tables live in this database
    (``adk_session_queries.count_user_sessions``); no table, no session draft.
    """
    import json

    from sqlalchemy import text

    from app.services.adk_session import APP_NAME

    if not db.execute(text("SELECT to_regclass('sessions')")).scalar():
        return False
    probe = json.dumps([{"id": str(post_id)}])
    # state::jsonb: ADK creates sessions.state as json on a new DB, jsonb on old ones.
    return db.execute(
        text(
            "SELECT 1 FROM sessions WHERE app_name = :app AND user_id = :uid "
            "AND (COALESCE(state::jsonb->'posts', '[]'::jsonb) @> CAST(:probe AS jsonb) "
            "OR COALESCE(state::jsonb->'archived_posts', '[]'::jsonb) @> CAST(:probe AS jsonb)) "
            "LIMIT 1"
        ),
        {"app": APP_NAME, "uid": str(user_id), "probe": probe},
    ).first() is not None


def dispatch_session_publish(
    db: Session, current_user: User, data: PublishTaskRequest, conn: SocialConnection,
) -> PublishTaskResponse:
    # Session-only post (no DB row): there is no post to own, no stored
    # variant to snapshot per part and no `posts` row for the service's
    # `payload_from_post` to read. It still takes the shared duplicate guard:
    # `publish_tasks.post_id` is written from the client's id and is not a
    # foreign key, so `uq_publish_tasks_active` keys on it exactly as it does
    # for a saved post, and this branch takes the same lock and the same
    # refusal below.
    from app.services.networks.registry import require_publishing_enabled

    require_publishing_enabled(conn.platform)
    if on_cloud(conn):  # the cloud sends a saved post; this one has no row to hand over
        raise CodedHTTPException(409, "Save this post first: it goes out through Postory Cloud.", code=ON_CLOUD)
    if conn.platform == "tiktok":
        from app.services.networks.registry import require_network_available

        require_network_available(current_user, "tiktok")
        raise HTTPException(409, "Save this post first: a TikTok post goes out with its video or photos.")
    supplied = data.parts or [data.text]
    from app.services.post_delivery_validation import validate_effective_parts

    validate_effective_parts(None, conn, supplied)
    resolved_parts = [(part, []) for part in supplied]

    # Per-cycle direct-publish plan cap. Raised before the infra concurrency
    # guard so the structured 429 (upgrade dialog) wins over the coarse Redis
    # "too many in progress" message. Only direct publishes count here;
    # scheduled/reminder publishes are metered separately.
    plan_limits.check_direct_publishes_limit(db, current_user)
    # And the per-publish credit price, on plans that charge one. Refused here so
    # an out-of-credits user finds out at the composer rather than from a post
    # that silently never went out.
    price = publish_credits.publication_price(current_user, platform=conn.platform, parts=resolved_parts)
    publish_credits.require_publish_credits(db, current_user, prices=[price])

    # Check publish slot limit (5)
    active_tasks = get_user_publish_tasks(str(current_user.id))
    if len(active_tasks) >= 5:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many posts in progress. Please wait for some to finish.",
        )

    # One active delivery per (post, account), the same lock and the same
    # guard the saved-post path takes inside `dispatch_direct_publish`.
    # Without it a double-submit of the same session post reaches
    # `uq_publish_tasks_active` as an unhandled IntegrityError — a 500 where
    # the composer expects the 409 it already knows how to show. The lock is
    # held for the rest of this transaction, so the insert below cannot race.
    refuse_if_in_flight(db, current_user, data.post_id, data.connection_id)

    # Persist the direct-publish row (status pending) BEFORE dispatch so it's
    # counted even if the worker never picks it up. The publisher task flips it
    # to success/failed on a terminal outcome; 'failed' releases the slot.
    publish_task = PublishTask(
        user_id=current_user.id,
        post_id=data.post_id,
        social_connection_id=data.connection_id,
        platform=data.platform,
        status="pending",
        created_via="session",
        confirmed_settings=price,
        resolved_parts=[
            {"text": text, "media_ids": [str(media_id) for media_id in media_ids]}
            for text, media_ids in resolved_parts
        ],
    )
    db.add(publish_task)
    db.commit()
    db.refresh(publish_task)

    # Dispatch Celery task
    result = publish_post_task.delay(
        user_id=str(current_user.id),
        post_id=str(data.post_id),
        platform=data.platform,
        connection_id=str(data.connection_id),
        text=data.text,
        topic_tag=data.topic_tag,
        community_id=data.community_id,
        share_with_followers=data.share_with_followers,
        is_ghost=data.is_ghost,
        parts=data.parts,
        publish_task_id=str(publish_task.id),
    )

    task_id = result.id

    # Correlate the row with the Celery task for debugging.
    publish_task.celery_task_id = task_id
    db.commit()

    # Register the task in Redis
    try_acquire_publish_task(str(current_user.id), task_id)

    logger.info(f"Dispatched publish task {task_id} for user {current_user.id} to {data.platform}")
    return PublishTaskResponse(
        task_id=task_id,
        platform=data.platform,
        publish_task_id=publish_task.id,
        connection_id=conn.id,
    )
