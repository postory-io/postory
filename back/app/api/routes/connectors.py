"""Connectors API routes for managing social media connections."""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.connectors import (
    AccountSettingsResponse,
    AccountSettingsUpdate,
    ConnectorDetailResponse,
    ConnectorListItem,
    ConnectorResponse,
    ConnectorsListResponse,
    RetryAnalysisRequest,
    ThreadsAuthUrlResponse,
    ThreadsCallbackRequest,
    ThreadsProfileInsights,
    ThreadsPublishRequest,
    ThreadsPublishResponse,
    XAuthUrlResponse,
    XCallbackRequest,
    XProfileInsights,
    XPublishRequest,
    XPublishResponse,
    connector_detail_response,
    LinkedInAuthUrlResponse,
    LinkedInCallbackRequest,
    LinkedInPublishRequest,
    LinkedInPublishResponse,
    BlueskyAuthUrlRequest,
    BlueskyAuthUrlResponse,
    BlueskyCallbackRequest,
    BlueskyPublishRequest,
    BlueskyPublishResponse,
    BlueskyProfileInsights,
)
from app.services import account_voice, cloud_accounts
from app.services.cloud_accounts import refuse_on_cloud
from app.services.account_voice import account_settings_response
from app.services.connectors.data_summary import attach_data_summaries
from app.services.networks.catalog import connection_facts
from app.services.connectors.instagram_graph import instagram_auth_variant
from app.services.telegram_channels.connect import lost_reason as telegram_lost_reason
from app.services.connectors import (
    connect_threads,
    disconnect_connection,
    get_connection_detail,
    get_threads_auth_url,
    get_threads_detail,
    get_user_connections_for_list,
    retry_threads_analysis,
)
from app.services.x_connector import (
    connect_x,
    get_x_auth_url,
    get_x_detail,
    retry_x_analysis,
    x_requires_reauth,
)
from app.services import oauth_attempts, plan_limits
from app.services.publish.legacy import publish_legacy
from app.services.analytics import capture as analytics_capture
from app.services.connection_analysis_reaper import (
    mark_stale_connection_analyses,
    stale_processing_cutoff,
)
from app.services.connector_events import capture_social_connected
from app.services.linkedin_connector import (
    connect_linkedin,
    get_linkedin_auth_url,
)
from app.services.bluesky_connector import (
    connect_bluesky,
    get_bluesky_auth_url,
    get_bluesky_detail,
    retry_bluesky_analysis,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/accounts", tags=["Connectors"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _capture_social_connected(
    db: Session, user: User, connection, *, entry_point: str | None = None
) -> None:
    """Keep analytics patchable at the route seam used by connector tests."""
    capture_social_connected(
        db, user, connection, entry_point=entry_point, capture=analytics_capture
    )


def _connection_to_response(c) -> ConnectorResponse:
    return ConnectorResponse(
        id=c.id,
        platform=c.platform,
        platform_user_id=c.platform_user_id,
        platform_username=c.platform_username,
        platform_display_name=c.platform_display_name,
        platform_avatar_url=c.platform_avatar_url,
        verified_type=c.verified_type,
        subscription_type=c.subscription_type,
        bio=c.bio,
        last_posts=c.last_posts,
        processing_status=c.processing_status,
        processing_error=c.processing_error,
        processing_error_code=c.processing_error_code,
        processing_stage=c.processing_stage,
        posts_fetched_count=c.posts_fetched_count,
        new_posts_trained=c.new_posts_trained,
        connected_at=c.created_at,
        updated_at=c.updated_at,
        reply_permission=c.reply_permission,
        requires_reauth=x_requires_reauth(c),
        **connection_facts(c),
        auth_variant=instagram_auth_variant(c),
        manage_url=cloud_accounts.manage_url(c),
    )


def _connection_to_list_item(c, suspended_ids: set | None = None) -> ConnectorListItem:
    return ConnectorListItem(
        id=c.id,
        platform=c.platform,
        platform_user_id=c.platform_user_id,
        platform_username=c.platform_username,
        platform_display_name=c.platform_display_name,
        platform_avatar_url=c.platform_avatar_url,
        verified_type=c.verified_type,
        followers_count=c.followers_count,
        subscription_type=c.subscription_type,
        bio=c.bio,
        processing_status=c.processing_status,
        processing_error=c.processing_error,
        processing_error_code=c.processing_error_code,
        processing_stage=c.processing_stage,
        posts_fetched_count=c.posts_fetched_count,
        new_posts_trained=c.new_posts_trained,
        connected_at=c.created_at,
        updated_at=c.updated_at,
        token_status=c.token_status or "valid",
        requires_reauth=x_requires_reauth(c),
        reply_permission=c.reply_permission,
        is_plan_paused=bool(c.is_plan_paused),
        suspended=c.id in suspended_ids if suspended_ids else False,
        **connection_facts(c),
        auth_variant=instagram_auth_variant(c),
        manage_url=cloud_accounts.manage_url(c),
        lost_reason=telegram_lost_reason(c),
    )


@router.get("", response_model=ConnectorsListResponse)
async def list_connectors(
    current_user: CurrentUser,
    db: DbSession,
    include_paused: bool = False,
) -> ConnectorsListResponse:
    """List the current user's social connections. A channel paused past the plan's
    channels is left out unless ``include_paused`` (Settings → Channels alone asks)."""
    connections = await get_user_connections_for_list(db, current_user.id, include_paused=True)
    # Read-repair: a connect-time analysis orphaned by a backend restart leaves
    # its row on "processing" forever (the task runs in-process). Flip stale
    # rows to a retryable error here so a returning user gets the retry UI
    # immediately instead of waiting for the beat reaper's next tick. Guarded
    # by an in-memory staleness check so the common path adds no queries.
    # Best-effort: this endpoint feeds the accounts page and the welcome
    # wizard's poll loop, so a repair failure must degrade to the unrepaired
    # list, never 500 the listing.
    try:
        cutoff = stale_processing_cutoff()
        if any(
            c.processing_status == "processing"
            and (c.updated_at or c.created_at) < cutoff
            for c in connections
        ):
            if mark_stale_connection_analyses(db, user_id=current_user.id):
                connections = await get_user_connections_for_list(db, current_user.id, include_paused=True)
    except Exception:
        db.rollback()
        logger.error(
            "Connection read-repair failed for user %s — serving the "
            "unrepaired list; the beat reaper will retry",
            current_user.id,
            exc_info=True,
        )
    # The accounts page shows every connection, flagging the ones suspended by the
    # plan cap so the UI can badge them and disable refresh/reconnect. `connections`
    # is the user's complete, unfiltered connection list, so the cap split is derived
    # from those rows instead of re-querying them.
    suspended_ids = plan_limits.suspended_connection_ids(
        db, current_user, all_connections=connections
    )
    from app.services.networks.registry import PROVIDERS, network_available

    connections = [c for c in connections if c.platform not in PROVIDERS or network_available(current_user, c.platform)]
    if not include_paused and suspended_ids:
        connections = [c for c in connections if c.id not in suspended_ids]
    items = [_connection_to_list_item(c, suspended_ids) for c in connections]
    # One query for every slots-off account: the composer, the
    # calendar and Studio offer no Queue for a post that targets one.
    from app.services.publish.queue import slots_off_ids

    slots_off = slots_off_ids(db, [c.id for c in connections])
    for item in items:
        item.slots_enabled = item.id not in slots_off
    # One aggregate for every X card's data line — never a query per card.
    attach_data_summaries(db, connections, items, user=current_user)
    return ConnectorsListResponse(connectors=items)


@router.get("/threads/auth-url", response_model=ThreadsAuthUrlResponse, dependencies=[network_gate("threads")])
async def get_threads_oauth_url(
    current_user: CurrentUser,
) -> ThreadsAuthUrlResponse:
    """Get the Threads OAuth authorization URL."""
    from app.services.networks.registry import preview_access

    return ThreadsAuthUrlResponse(**get_threads_auth_url(current_user.id, preview=preview_access(current_user)))


@router.post("/threads/callback", response_model=ConnectorResponse, dependencies=[network_gate("threads")])
@oauth_attempts.track_callback("threads", flow="connect")
async def threads_callback(
    data: ThreadsCallbackRequest,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> ConnectorResponse:
    """Handle Threads OAuth callback - exchange code for token."""
    connection = await connect_threads(
        db, current_user.id, data.code, background_tasks, data.state
    )
    _capture_social_connected(db, current_user, connection, entry_point=data.entry_point)
    return _connection_to_response(connection)


@router.post("/threads/retry-analysis", response_model=ConnectorResponse)
async def threads_retry_analysis(
    data: RetryAnalysisRequest,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> ConnectorResponse:
    """Retry background analysis for an existing Threads connection."""
    plan_limits.require_connection_active(db, current_user, data.connection_id)
    connection = await retry_threads_analysis(
        db, current_user.id, data.connection_id, background_tasks
    )
    return _connection_to_response(connection)


@router.post("/threads/publish", response_model=ThreadsPublishResponse)
async def threads_publish(
    data: ThreadsPublishRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ThreadsPublishResponse:
    """Publish a post to Threads (text, image, video, or carousel)."""
    result = await publish_legacy(
        db, current_user, platform="threads", connection_id=data.connection_id,
        text=data.text, post_id=data.post_id, topic_tag=data.topic_tag,
        is_ghost=data.is_ghost,
    )
    return ThreadsPublishResponse(**result)


@router.get("/threads/detail", response_model=ConnectorDetailResponse)
async def threads_detail(
    current_user: CurrentUser,
    db: DbSession,
) -> ConnectorDetailResponse:
    """Get Threads connection detail with live profile insights."""
    data = await get_threads_detail(db, current_user.id)
    connection = data["connection"]
    return ConnectorDetailResponse(
        id=connection.id,
        platform=connection.platform,
        platform_user_id=connection.platform_user_id,
        platform_username=connection.platform_username,
        platform_display_name=connection.platform_display_name,
        platform_avatar_url=connection.platform_avatar_url,
        verified_type=connection.verified_type,
        bio=connection.bio,
        last_posts=connection.last_posts,
        processing_status=connection.processing_status,
        processing_error=connection.processing_error,
        processing_error_code=connection.processing_error_code,
        connected_at=connection.created_at,
        reply_permission=connection.reply_permission,
        profile_insights=ThreadsProfileInsights(**data["profile_insights"])
        if data["profile_insights"]
        else None,
    )


@router.get("/x/auth-url", response_model=XAuthUrlResponse, dependencies=[network_gate("x")])
async def get_x_oauth_url(
    current_user: CurrentUser,
) -> XAuthUrlResponse:
    """Get the X OAuth authorization URL."""
    result = await get_x_auth_url(current_user.id)
    return XAuthUrlResponse(**result)


@router.post("/x/callback", response_model=ConnectorResponse, dependencies=[network_gate("x")])
@oauth_attempts.track_callback("x", flow="connect")
async def x_callback(
    data: XCallbackRequest,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> ConnectorResponse:
    """Handle the X OAuth 2.0 (PKCE) callback."""
    connection = await connect_x(
        db, current_user.id, data.code, data.state, background_tasks
    )
    _capture_social_connected(db, current_user, connection, entry_point=data.entry_point)
    return _connection_to_response(connection)


@router.post("/x/retry-analysis", response_model=ConnectorResponse)
async def x_retry_analysis_endpoint(
    data: RetryAnalysisRequest,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> ConnectorResponse:
    """Retry background analysis for an existing X connection."""
    plan_limits.require_connection_active(db, current_user, data.connection_id)
    connection = await retry_x_analysis(
        db, current_user.id, data.connection_id, background_tasks
    )
    return _connection_to_response(connection)


@router.post("/x/publish", response_model=XPublishResponse)
async def x_publish(
    data: XPublishRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> XPublishResponse:
    """Publish a tweet to X."""
    result = await publish_legacy(
        db, current_user, platform="x", connection_id=data.connection_id,
        text=data.text, post_id=data.post_id, topic_tag=data.topic_tag,
    )
    return XPublishResponse(**result)


@router.get("/x/detail", response_model=ConnectorDetailResponse)
async def x_detail(
    current_user: CurrentUser,
    db: DbSession,
) -> ConnectorDetailResponse:
    """Get X connection detail with live profile insights."""
    data = await get_x_detail(db, current_user.id)
    connection = data["connection"]
    return ConnectorDetailResponse(
        id=connection.id,
        platform=connection.platform,
        platform_user_id=connection.platform_user_id,
        platform_username=connection.platform_username,
        platform_display_name=connection.platform_display_name,
        platform_avatar_url=connection.platform_avatar_url,
        verified_type=connection.verified_type,
        bio=connection.bio,
        last_posts=connection.last_posts,
        processing_status=connection.processing_status,
        processing_error=connection.processing_error,
        processing_error_code=connection.processing_error_code,
        connected_at=connection.created_at,
        reply_permission=connection.reply_permission,
        profile_insights=XProfileInsights(**data["profile_insights"])
        if data["profile_insights"]
        else None,
        token_status=connection.token_status or "valid",
        requires_reauth=x_requires_reauth(connection),
    )


@router.post("/bluesky/auth-url", response_model=BlueskyAuthUrlResponse, dependencies=[network_gate("bluesky")])
@limiter.limit("30/hour")  # each call waits on servers the caller's handle names
async def get_bluesky_oauth_url(
    request: Request,
    data: BlueskyAuthUrlRequest,
    current_user: CurrentUser,
) -> BlueskyAuthUrlResponse:
    """Return Bluesky OAuth authorization URL (handle optional)."""
    result = await get_bluesky_auth_url(data.handle, current_user.id)
    return BlueskyAuthUrlResponse(**result)


@router.post("/bluesky/callback", response_model=ConnectorResponse, dependencies=[network_gate("bluesky")])
@oauth_attempts.track_callback("bluesky", flow="connect")
async def bluesky_callback(
    data: BlueskyCallbackRequest,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> ConnectorResponse:
    connection = await connect_bluesky(
        db, current_user.id, data.code, data.state, data.iss, background_tasks
    )
    _capture_social_connected(db, current_user, connection, entry_point=data.entry_point)
    return _connection_to_response(connection)


@router.post("/bluesky/retry-analysis", response_model=ConnectorResponse)
async def bluesky_retry_analysis(
    data: RetryAnalysisRequest,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> ConnectorResponse:
    plan_limits.require_connection_active(db, current_user, data.connection_id)
    connection = await retry_bluesky_analysis(
        db, current_user.id, data.connection_id, background_tasks
    )
    return _connection_to_response(connection)


@router.post("/bluesky/publish", response_model=BlueskyPublishResponse)
async def bluesky_publish(
    data: BlueskyPublishRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> BlueskyPublishResponse:
    result = await publish_legacy(
        db, current_user, platform="bluesky", connection_id=data.connection_id,
        text=data.text, post_id=data.post_id, topic_tag=data.topic_tag,
    )
    return BlueskyPublishResponse(
        uri=result.get("uri"), permalink=result.get("permalink"),
        tweet_id=result.get("tweet_id") or result.get("uri"),
    )


@router.get("/bluesky/detail", response_model=ConnectorDetailResponse)
async def bluesky_detail(
    current_user: CurrentUser,
    db: DbSession,
) -> ConnectorDetailResponse:
    data = await get_bluesky_detail(db, current_user.id)
    connection = data["connection"]
    return ConnectorDetailResponse(
        id=connection.id,
        platform=connection.platform,
        platform_user_id=connection.platform_user_id,
        platform_username=connection.platform_username,
        platform_display_name=connection.platform_display_name,
        platform_avatar_url=connection.platform_avatar_url,
        verified_type=connection.verified_type,
        bio=connection.bio,
        last_posts=connection.last_posts,
        processing_status=connection.processing_status,
        processing_error=connection.processing_error,
        processing_error_code=connection.processing_error_code,
        connected_at=connection.created_at,
        reply_permission=connection.reply_permission,
        profile_insights=BlueskyProfileInsights(**data["profile_insights"])
        if data["profile_insights"]
        else None,
        token_status=connection.token_status or "valid",
    )


@router.get("/linkedin/auth-url", response_model=LinkedInAuthUrlResponse, dependencies=[network_gate("linkedin")])
async def get_linkedin_oauth_url(
    current_user: CurrentUser,
) -> LinkedInAuthUrlResponse:
    """Get the LinkedIn OAuth authorization URL (personal profiles)."""
    result = get_linkedin_auth_url(current_user.id)
    return LinkedInAuthUrlResponse(**result)


@router.post("/linkedin/callback", response_model=ConnectorResponse, dependencies=[network_gate("linkedin")])
@oauth_attempts.track_callback("linkedin", flow="connect")
async def linkedin_callback(
    data: LinkedInCallbackRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ConnectorResponse:
    """Handle LinkedIn OAuth 2.0 callback."""
    connection = await connect_linkedin(
        db, current_user.id, data.code, data.state,
    )
    _capture_social_connected(db, current_user, connection, entry_point=data.entry_point)
    return _connection_to_response(connection)


@router.post("/linkedin/publish", response_model=LinkedInPublishResponse)
async def linkedin_publish(
    data: LinkedInPublishRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> LinkedInPublishResponse:
    """Publish a post to LinkedIn."""
    result = await publish_legacy(
        db, current_user, platform="linkedin", connection_id=data.connection_id,
        text=data.text, post_id=data.post_id, topic_tag=data.topic_tag,
    )
    return LinkedInPublishResponse(**result)


def _404_if_paused(db: Session, user_id: UUID, connection_id: UUID) -> None:
    """A channel paused past the plan's channels does not exist outside Settings → Channels'
    list: its own pages answer 404, like a foreign id."""
    if connection_id in plan_limits.paused_connection_ids(db, user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connection not found")


@router.get("/{connection_id}/detail", response_model=ConnectorDetailResponse)
async def connection_detail(
    connection_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ConnectorDetailResponse:
    """Get connection detail with live profile insights by connection ID."""
    from app.services.networks.registry import PROVIDERS, require_network_available

    _404_if_paused(db, current_user.id, connection_id)
    data = await get_connection_detail(db, current_user.id, connection_id)
    if data["connection"].platform in PROVIDERS:
        require_network_available(current_user, data["connection"].platform)
    return connector_detail_response(data)


@router.get("/{connection_id}/settings", response_model=AccountSettingsResponse)
def get_account_settings(
    connection_id: UUID,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser,
    db: DbSession,
) -> AccountSettingsResponse:
    """Get per-account settings for a social connection; an account whose posting language
    was never read starts one read of it."""
    from app.models.social_connection import SocialConnection

    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == current_user.id,
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found",
        )
    _404_if_paused(db, current_user.id, connection.id)
    response = account_settings_response(db, connection)
    reading = account_voice.start_language_read(connection, response.voice_post_count)
    if reading:
        background_tasks.add_task(account_voice.read_card_language, connection.id)
    response.posting_language_reading = reading is not None
    return response


@router.put("/{connection_id}/settings", response_model=AccountSettingsResponse)
def update_account_settings(
    connection_id: UUID,
    data: AccountSettingsUpdate,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser,
    db: DbSession,
) -> AccountSettingsResponse:
    """Update per-account settings for a social connection (partial update)."""
    from app.models.social_connection import SocialConnection

    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == current_user.id,
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found",
        )
    _404_if_paused(db, current_user.id, connection.id)

    # The engine MCP's update_instructions runs too.
    response, reading = account_voice.save_settings(db, connection, data.model_dump(exclude_unset=True))
    if reading:
        # Back on the language read from the posts: read it now.
        background_tasks.add_task(account_voice.read_card_language, connection.id)
    return response


@router.delete(
    "/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def disconnect(
    connection_id: UUID,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    """Disconnect a social media connection."""
    from app.models.social_connection import SocialConnection

    # Capture platform BEFORE delete so the analytics event has context.
    conn = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == current_user.id,
        )
        .first()
    )
    refuse_on_cloud(conn)
    platform = conn.platform if conn else None

    await disconnect_connection(
        db,
        current_user.id,
        connection_id,
        background_tasks,
    )

    if platform:
        analytics_capture(
            distinct_id=current_user.id,
            event="social_account_disconnected",
            properties={"platform": platform, "connection_id": connection_id},
        )


# Meta connect (Instagram, Facebook Pages) lives in its own module, under this
# router's prefix and tag; included last so the routes above keep their order.
from app.api.routes.connectors_meta import router as _meta_router  # noqa: E402

from app.api.routes.connectors_tiktok import router as _tiktok_router  # noqa: E402

router.include_router(_meta_router)
router.include_router(_tiktok_router)

from app.api.routes.connectors_pinterest import router as _pinterest_router  # noqa: E402

router.include_router(_pinterest_router)

from app.api.routes.connectors_mastodon import router as _mastodon_router  # noqa: E402

router.include_router(_mastodon_router)

from app.api.routes.connectors_google_business import router as _google_business_router  # noqa: E402

router.include_router(_google_business_router)

from app.api.routes.connectors_snapchat import router as _snapchat_router  # noqa: E402

router.include_router(_snapchat_router)

from app.api.routes.connectors_telegram import router as _telegram_router  # noqa: E402

router.include_router(_telegram_router)

from app.api.routes.connectors_discord import router as _discord_router  # noqa: E402

router.include_router(_discord_router)

from app.api.routes.connectors_youtube import router as _youtube_router  # noqa: E402

router.include_router(_youtube_router)
