"""Google Business Profile connect: consent, then the business locations to pick.

Included at the end of ``connectors.py`` (same ``/accounts`` prefix and tag);
every route is preview-gated (``network_gate``). The flow is
``services/connectors/google_business.py``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.models.user import User
from app.schemas.google_business import (
    GoogleBusinessCallbackResponse,
    GoogleBusinessSelectRequest,
    GoogleBusinessSelectResponse,
)
from app.schemas.meta_connect import MetaAuthUrlResponse, MetaCallbackRequest
from app.services import oauth_attempts
from app.services.analytics import capture as analytics_capture
from app.services.connector_events import capture_social_connected
from app.services.connectors import google_business

router = APIRouter(prefix="/google_business", tags=["Connectors"],
                   dependencies=[network_gate(google_business.PLATFORM)])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _response(c):
    # Function-local: connectors.py includes this router at its end (a cycle).
    from app.api.routes.connectors import _connection_to_response

    return _connection_to_response(c)


@router.get("/auth-url", response_model=MetaAuthUrlResponse)
def get_google_business_auth_url(current_user: CurrentUser) -> MetaAuthUrlResponse:
    """Google's consent URL for ``business.manage`` (offline: a refresh token)."""
    return MetaAuthUrlResponse(**google_business.auth_url(current_user.id))


@router.post("/callback", response_model=GoogleBusinessCallbackResponse)
@oauth_attempts.track_callback(google_business.PLATFORM, flow="connect")
async def google_business_callback(data: MetaCallbackRequest, current_user: CurrentUser, db: DbSession):
    """Exchange Google's code: the one location connected, or the locations to pick from."""
    result = await google_business.complete_callback(db, current_user, data.code, data.state)
    if result["status"] == "select":
        return result
    connections = result["connections"]
    for connection in connections:
        capture_social_connected(db, current_user, connection, entry_point=data.entry_point,
                                 capture=analytics_capture)
    return {"status": "connected", "connections": [_response(c) for c in connections]}


@router.post("/select", response_model=GoogleBusinessSelectResponse)
def google_business_select(data: GoogleBusinessSelectRequest, current_user: CurrentUser,
                           db: DbSession) -> GoogleBusinessSelectResponse:
    """Connect the picked locations of a callback's grant (15 minutes, single use)."""
    connections, attempt = google_business.select_candidates(db, current_user, data.grant_id, data.ids)
    for connection in connections:
        capture_social_connected(db, current_user, connection, capture=analytics_capture,
                                 attempt=attempt or None)
    return GoogleBusinessSelectResponse(connections=[_response(c) for c in connections])
