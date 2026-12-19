"""Connect a Telegram channel or group.

``POST /accounts/telegram/connect`` issues a connect token and its deep links;
the user follows them in Telegram, the bot's webhook checks the chat and holds
it (``services/telegram_channels/connect.py``), and the web polls
``GET /accounts/telegram/connect/{token}``: ``confirm`` names the chat and who
added the bot, and ``POST …/{token}/confirm`` with the code the bot sent that
person connects it; then ``connected`` (with the connection) or ``failed``
(with a code).
"""

from datetime import datetime, timezone
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.connectors import ConnectorResponse
from app.services.coded_http_error import CodedHTTPException
from app.services.telegram_channels import api, connect

router = APIRouter(prefix="/telegram", dependencies=[network_gate("telegram")])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


class TelegramConnectRequest(BaseModel):
    kind: Literal["channel", "group"]
    entry_point: Optional[str] = None


class TelegramConnectStart(BaseModel):
    token: str
    kind: Literal["channel", "group"]
    bot_username: str
    # A channel's first step: the bot's chat (empty for a group).
    start_link: str
    # Telegram's picker that adds the bot as an admin.
    add_link: str
    expires_at: datetime


class TelegramChat(BaseModel):
    title: str
    type: Optional[str] = None
    username: Optional[str] = None


class TelegramPerson(BaseModel):
    name: Optional[str] = None
    username: Optional[str] = None


class TelegramConnectStatus(BaseModel):
    state: Literal["waiting", "started", "confirm", "connected", "failed"]
    code: Optional[str] = None
    connection: Optional[ConnectorResponse] = None
    # ``confirm``: the chat held for the code, and the Telegram user who added the bot.
    chat: Optional[TelegramChat] = None
    added_by: Optional[TelegramPerson] = None


class TelegramConnectConfirm(BaseModel):
    code: str = Field(min_length=1, max_length=16)


@router.post("/connect", response_model=TelegramConnectStart)
async def start_connect(body: TelegramConnectRequest, current_user: CurrentUser) -> TelegramConnectStart:
    from app.services import telegram_link

    if not api.configured():
        raise CodedHTTPException(503, detail="Telegram is not set up on this server.", code="telegram_not_configured")
    bot = await telegram_link.resolve_bot_username(retries=0)
    if not bot:
        raise CodedHTTPException(503, detail="Telegram is unreachable. Try again in a moment.",
                                 code="telegram_unreachable")
    token = connect.issue(current_user.id, body.kind, body.entry_point)
    return TelegramConnectStart(
        token=token, kind=body.kind, bot_username=bot, **connect.links(bot, token, body.kind),
        expires_at=datetime.now(timezone.utc) + connect.TOKEN_TTL,
    )


def _status(db: Session, state: dict, user_id: UUID) -> TelegramConnectStatus:
    from app.api.routes.connectors import _connection_to_response

    connection = None
    if state.get("state") == "connected" and state.get("connection_id"):
        row = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == UUID(state["connection_id"]), SocialConnection.user_id == user_id)
            .first()
        )
        connection = _connection_to_response(row) if row is not None else None
    chat = added_by = None
    if state.get("state") == "confirm":
        held = state.get("chat") or {}
        chat = TelegramChat(title=held.get("title") or "", type=held.get("type"), username=held.get("username"))
        person = state.get("connector") or {}
        added_by = TelegramPerson(name=person.get("name"), username=person.get("username"))
    return TelegramConnectStatus(state=state.get("state", "waiting"), code=state.get("code"), connection=connection,
                                 chat=chat, added_by=added_by)


def _expired() -> CodedHTTPException:
    return CodedHTTPException(404, detail="This Telegram connect link expired. Start again.",
                              code="telegram_connect_expired")


@router.get("/connect/{token}", response_model=TelegramConnectStatus)
def connect_status(token: str, current_user: CurrentUser, db: DbSession) -> TelegramConnectStatus:
    state = connect.status_of(token, current_user.id)
    if state is None:
        raise _expired()
    return _status(db, state, current_user.id)


@router.post("/connect/{token}/confirm", response_model=TelegramConnectStatus)
async def confirm_connect(token: str, body: TelegramConnectConfirm, current_user: CurrentUser,
                          db: DbSession) -> TelegramConnectStatus:
    """Connect the chat Telegram holds for this token, by the code the bot sent
    the Telegram user who added it: only this token's own user, only with it."""
    try:
        state = await connect.confirm(db, token, current_user.id, body.code)
    except connect.NotPending:
        raise CodedHTTPException(409, detail="This Telegram connect is not waiting for a code.",
                                 code="telegram_connect_not_pending") from None
    except connect.WrongCode as wrong:
        raise CodedHTTPException(422, detail="That code is not right. Check the bot's message in Telegram.",
                                 code="telegram_code_wrong", fields={"tries_left": wrong.left}) from None
    if state is None:
        raise _expired()
    return _status(db, state, current_user.id)
