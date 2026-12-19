"""Telegram channel HTTP surface.

  POST   /telegram/link    — issue a connect deep link + QR (authed)
  GET    /telegram/status  — connection state (authed; polled by FE dialog)
  DELETE /telegram         — disconnect (authed)
  POST   /telegram/webhook/{secret_path} — Telegram inbound updates (public)

The webhook is the only public route. It has two layers of secret:
  1. The URL path segment itself is unguessable.
  2. Telegram echoes our `secret_token` back in `X-Telegram-Bot-Api-Secret-Token`,
     which we compare in constant time.
"""
from __future__ import annotations

import hmac
import logging
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.config import settings
from app.database import get_db
from app.models.user import User
from app.schemas.telegram import (
    TelegramDisconnectResponse,
    TelegramLinkResponse,
    TelegramStatusResponse,
    TelegramTestResponse,
)
from app.services import telegram as tg
from app.services import telegram_link as tg_link


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["Telegram"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _require_configured() -> None:
    if not settings.postory_telegram_bot_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram channel is not configured on this server",
        )


@router.post("/link", response_model=TelegramLinkResponse)
async def create_link(
    current_user: CurrentUser, db: DbSession
) -> TelegramLinkResponse:
    _require_configured()
    # The process cache, else the workers' shared Redis copy, else getMe.
    # retries=0 deliberately: a user is waiting on this response, and the
    # 503 below already tells them to try again in a moment. The retry
    # budget belongs to the startup path, which is also what stops us
    # landing here in the first place (services/telegram.py READ_RETRIES).
    bot_username = await tg_link.resolve_bot_username(retries=0)
    if not bot_username:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram bot is unreachable. Try again in a moment.",
        )

    token = tg_link.issue_link_token(db, current_user.id)
    deep_link = tg_link.build_deep_link(token)
    qr_data_url = tg_link.build_qr_data_url(deep_link)

    # We don't have the token row's expires_at returned, but TOKEN_TTL is known.
    expires_at = datetime.now(timezone.utc) + tg_link.TOKEN_TTL

    return TelegramLinkResponse(
        deep_link=deep_link,
        qr_data_url=qr_data_url,
        bot_username=bot_username,
        expires_at=expires_at,
        token=token,
    )


@router.get("/status", response_model=TelegramStatusResponse)
def get_status(
    current_user: CurrentUser, db: DbSession
) -> TelegramStatusResponse:
    conn = tg_link.get_active_connection(db, current_user.id)
    bot_username = tg_link.get_bot_username()
    available = bool(settings.postory_telegram_bot_token)
    if conn is None:
        return TelegramStatusResponse(connected=False, bot_username=bot_username, available=available)
    return TelegramStatusResponse(
        connected=True,
        tg_username=conn.tg_username,
        tg_first_name=conn.tg_first_name,
        connected_at=conn.connected_at,
        bot_username=bot_username,
        available=available,
    )


@router.delete("", response_model=TelegramDisconnectResponse)
async def disconnect(
    current_user: CurrentUser, db: DbSession
) -> TelegramDisconnectResponse:
    disconnected = await tg_link.disconnect(db, current_user.id)
    return TelegramDisconnectResponse(disconnected=disconnected)


@router.post("/test", response_model=TelegramTestResponse)
async def send_test_message(
    current_user: CurrentUser, db: DbSession
) -> TelegramTestResponse:
    """Send a test notification to the user's connected Telegram chat."""
    _require_configured()
    conn = tg_link.get_active_connection(db, current_user.id)
    if conn is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No active Telegram connection. Connect first.",
        )

    # If this chat is shared with other Postory accounts, label the test so
    # the reader can tell which account it's about.
    from app.models.telegram_connection import TelegramConnection

    shared_chat = (
        db.query(TelegramConnection)
        .filter(
            TelegramConnection.chat_id == conn.chat_id,
            TelegramConnection.is_active.is_(True),
            TelegramConnection.user_id != current_user.id,
        )
        .first()
        is not None
    )
    account_line = ""
    if shared_chat:
        label = (current_user.name or "").strip() or (
            current_user.email.split("@", 1)[0] if current_user.email else ""
        )
        if label:
            account_line = f"👤 <i>{tg.html_escape(label)}</i>\n"
    text = (
        f"{account_line}<b>🔔 Test notification from Postory</b>\n\n"
        "If you can read this, your Telegram channel is working. "
        "You'll get future notifications here automatically."
    )
    result = await tg.send_message_async(conn.chat_id, text)

    if isinstance(result, tg.SendOk):
        return TelegramTestResponse(sent=True)
    if isinstance(result, tg.SendBlocked):
        # User blocked the bot — flip is_active so the UI updates.
        from datetime import datetime, timezone

        conn.is_active = False
        conn.disconnected_at = datetime.now(timezone.utc)
        conn.last_error = result.description
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Telegram says the bot is blocked. Reconnect to fix.",
        )
    if isinstance(result, tg.SendRateLimited):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Telegram rate limit. Try again in {result.retry_after}s.",
        )
    # SendError
    logger.error(
        "Telegram test send error user=%s status=%s desc=%s",
        current_user.id,
        result.status_code,
        result.description,
    )
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"Telegram error: {result.description}",
    )


@router.post("/webhook/{secret_path}", include_in_schema=False)
async def webhook(
    secret_path: str,
    request: Request,
    db: DbSession,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Receive updates from Telegram.

    We accept the update only if BOTH:
      - the URL path matches our configured `postory_telegram_webhook_path`
      - the `X-Telegram-Bot-Api-Secret-Token` header matches `postory_telegram_webhook_secret`
    Both checks use hmac.compare_digest to avoid timing leaks.
    """
    expected_path = settings.postory_telegram_webhook_path or ""
    expected_secret = settings.postory_telegram_webhook_secret or ""
    if not expected_path or not expected_secret:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    # bytes, not str: compare_digest raises TypeError on non-ASCII str, so an
    # attacker-supplied path segment would 500 instead of 404.
    if not hmac.compare_digest(
        secret_path.encode("utf-8"), expected_path.encode("utf-8")
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if not x_telegram_bot_api_secret_token or not hmac.compare_digest(
        x_telegram_bot_api_secret_token.encode("utf-8"), expected_secret.encode("utf-8")
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)

    try:
        payload = await request.json()
    except Exception:
        # Malformed body — ack to stop Telegram retrying forever.
        return {"ok": True}
    if not isinstance(payload, dict):
        return {"ok": True}

    # A channel or group being connected, or one the bot posts to
    # (services/telegram_channels/connect.py): its updates first.
    from app.services.telegram_channels import connect as chat_connect

    if await chat_connect.handle_update(db, payload):
        return {"ok": True}

    # /stop handled inline since parse_update only recognizes /start + my_chat_member.
    msg = payload.get("message") or payload.get("edited_message") or {}
    command = tg.bot_command(msg)
    if command is not None and command[0] == "/stop":
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        if isinstance(chat_id, int):
            await tg_link.handle_stop_command(db, chat_id)
        return {"ok": True}

    parsed = tg.parse_update(payload)
    if parsed is None:
        return {"ok": True}

    if isinstance(parsed, tg.MyChatMemberUpdate):
        tg_link.handle_my_chat_member(db, parsed)
        return {"ok": True}

    await tg_link.handle_start_update(db, parsed)
    return {"ok": True}
