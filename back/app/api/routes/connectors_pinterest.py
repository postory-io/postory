"""Pinterest connect (preview-gated) and the account's boards.

The boards are the choices of a Pin's ``board_id`` setting: the settings model
names this path (``settings_models.PINTEREST_BOARDS_PATH``, ``x-postory-options``)
and the composer's account-choice field reads it — list, or make one.
"""

from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.models.user import User
from app.schemas.connectors import ConnectorResponse
from app.schemas.meta_connect import MetaAuthUrlResponse, MetaCallbackRequest
from app.services import oauth_attempts
from app.services.connectors import pinterest
from app.services.connectors.meta_connect import schedule_connect_refresh

router = APIRouter(prefix="/pinterest", dependencies=[network_gate("pinterest")])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


class AccountChoice(BaseModel):
    value: str
    label: str
    # A short note beside the label (a board's privacy: "secret").
    detail: Optional[str] = None


class AccountChoices(BaseModel):
    options: list[AccountChoice]
    # A new choice can be made here (POST the same path).
    can_create: bool = False


class AccountChoiceCreate(BaseModel):
    label: str = Field(min_length=1, max_length=50)


def _pinterest_connection(db: Session, user: User, connection_id: UUID):
    from app.services import plan_limits
    from app.services.coded_http_error import CodedHTTPException
    from app.services.mentions import owned_connection

    conn = owned_connection(db, user.id, connection_id)
    if conn is None or conn.platform != "pinterest":
        raise CodedHTTPException(404, detail="Connection not found", code="connection_not_found")
    plan_limits.require_connection_active(db, user, connection_id)
    return conn


@router.get("/auth-url", response_model=MetaAuthUrlResponse)
def auth_url(current_user: CurrentUser):
    return pinterest.auth_url(current_user.id)


@router.post("/callback", response_model=ConnectorResponse)
@oauth_attempts.track_callback("pinterest", flow="connect")
async def callback(data: MetaCallbackRequest, current_user: CurrentUser, db: DbSession,
                   background_tasks: BackgroundTasks):
    from app.api.routes.connectors import _capture_social_connected, _connection_to_response

    conn = await pinterest.connect(db, current_user.id, data.state, data.code)
    schedule_connect_refresh(background_tasks, [conn])
    _capture_social_connected(db, current_user, conn, entry_point=data.entry_point)
    return _connection_to_response(conn)


@router.get("/{connection_id}/boards", response_model=AccountChoices)
async def list_boards(connection_id: UUID, current_user: CurrentUser, db: DbSession):
    conn = _pinterest_connection(db, current_user, connection_id)
    return {"options": await pinterest.list_boards(db, conn), "can_create": True}


@router.post("/{connection_id}/boards", response_model=AccountChoice)
async def create_board(connection_id: UUID, body: AccountChoiceCreate, current_user: CurrentUser, db: DbSession):
    conn = _pinterest_connection(db, current_user, connection_id)
    return await pinterest.create_board(db, conn, body.label.strip())
