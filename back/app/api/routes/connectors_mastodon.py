"""Mastodon connect on any server: the authorize URL for the
server the user named, and the callback that makes the connection."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.connectors import ConnectorResponse
from app.schemas.mastodon import MastodonAuthUrlRequest, MastodonAuthUrlResponse, MastodonCallbackRequest
from app.services import oauth_attempts
from app.services.mastodon import oauth

router = APIRouter(prefix="/mastodon", dependencies=[network_gate("mastodon")])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.post("/auth-url", response_model=MastodonAuthUrlResponse)
@limiter.limit("30/hour")  # each call waits on a server the caller names
async def auth_url(request: Request, data: MastodonAuthUrlRequest, current_user: CurrentUser, db: DbSession):
    return await oauth.auth_url(db, current_user.id, data.instance)


@router.post("/callback", response_model=ConnectorResponse)
@oauth_attempts.track_callback("mastodon", flow="connect")
async def callback(data: MastodonCallbackRequest, current_user: CurrentUser, db: DbSession,
                   background_tasks: BackgroundTasks):
    from app.api.routes.connectors import _capture_social_connected, _connection_to_response
    from app.services.connectors.meta_connect import schedule_connect_refresh
    from app.services.networks.registry import supports

    conn = await oauth.connect(db, current_user.id, data.state, data.code)
    if supports("mastodon", "archive"):
        schedule_connect_refresh(background_tasks, [conn])
    _capture_social_connected(db, current_user, conn, entry_point=data.entry_point)
    return _connection_to_response(conn)
