"""Pydantic schemas for the Telegram channel API."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class TelegramLinkResponse(BaseModel):
    """Returned from POST /telegram/link — what the connect dialog renders."""

    deep_link: str
    qr_data_url: str
    bot_username: str
    expires_at: datetime
    # Convenience for the FE so it doesn't have to parse the deep link.
    token: str


class TelegramStatusResponse(BaseModel):
    connected: bool
    tg_username: Optional[str] = None
    tg_first_name: Optional[str] = None
    connected_at: Optional[datetime] = None
    bot_username: Optional[str] = None
    #: Whether this server has a Telegram bot to connect: without one nothing offers it.
    available: bool = True


class TelegramDisconnectResponse(BaseModel):
    disconnected: bool


class TelegramTestResponse(BaseModel):
    sent: bool
    detail: Optional[str] = None
