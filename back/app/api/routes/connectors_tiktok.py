"""Reviewer-gated TikTok Login Kit and current creator settings."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from pydantic import BaseModel

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.models.user import User
from app.schemas.connectors import ConnectorResponse
from app.schemas.meta_connect import MetaAuthUrlResponse, MetaCallbackRequest
from app.services import oauth_attempts
from app.services.connectors import tiktok
from app.services.connectors.meta_connect import schedule_connect_refresh

router = APIRouter(prefix="/tiktok", dependencies=[network_gate("tiktok")])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


class CreatorInfo(BaseModel):
    creator_avatar_url: str
    creator_username: str
    creator_nickname: str
    privacy_level_options: list[str]
    comment_disabled: bool
    duet_disabled: bool
    stitch_disabled: bool
    max_video_post_duration_sec: int


@router.get("/{connection_id}/creator-info", response_model=CreatorInfo)
async def creator_info(connection_id: UUID, current_user: CurrentUser, db: DbSession):
    from app.services import plan_limits
    from app.services.coded_http_error import CodedHTTPException
    from app.services.mentions import owned_connection

    conn = owned_connection(db, current_user.id, connection_id)
    if conn is None or conn.platform != "tiktok":
        raise CodedHTTPException(404, detail="Connection not found", code="connection_not_found")
    plan_limits.require_connection_active(db, current_user, connection_id)
    return await tiktok.creator_info(db, conn)


@router.get("/auth-url", response_model=MetaAuthUrlResponse)
def auth_url(current_user: CurrentUser):
    return tiktok.auth_url(current_user.id)


@router.post("/callback", response_model=ConnectorResponse)
@oauth_attempts.track_callback("tiktok", flow="connect")
async def callback(data: MetaCallbackRequest, current_user: CurrentUser, db: DbSession, background_tasks: BackgroundTasks):
    from app.api.routes.connectors import _capture_social_connected, _connection_to_response

    conn = await tiktok.connect(db, current_user.id, data.state, data.code)
    if "video.list" in (conn.granted_scopes or "").split():
        schedule_connect_refresh(background_tasks, [conn])
    _capture_social_connected(db, current_user, conn, entry_point=data.entry_point)
    return _connection_to_response(conn)
