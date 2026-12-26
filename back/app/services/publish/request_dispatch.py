"""Validate a web publish request, then dispatch its saved or session draft."""

import logging
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import plan_limits
from app.schemas.publish_tasks import (
    PublishTaskRequest,
    PublishTaskResponse,
)
from app.services.publish import (
    DeliveryPayload,
    dispatch_direct_publish,
)
from app.services.publish.preflight import preflight as publish_preflight
from app.services.x_connector import require_x_oauth2

from app.services.publish.session_direct import dispatch_session_publish, is_session_draft

logger = logging.getLogger("app.api.routes.publish_tasks")


def create_publish_request(
    data: PublishTaskRequest,
    current_user: User,
    db: Session,
) -> PublishTaskResponse:
    """Dispatch a background publish task."""
    # Validate connection belongs to user
    conn = db.query(SocialConnection).filter(
        SocialConnection.id == str(data.connection_id),
        SocialConnection.user_id == str(current_user.id),
    ).first()
    if not conn:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Social connection not found",
        )

    # Can't publish from an account suspended by the plan cap.
    plan_limits.require_connection_active(db, current_user, conn.id)

    if conn.platform != data.platform:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Connection platform ({conn.platform}) does not match requested platform ({data.platform})",
        )

    # A network in preview the user may not use or a paused one takes no
    # new delivery: refused before any credential check, so it never reads as a reconnect.
    from app.services.networks.registry import require_network_available, require_publishing_enabled

    require_network_available(current_user, conn.platform)
    require_publishing_enabled(conn.platform)

    # Legacy OAuth 1.0a X connection blocked by the OAuth 2.0 migration: reject
    # fast with 409 x_reauth_required so the FE opens the reconnect modal, instead
    # of dispatching a background task that would only fail on the same gate (and
    # hang the "Publishing..." toast). No-op for non-X / already-OAuth2 accounts.
    require_x_oauth2(conn)

    # The post must be the caller's saved draft, or a board post of one of the
    # caller's chat sessions that was never saved (no DB row) — nothing to leak,
    # and the publish service re-validates ownership on any associated media.
    post = db.query(Post).filter(Post.id == str(data.post_id)).first()
    if (post is not None and str(post.user_id) != str(current_user.id)) or (
        post is None and not is_session_draft(db, current_user.id, data.post_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Post not found",
        )
    if post is not None:
        # Every gate this route ever ran, in the order it ran them — now shared
        # with the MCP publish tools (services/publish/preflight.py).
        # `raise_first()` is what keeps this path fail-fast: the first refusal is
        # the same exception, with the same status and the same message, as
        # before the extraction.
        publish_preflight(db, current_user, post, conn).raise_first()
        publish_task = dispatch_direct_publish(
            db,
            current_user,
            post,
            conn,
            created_via="web",
            # The COMPOSER's values, not the post's: the user may have picked a
            # topic tag or a community for this one publish that is not stored
            # on the draft. Same payload the route always sent.
            payload=DeliveryPayload(
                text=data.text,
                topic_tag=data.topic_tag,
                community_id=data.community_id,
                share_with_followers=data.share_with_followers,
                is_ghost=data.is_ghost,
                parts=data.parts,
            ),
        )
        logger.info(
            "Dispatched publish task %s for user %s to %s",
            publish_task.celery_task_id, current_user.id, data.platform,
        )
        return PublishTaskResponse(
            task_id=publish_task.celery_task_id,
            platform=data.platform,
            publish_task_id=publish_task.id,
            connection_id=conn.id,
        )

    return dispatch_session_publish(db, current_user, data, conn)
