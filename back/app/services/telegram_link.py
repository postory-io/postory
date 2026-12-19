"""Telegram bot business logic — link tokens, binding, disconnect.

The Telegram Bot API client (``app.services.telegram``) is stateless. This
module wraps it with our domain rules:
  * `issue_link_token` — short-lived single-use token used in the deep link
  * `handle_start_update` — bind a chat to a user when `/start <token>` arrives
  * `handle_my_chat_member` — react to user blocking the bot
  * `disconnect` — user-initiated disconnect from the web UI
"""
from __future__ import annotations

import base64
import io
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from app.config import settings
from app.models.telegram_connection import TelegramConnection
from app.models.telegram_link_token import TelegramLinkToken
from app.services import telegram as tg
from app.services.analytics import capture as analytics_capture


logger = logging.getLogger(__name__)


TOKEN_TTL = timedelta(minutes=15)
# Cached bot username — set on backend startup (resolve_bot_username).
_BOT_USERNAME: Optional[str] = None

# The username never changes, yet every uvicorn worker boot (each worker per
# deploy, plus --limit-max-requests recycles) would call getMe for it, enough
# for Telegram's flood control to answer 429. So the workers share it through Redis: getMe runs on a miss only. Keyed by the bot
# id (the public part of the token before ":") so a token for another bot never
# reads a stale name.
BOT_USERNAME_CACHE_SECONDS = 24 * 3600


def set_bot_username(username: str) -> None:
    global _BOT_USERNAME
    _BOT_USERNAME = username


def get_bot_username() -> Optional[str]:
    return _BOT_USERNAME


def _bot_username_cache_key() -> Optional[str]:
    token = settings.postory_telegram_bot_token
    if not token:
        return None
    return f"telegram:bot_username:{token.split(':', 1)[0]}"


def _read_shared_bot_username() -> Optional[str]:
    """The username another worker cached, or None (Redis down reads as a miss)."""
    key = _bot_username_cache_key()
    if key is None:
        return None
    try:
        from app.services.task_redis import get_redis

        value = get_redis().get(key)
    except Exception as exc:
        logger.warning("Telegram bot username cache unreadable: %s", type(exc).__name__)
        return None
    return value or None


def _write_shared_bot_username(username: str) -> None:
    key = _bot_username_cache_key()
    if key is None:
        return
    try:
        from app.services.task_redis import get_redis

        get_redis().set(key, username, ex=BOT_USERNAME_CACHE_SECONDS)
    except Exception as exc:
        logger.warning("Telegram bot username cache unwritable: %s", type(exc).__name__)


async def resolve_bot_username(*, retries: int = tg.READ_RETRIES) -> Optional[str]:
    """The bot's username: this process's cache, then the workers' shared
    Redis cache, then getMe (whose answer fills both). None when all fail.

    ``retries`` goes to getMe: the startup task keeps the full budget; a request
    a user waits on passes 0 (no timeout retry, no 429 wait).
    """
    if _BOT_USERNAME:
        return _BOT_USERNAME
    username = _read_shared_bot_username()
    if not username:
        me = await tg.get_me(retries=retries)
        username = (me or {}).get("username")
        if not username:
            return None
        _write_shared_bot_username(username)
    set_bot_username(username)
    return username


# ---------------------------------------------------------------------------
# Link token issuance
# ---------------------------------------------------------------------------


def issue_link_token(db: Session, user_id: UUID) -> str:
    """Mint a new single-use 32-char token for this user.

    Also cleans up any expired or used tokens for this user so the table
    doesn't grow unbounded. The 64-char column gives us plenty of headroom
    over the 32 chars `token_urlsafe(24)` produces.
    """
    now = datetime.now(timezone.utc)
    # Drop stale tokens for this user (best-effort; not strictly required).
    (
        db.query(TelegramLinkToken)
        .filter(
            TelegramLinkToken.user_id == user_id,
            (
                (TelegramLinkToken.expires_at < now)
                | (TelegramLinkToken.used_at.isnot(None))
            ),
        )
        .delete(synchronize_session=False)
    )
    token = secrets.token_urlsafe(24)
    db.add(
        TelegramLinkToken(
            token=token,
            user_id=user_id,
            expires_at=now + TOKEN_TTL,
        )
    )
    db.commit()
    return token


def build_deep_link(token: str) -> str:
    """https://t.me/<bot>?start=<token>

    Requires the bot username to be cached (via ``set_bot_username``).
    Callers must populate the cache first — using a wrong fallback would
    produce QR codes / deep links that resolve to a nonexistent bot.
    """
    if not _BOT_USERNAME:
        raise RuntimeError(
            "Telegram bot username is not cached yet. Call get_me() first."
        )
    return f"https://t.me/{_BOT_USERNAME}?start={token}"


def build_qr_data_url(deep_link: str) -> str:
    """PNG data URL of a QR code encoding the deep link."""
    import qrcode  # local import keeps it out of cold-start path

    img = qrcode.make(deep_link)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


# ---------------------------------------------------------------------------
# Inbound webhook handlers
# ---------------------------------------------------------------------------


WELCOME_TEMPLATE = (
    "✅ Connected to <b>Postory</b>{name}.\n\n"
    "You'll receive your in-app notifications here.\n"
    "Send /stop or block this chat any time to disconnect."
)
STARTED_NO_TOKEN = (
    "👋 Hi! To connect your Telegram, open <b>Postory</b> → Settings → "
    "Notifications and tap <b>Connect</b>."
)
INVALID_TOKEN = (
    "❌ This connection link is invalid or has expired.\n\n"
    "Open Postory → Settings → Notifications and tap <b>Connect</b> to generate a "
    "fresh one."
)
GOODBYE = (
    "👋 You've been disconnected from <b>Postory</b>.\n\n"
    "Reconnect any time from Settings → Notifications."
)
STOP_COMMAND_REPLY = (
    "✅ Disconnected. You won't receive Postory notifications here anymore.\n\n"
    "Reconnect from Postory → Settings → Notifications."
)


async def handle_start_update(db: Session, update: tg.StartUpdate) -> None:
    """Process `/start <token>` (or `/start` with no payload).

    Always fire-and-forget — Telegram retries failed webhook calls, but we
    don't want a flaky reply to keep them retrying. Errors are logged and
    swallowed.
    """
    try:
        chat_id = update.chat_id
        from_user = update.from_user
        token = update.token

        if not token:
            # /stop is also a common command to disconnect
            await tg.send_message_async(chat_id, STARTED_NO_TOKEN)
            return

        now = datetime.now(timezone.utc)
        # Atomically claim the token in a single UPDATE — this closes the
        # TOCTOU race where two concurrent /start deliveries (e.g. a leaked
        # deep link being raced) could both pass an "unused" check and end
        # up with the attacker's chat_id bound to the victim's user_id.
        claim = db.execute(
            sa_update(TelegramLinkToken)
            .where(
                TelegramLinkToken.token == token,
                TelegramLinkToken.used_at.is_(None),
                TelegramLinkToken.expires_at >= now,
            )
            .values(used_at=now)
            .returning(TelegramLinkToken.user_id)
        )
        claimed_user_id = claim.scalar_one_or_none()
        if claimed_user_id is None:
            # Invalid, expired, or already used — same opaque error to avoid
            # leaking which state the token is in.
            db.commit()
            await tg.send_message_async(chat_id, INVALID_TOKEN)
            return

        # Multiple Postory accounts may share a Telegram chat, so we no longer
        # reject when ``chat_id`` is already claimed by another user. Each user
        # gets at most one row (``user_id`` is unique), updated in place below.

        # Replace any existing connection for this user.
        conn = (
            db.query(TelegramConnection)
            .filter(TelegramConnection.user_id == claimed_user_id)
            .first()
        )
        if conn is None:
            conn = TelegramConnection(
                user_id=claimed_user_id,
                chat_id=chat_id,
                tg_user_id=from_user.id,
                tg_username=from_user.username,
                tg_first_name=from_user.first_name,
                is_active=True,
            )
            db.add(conn)
            old_chat = None
            was_active_before = False
            is_new_connection = True
        else:
            old_chat = conn.chat_id
            was_active_before = bool(conn.is_active)
            is_new_connection = False
            conn.chat_id = chat_id
            conn.tg_user_id = from_user.id
            conn.tg_username = from_user.username
            conn.tg_first_name = from_user.first_name
            conn.is_active = True
            conn.disconnected_at = None
            conn.last_error = None

        db.commit()

        # Track the successful bind. "reconnected" = same user re-binding after
        # a previous disconnect/block; chat_changed = bind moved to a new chat.
        analytics_capture(
            distinct_id=claimed_user_id,
            event="telegram_connected",
            properties={
                "is_new_connection": is_new_connection,
                "reconnected": not is_new_connection and not was_active_before,
                "chat_changed": bool(old_chat and old_chat != chat_id),
                "has_tg_username": bool(from_user.username),
            },
        )

        if old_chat and old_chat != chat_id:
            # Best-effort notice to the previous chat that this account moved.
            # If the old chat still hosts other Postory accounts, keep the
            # wording scoped to "this account" so it's not misleading.
            old_chat_still_used = (
                db.query(TelegramConnection)
                .filter(
                    TelegramConnection.chat_id == old_chat,
                    TelegramConnection.is_active.is_(True),
                )
                .first()
                is not None
            )
            if old_chat_still_used:
                notice = (
                    "ℹ️ One of the Postory accounts that used this chat moved "
                    "to a different Telegram chat. Other accounts here are "
                    "unaffected."
                )
            else:
                notice = (
                    "ℹ️ This chat has been replaced by a new Telegram connection."
                )
            await tg.send_message_async(old_chat, notice)

        greeting_name = (
            f", {tg.html_escape(from_user.first_name)}"
            if from_user.first_name
            else ""
        )
        await tg.send_message_async(
            chat_id, WELCOME_TEMPLATE.format(name=greeting_name)
        )
    except Exception:
        logger.error("handle_start_update failed", exc_info=True)


def handle_my_chat_member(db: Session, update: tg.MyChatMemberUpdate) -> None:
    """Flip is_active=False on every connection sharing this chat.

    Block / kicked / left is a chat-level signal from Telegram — there's no
    way to scope it to a single Postory account. So we deactivate all of them
    and let the users reconnect from the web UI if they want to keep getting
    messages here.
    """
    try:
        if update.new_status not in {"kicked", "left"}:
            # "member" means re-engaged — but they'll re-bind via /start anyway.
            return
        now = datetime.now(timezone.utc)
        deactivated = (
            db.query(TelegramConnection)
            .filter(
                TelegramConnection.chat_id == update.chat_id,
                TelegramConnection.is_active.is_(True),
            )
            .update(
                {"is_active": False, "disconnected_at": now},
                synchronize_session=False,
            )
        )
        if deactivated:
            db.commit()
            logger.info(
                "Telegram connections deactivated via my_chat_member "
                "(chat_id=%s status=%s count=%s)",
                update.chat_id,
                update.new_status,
                deactivated,
            )
    except Exception:
        logger.error("handle_my_chat_member failed", exc_info=True)


async def handle_stop_command(db: Session, chat_id: int) -> None:
    """User sent /stop in the bot chat — disconnect every account on this chat."""
    now = datetime.now(timezone.utc)
    (
        db.query(TelegramConnection)
        .filter(
            TelegramConnection.chat_id == chat_id,
            TelegramConnection.is_active.is_(True),
        )
        .update(
            {"is_active": False, "disconnected_at": now},
            synchronize_session=False,
        )
    )
    db.commit()
    await tg.send_message_async(chat_id, STOP_COMMAND_REPLY)


async def disconnect(
    db: Session, user_id: UUID, *, send_goodbye: bool = True
) -> bool:
    """User-initiated disconnect from the web UI. Returns True if a connection was active."""
    conn = (
        db.query(TelegramConnection)
        .filter(TelegramConnection.user_id == user_id)
        .first()
    )
    if conn is None or not conn.is_active:
        return False

    chat_id = conn.chat_id
    conn.is_active = False
    conn.disconnected_at = datetime.now(timezone.utc)
    db.commit()

    if send_goodbye:
        # Best-effort — swallow blocked/403 since the user may have blocked us.
        try:
            await tg.send_message_async(chat_id, GOODBYE)
        except Exception:
            pass

    return True


# ---------------------------------------------------------------------------
# Status / queries
# ---------------------------------------------------------------------------


def get_active_connection(db: Session, user_id: UUID) -> Optional[TelegramConnection]:
    return (
        db.query(TelegramConnection)
        .filter(
            TelegramConnection.user_id == user_id,
            TelegramConnection.is_active.is_(True),
        )
        .first()
    )
