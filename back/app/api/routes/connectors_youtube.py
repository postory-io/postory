"""YouTube connect: Google's consent, then the consent's channel connected.

Included at the end of ``connectors.py`` (same ``/accounts`` prefix and tag);
every route is preview-gated (``network_gate``). The flow is
``services/connectors/youtube.py``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.models.user import User
from app.schemas.connectors import ConnectorResponse
from app.schemas.meta_connect import MetaAuthUrlResponse, MetaCallbackRequest
from app.services import oauth_attempts
from app.services.connectors import youtube

router = APIRouter(prefix="/youtube", dependencies=[network_gate(youtube.PLATFORM)])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/auth-url", response_model=MetaAuthUrlResponse)
def get_youtube_auth_url(current_user: CurrentUser) -> MetaAuthUrlResponse:
    """Google's consent URL for ``youtube.upload`` and ``youtube.readonly`` (offline: a refresh token)."""
    return MetaAuthUrlResponse(**youtube.auth_url(current_user.id))


@router.post("/callback", response_model=ConnectorResponse)
@oauth_attempts.track_callback(youtube.PLATFORM, flow="connect")
async def youtube_callback(data: MetaCallbackRequest, current_user: CurrentUser, db: DbSession):
    """Exchange Google's code and connect (or reconnect) the consent's channel."""
    # Function-local: connectors.py includes this router at its end (a cycle).
    from app.api.routes.connectors import _capture_social_connected, _connection_to_response

    connection = await youtube.connect(db, current_user, data.code, data.state)
    _capture_social_connected(db, current_user, connection, entry_point=data.entry_point)
    return _connection_to_response(connection)
