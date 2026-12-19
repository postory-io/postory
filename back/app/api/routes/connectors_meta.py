"""Meta connect routes: Instagram (Instagram Login or via a Facebook Page) and Facebook Pages.

Included at the end of ``connectors.py`` (same ``/accounts`` prefix and tag).
The callback gates by the network its state names, not by a path segment.
"""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.models.user import User
from app.services import oauth_attempts
from app.services.analytics import capture as analytics_capture
from app.services.connector_events import capture_social_connected
from app.services.connectors import (
    complete_meta_callback,
    get_meta_auth_url,
    select_meta_candidates,
)
from app.services.connectors.meta_connect import schedule_connect_refresh
from app.schemas.connectors import ConnectorResponse
from app.schemas.meta_connect import (
    InstagramVariant,
    MetaAuthUrlResponse,
    MetaCallbackRequest,
    MetaCallbackResponse,
    MetaSelectRequest,
    MetaSelectResponse,
)

router = APIRouter(tags=["Connectors"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _response(c) -> ConnectorResponse:
    """A connected row as every connect callback answers it."""
    # Function-local: connectors.py includes this router at its end (a cycle).
    from app.api.routes.connectors import _connection_to_response

    return _connection_to_response(c)


@router.get(
    "/instagram/auth-url",
    response_model=MetaAuthUrlResponse,
    dependencies=[network_gate("instagram")],
)
async def get_instagram_oauth_url(
    current_user: CurrentUser,
    variant: Annotated[InstagramVariant, Query()] = "instagram_login",
) -> MetaAuthUrlResponse:
    """Instagram authorize URL: Instagram Login, or Facebook Login for an account behind a Page."""
    return MetaAuthUrlResponse(**get_meta_auth_url(current_user.id, "instagram", variant))


@router.get(
    "/facebook/auth-url",
    response_model=MetaAuthUrlResponse,
    dependencies=[network_gate("facebook")],
)
async def get_facebook_oauth_url(current_user: CurrentUser) -> MetaAuthUrlResponse:
    """Facebook Login authorize URL for Pages."""
    return MetaAuthUrlResponse(**get_meta_auth_url(current_user.id, "facebook", "facebook_login"))


@router.post("/meta/callback", response_model=MetaCallbackResponse)
@oauth_attempts.track_callback("meta", flow="connect")
async def meta_callback(
    data: MetaCallbackRequest,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
):
    """Exchange Meta's code: connected, or the Pages / Instagram accounts to pick from."""
    result = await complete_meta_callback(db, current_user, data.code, data.state)
    if result["status"] == "select":
        return result
    connections = result["connections"]
    schedule_connect_refresh(background_tasks, connections)
    for connection in connections:
        capture_social_connected(
            db, current_user, connection, entry_point=data.entry_point, capture=analytics_capture
        )
    return {"status": "connected", "connections": [_response(c) for c in connections]}


@router.post("/meta/select", response_model=MetaSelectResponse)
def meta_select(
    data: MetaSelectRequest,
    current_user: CurrentUser,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> MetaSelectResponse:
    """Connect the picked candidates of a callback's grant (15 minutes, single use)."""
    connections, attempt = select_meta_candidates(db, current_user, data.grant_id, data.ids)
    schedule_connect_refresh(background_tasks, connections)
    for connection in connections:
        capture_social_connected(
            db, current_user, connection, capture=analytics_capture, attempt=attempt or None
        )
    return MetaSelectResponse(connections=[_response(c) for c in connections])
