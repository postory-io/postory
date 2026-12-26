"""Snapchat connect (preview-gated): the user's Public Profile."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.models.user import User
from app.schemas.connectors import ConnectorResponse
from app.schemas.meta_connect import MetaAuthUrlResponse, MetaCallbackRequest
from app.services import oauth_attempts
from app.services.connectors import snapchat

router = APIRouter(prefix="/snapchat", dependencies=[network_gate("snapchat")])
CurrentUser = Annotated[User, Depends(get_current_active_user)]


@router.get("/auth-url", response_model=MetaAuthUrlResponse)
def auth_url(current_user: CurrentUser):
    return snapchat.auth_url(current_user.id)


@router.post("/callback", response_model=ConnectorResponse)
@oauth_attempts.track_callback("snapchat", flow="connect")
async def callback(data: MetaCallbackRequest, current_user: CurrentUser, db: Annotated[Session, Depends(get_db)]):
    from app.api.routes.connectors import _capture_social_connected, _connection_to_response

    conn = await snapchat.connect(db, current_user.id, data.state, data.code)
    _capture_social_connected(db, current_user, conn, entry_point=data.entry_point)
    return _connection_to_response(conn)
