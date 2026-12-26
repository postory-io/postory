"""TikTok Login Kit, and what an account allows for a post now (``creator_info``): the
audiences its owner may pick, the interactions it turned off, its longest video, its name.

The settings model names that path (``settings_models.TIKTOK_CREATOR_PATH``,
``x-postory-options``): the composer's TikTok settings read it once per account.
"""
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from pydantic import BaseModel

from app.api.deps import get_current_active_user, network_gate
from app.api.routes.connectors_pinterest import AccountChoices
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


class TikTokCreator(BaseModel):
    nickname: Optional[str] = None
    username: Optional[str] = None
    avatar_url: Optional[str] = None
    #: The account's own longest video, in seconds; null: not told.
    max_video_seconds: Optional[int] = None
    comment_disabled: bool = False
    duet_disabled: bool = False
    stitch_disabled: bool = False
    #: The account may send to its TikTok inbox (``video.upload``).
    can_upload: bool = False


class TikTokCreatorChoices(AccountChoices):
    creator: TikTokCreator


@router.get("/{connection_id}/creator", response_model=TikTokCreatorChoices)
async def read_creator(
    connection_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
):
    from app.services import plan_limits
    from app.services.coded_http_error import CodedHTTPException
    from app.services.mentions import owned_connection
    from app.services.networks.tiktok import privacy_choices

    conn = owned_connection(db, current_user.id, connection_id)
    if conn is None or conn.platform != "tiktok":
        raise CodedHTTPException(404, detail="Connection not found", code="connection_not_found")
    plan_limits.require_connection_active(db, current_user, connection_id)
    can_upload = "video.upload" in (conn.granted_scopes or "").split()
    info = await tiktok.creator_info(db, conn)
    return {
        "options": privacy_choices(info),
        "creator": {
            "nickname": info.get("creator_nickname"),
            "username": info.get("creator_username"),
            "avatar_url": info.get("creator_avatar_url"),
            "max_video_seconds": info.get("max_video_post_duration_sec"),
            **{f"{name}_disabled": bool(info.get(f"{name}_disabled")) for name in ("comment", "duet", "stitch")},
            "can_upload": can_upload,
        },
    }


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
