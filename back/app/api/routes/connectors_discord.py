"""Discord connect (the bot added to a server) and the server's channels.

The channels are the choices of a post's ``channel_id`` setting: the settings model
names this path (``settings_models.DISCORD_CHANNELS_PATH``, ``x-postory-options``).
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.api.routes.connectors_pinterest import AccountChoices
from app.database import get_db
from app.models.user import User
from app.schemas.connectors import ConnectorResponse
from app.schemas.meta_connect import MetaAuthUrlResponse, MetaCallbackRequest
from app.services import oauth_attempts
from app.services.discord_servers import connect as discord

router = APIRouter(prefix="/discord", dependencies=[network_gate("discord")])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/auth-url", response_model=MetaAuthUrlResponse)
def auth_url(current_user: CurrentUser):
    return discord.auth_url(current_user.id)


@router.post("/callback", response_model=ConnectorResponse)
@oauth_attempts.track_callback("discord", flow="connect")
async def callback(data: MetaCallbackRequest, current_user: CurrentUser, db: DbSession,
                   background_tasks: BackgroundTasks):
    from app.api.routes.connectors import _capture_social_connected, _connection_to_response

    conn = await discord.connect(db, current_user.id, data.state, data.code)
    _capture_social_connected(db, current_user, conn, entry_point=data.entry_point)
    return _connection_to_response(conn)


@router.get("/{connection_id}/channels", response_model=AccountChoices)
async def list_channels(connection_id: UUID, current_user: CurrentUser, db: DbSession):
    from app.services import plan_limits
    from app.services.coded_http_error import CodedHTTPException
    from app.services.mentions import owned_connection

    conn = owned_connection(db, current_user.id, connection_id)
    if conn is None or conn.platform != "discord":
        raise CodedHTTPException(404, detail="Connection not found", code="connection_not_found")
    plan_limits.require_connection_active(db, current_user, connection_id)
    return {"options": await discord.list_channels(db, conn)}
