"""Connecting a Telegram channel or group, and the webhook's chat updates.

The user adds Postory's bot to the chat as an admin, through Telegram's own
deep links (core.telegram.org/api/links, "Group/channel bot links"), and a
short-lived connect token (``start``) ties what Telegram reports back to them.
Both kinds start in the bot's private chat (``?start=<token>``): the bot learns
who is connecting (the *starter*), names the Postory account the chat will go
to, and answers with the button that opens Telegram's chat picker:

* **A channel** (``?startchannel&admin=post_messages+edit_messages+delete_messages``).
  The ``my_chat_member`` update that makes the bot an admin names who did it
  (``from``) — that id finds the token. A bot already in the channel gets no
  such update: forwarding any post of the channel to the bot connects it too.
* **A group** (``?startgroup=<token>&admin=…``): adding the bot posts
  ``/start@bot <token>`` in the group, which names the chat and the token; the
  connector is the starter. The bot deletes it.

Either way the bot must be able to post (``api.can_post``) and the Telegram
user who connects must be the chat's admin. **Telegram alone never connects
a chat** (the token is a link anyone can be handed): once the checks pass the
connect waits (``confirm``) and the bot sends the connector, in their private
chat, a one-time code naming the Postory account; only the web session of the
token's own user, typing that code (``confirm``), connects it. Whoever issued a
token and passed it to another chat's admin never sees the code.

The chat is one ``social_connections`` row (``platform_user_id`` its id;
``connected_by`` the connector's Telegram id). The token's state lives in Redis
(``waiting`` → ``started`` → ``confirm`` → ``connected`` / ``failed`` with a
code) and the web polls it (``GET /api/accounts/telegram/connect/{token}``).

Later ``my_chat_member`` updates keep the row honest: the bot removed or
stripped of its right to post marks it revoked (the reconnect alert), given
it back marks it valid again; the chat's title, @username and photo follow.
A row whose connector is no longer the chat's admin (``holder_is_admin``) is
revoked at its next publish, edit or delete, never made valid again by the
bot's return, and gives way to a current admin's connect.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.telegram_channels import api

logger = logging.getLogger(__name__)

TOKEN_TTL = timedelta(minutes=15)
_TOKEN_KEY = "tgch:connect:"
_USER_KEY = "tgch:tguser:"
_TRIES_KEY = "tgch:tries:"
_HOLDER_KEY = "tgch:holder:"
#: Wrong codes a connect takes before it fails (``CONFIRM_FAILED``).
CONFIRM_TRIES = 5
#: How long a holder found still the chat's admin is not asked again.
HOLDER_CHECK_TTL = timedelta(minutes=10)
KINDS = ("channel", "group")
#: The rights Telegram's picker asks the user to give the bot.
CHANNEL_RIGHTS = "post_messages+edit_messages+delete_messages"
GROUP_RIGHTS = "delete_messages"  # its connect command deleted; posts show from the bot

# Failure codes the web words (``connectors.drawer.telegram.error.*``).
BOT_CANNOT_POST = "bot_cannot_post"
NOT_CHAT_ADMIN = "not_chat_admin"
ACCOUNT_TAKEN = "account_taken"
ACCOUNT_LIMIT = "account_limit"
SUBSCRIPTION_REQUIRED = "subscription_required"
CONNECT_FAILED = "connect_failed"
#: A group's connect command came before anyone pressed Start in the bot.
NOT_STARTED = "bot_not_started"
#: Too many wrong codes typed in Postory.
CONFIRM_FAILED = "confirm_failed"

# Why a connected chat's row went revoked (``platform_auth_meta.lost_reason``,
# the Channels card words it): the bot left or was removed, it is still there
# without the right to post, or the Telegram user who connected the chat is no
# longer its admin.
BOT_REMOVED = "bot_removed"
LOST_BOT_CANNOT_POST = "bot_cannot_post"
CONNECTOR_NOT_ADMIN = "connector_not_admin"
LOST_REASONS = (BOT_REMOVED, LOST_BOT_CANNOT_POST, CONNECTOR_NOT_ADMIN)

#: The pause before the one retry of ``getChat`` on connect (a chat the bot has
#: just joined may not answer at once).
GET_CHAT_RETRY_DELAY = 1.5


class ChatUnreadable(Exception):
    """``getChat`` gave no chat with a title, twice: the connect fails
    (``connect_failed``) rather than store a row named by its id."""

#: What the bot says in Telegram (plain text, no parse mode). ``{account}``:
#: the Postory account the chat goes to, its email masked.
SAY_FOR_ACCOUNT = "This connects a chat to the Postory account {account}. Not your account? Stop here."
SAY_PICK_CHANNEL = (
    SAY_FOR_ACCOUNT + "\n\nTap the button, pick your channel and keep the rights Telegram suggests. "
    "Already added the bot? Forward any post from the channel here."
)
SAY_PICK_GROUP = SAY_FOR_ACCOUNT + "\n\nTap the button, pick your group and keep the rights Telegram suggests."
SAY_CONFIRM = (
    "Your code: {code}\n\nType it in Postory to connect {title} to the Postory account {account}. "
    "Anyone with this code can post in {title}: never share it. Didn't start this in Postory yourself? Ignore it."
)
SAY_CONNECTED = "Connected {title} to the Postory account {account}. Go back to Postory to post there."
SAY_FAILED = {
    BOT_CANNOT_POST: "The bot can't post there yet. Make it an admin allowed to post messages, then try again.",
    NOT_CHAT_ADMIN: "Only an admin of the chat can connect it to Postory.",
    ACCOUNT_TAKEN: "This chat is already connected to another Postory account.",
    ACCOUNT_LIMIT: "You have no free channel left. Disconnect one, or get more room in Postory, then try again.",
    SUBSCRIPTION_REQUIRED: "Connecting a channel needs a Postory plan.",
    CONNECT_FAILED: "Postory could not connect this chat. Try again from Postory.",
    CONFIRM_FAILED: "Too many wrong codes were typed in Postory. Start again from Postory.",
}


# --------------------------------------------------------------------------- #
# The connect token
# --------------------------------------------------------------------------- #


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _ttl() -> int:
    return int(TOKEN_TTL.total_seconds())


def load(token: str | None) -> dict | None:
    if not token:
        return None
    try:
        raw = _redis().get(_TOKEN_KEY + token)
    except Exception:
        logger.error("Telegram connect token unreadable", exc_info=True)
        return None
    return json.loads(raw) if raw else None


def _save(token: str, state: dict) -> None:
    _redis().set(_TOKEN_KEY + token, json.dumps(state), ex=_ttl())


def issue(user_id: UUID, kind: str, entry_point: str | None = None) -> str:
    token = secrets.token_urlsafe(16)
    _save(token, {"user_id": str(user_id), "kind": kind, "state": "waiting", "entry_point": entry_point})
    return token


def links(bot_username: str, token: str, kind: str) -> dict[str, str]:
    """The deep links of one connect: the bot's chat (the first step of both
    kinds) and Telegram's own chat picker that adds the bot as an admin."""
    start = f"https://t.me/{bot_username}?start={token}"
    if kind == "channel":
        return {"start_link": start, "add_link": f"https://t.me/{bot_username}?startchannel&admin={CHANNEL_RIGHTS}"}
    return {"start_link": start, "add_link": f"https://t.me/{bot_username}?startgroup={token}&admin={GROUP_RIGHTS}"}


def status_of(token: str, user_id: UUID) -> dict | None:
    """The token's state for its own user, or None (unknown, expired or another's)."""
    state = load(token)
    if state is None or state.get("user_id") != str(user_id):
        return None
    return state


def _digest(token: str, code: str) -> str:
    return hashlib.sha256(f"{token}:{code}".encode()).hexdigest()


def _person(user: dict | None) -> dict:
    """Who acted in Telegram, as the web shows them: name and @username."""
    user = user if isinstance(user, dict) else {}
    name = " ".join(p for p in (user.get("first_name"), user.get("last_name")) if isinstance(p, str) and p).strip()
    username = user.get("username") if isinstance(user.get("username"), str) else None
    return {"name": name[:128] or None, "username": username}


def _account(db: Session, state: dict) -> str:
    """The token's Postory account as the bot names it: its email, masked."""
    from app.models.user import User
    from app.services.social_account_ownership import mask_email

    user = db.get(User, UUID(state["user_id"]))
    return (mask_email(user.email) if user is not None else None) or "unknown"


def _finish(token: str, record: dict, /, **values) -> None:
    """Write ``values`` into the connect's record (``state=`` among them)."""
    record.update(values)
    try:
        _save(token, record)
    except Exception:
        logger.error("Telegram connect state not written", exc_info=True)


# --------------------------------------------------------------------------- #
# The connection row
# --------------------------------------------------------------------------- #


async def _avatar(user_id: str, chat_id: int, chat: dict) -> tuple[str | None, str | None]:
    """The chat's photo copied to Postory's public media (its Telegram URL
    carries the bot token): (public URL, R2 key), or (None, None)."""
    from app.config import settings
    from app.services.r2_storage import upload_bytes

    file_id = _photo(chat).get("big_file_id") or _photo(chat).get("small_file_id")
    if not file_id or not settings.r2_public_url:
        return None, None
    data = await api.download_file(file_id)
    if not data:
        return None, None
    key = f"{user_id}/channel-avatars/telegram-{abs(chat_id)}-{secrets.token_hex(4)}.jpg"
    try:
        upload_bytes(key, data, "image/jpeg")
    except Exception:
        logger.error("Telegram chat photo not stored", exc_info=True)
        return None, None
    return f"{settings.r2_public_url.rstrip('/')}/{key}", key


def _photo(chat: dict) -> dict:
    photo = chat.get("photo")
    return photo if isinstance(photo, dict) else {}


def _drop_avatar(key: str | None) -> None:
    if key:
        from app.services.r2_storage import delete_object

        delete_object(key)


def meta(connection: Any) -> dict:
    raw = getattr(connection, "platform_auth_meta", None)
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def mark_lost(connection: SocialConnection, reason: str) -> None:
    """The row can no longer post: revoked, with why (``lost_reason``).
    The caller commits."""
    connection.token_status = "revoked"
    connection.platform_auth_meta = json.dumps({**meta(connection), "lost_reason": reason})
    try:
        _redis().delete(f"{_HOLDER_KEY}{connection.id}")
    except Exception:
        logger.warning("Telegram holder check cache not cleared")


def lost_reason(connection: Any) -> str | None:
    """Why a Telegram row cannot post (one of ``LOST_REASONS``), None while it
    can or on any other network. The platform and status are read first, so no
    other row loads its deferred ``platform_auth_meta``."""
    if getattr(connection, "platform", None) != "telegram" or getattr(connection, "token_status", None) == "valid":
        return None
    reason = meta(connection).get("lost_reason")
    return reason if reason in LOST_REASONS else BOT_REMOVED


async def holder_is_admin(connection: Any, *, cached: bool = True) -> bool | None:
    """Whether the Telegram user who connected the row (``connected_by``) is
    still the chat's creator or administrator: True, False, or None when
    Telegram cannot tell now (unreachable, the chat or bot gone — the call
    that follows says so itself) or the row names no one. A True is trusted for
    ``HOLDER_CHECK_TTL`` (``cached``), so a thread's parts ask once."""
    holder = meta(connection).get("connected_by")
    if not isinstance(holder, int) or not connection.platform_user_id:
        return None
    key = f"{_HOLDER_KEY}{connection.id}"
    if cached:
        try:
            if _redis().get(key):
                return True
        except Exception:
            logger.warning("Telegram holder check cache unreadable")
    try:
        reply = await api.get_chat_member(int(connection.platform_user_id), holder)
    except api.Unreachable:
        return None
    if not reply.ok:
        return None
    if not api.is_admin(reply.result):
        return False
    try:
        _redis().set(key, "1", ex=int(HOLDER_CHECK_TTL.total_seconds()))
    except Exception:
        logger.warning("Telegram holder check cache not written")
    return True


async def _clear_stale_holders(db: Session, chat_id: int, user_id: UUID) -> None:
    """Another account's row of this chat whose connector is no longer the
    chat's admin gives way to this connect: disconnected (``disconnect_connection``,
    the bot kept in the chat — this connect is about to name it)."""
    from app.services.connectors.lifecycle import disconnect_connection

    rows = (
        db.query(SocialConnection)
        .filter(SocialConnection.platform == "telegram", SocialConnection.platform_user_id == str(chat_id),
                SocialConnection.user_id != user_id)
        .all()
    )
    for row in rows:
        if await holder_is_admin(row, cached=False) is not False:
            continue
        avatar_key = meta(row).get("avatar_key")
        logger.warning("Telegram connection %s: its connector is no longer the chat's admin; "
                       "disconnected for a current admin's connect", row.id)
        await disconnect_connection(db, row.user_id, row.id, None, revoke=False)
        _drop_avatar(avatar_key)


async def _read_chat(chat_id: int, *, retry: bool = True) -> dict:
    """``getChat``'s chat, or ``ChatUnreadable``: no answer, a refusal or a chat
    with no title — tried once more after ``GET_CHAT_RETRY_DELAY`` (``retry``)."""
    for attempt in range(2 if retry else 1):
        if attempt:
            await asyncio.sleep(GET_CHAT_RETRY_DELAY)
        try:
            reply = await api.get_chat(chat_id)
        except api.Unreachable:
            continue
        if reply.ok and isinstance(reply.result, dict) and reply.result.get("title"):
            return reply.result
    raise ChatUnreadable(f"getChat gave no chat for {chat_id}")


async def _connect_chat(db: Session, state: dict, chat_id: int, connector_tg_id: int) -> SocialConnection:
    """Upsert the row for ``chat_id``: its title, @username, photo and member
    count; the stored credential is which bot holds the rights (``bot:<id>``).
    An unreadable chat raises ``ChatUnreadable`` before anything is written; a
    stale holder's row of another account gives way first."""
    from app.services.connectors.meta_connect import upsert_connection
    from app.services.x_data.metric_days import record_followers

    chat = await _read_chat(chat_id)
    count = await api.member_count(chat_id)
    user_id = state["user_id"]
    await _clear_stale_holders(db, chat_id, UUID(user_id))
    avatar_url, avatar_key = await _avatar(user_id, chat_id, chat)
    previous = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == UUID(user_id), SocialConnection.platform == "telegram",
                SocialConnection.platform_user_id == str(chat_id))
        .first()
    )
    old_avatar = meta(previous).get("avatar_key") if previous is not None else None
    title = chat["title"]
    try:
        connection = upsert_connection(
            db, UUID(user_id), "telegram", platform_user_id=str(chat_id), username=chat.get("username"),
            display_name=title, avatar_url=avatar_url, followers_count=count,
            access_token=f"bot:{api.bot_id()}", refresh_token=None, expires_in=None,
            granted=CHANNEL_RIGHTS.split("+") if chat.get("type") == "channel" else ["send_messages"],
            auth_meta={"chat_type": chat.get("type"), "bot_id": api.bot_id(), "connected_by": connector_tg_id,
                       "avatar_key": avatar_key, "photo_id": _photo(chat).get("big_file_unique_id")},
        )
    except Exception:
        _drop_avatar(avatar_key)
        raise
    if old_avatar and old_avatar != avatar_key:
        _drop_avatar(old_avatar)
    connection.bio = chat.get("description") or None
    if count is not None:
        record_followers(connection, count, datetime.now(timezone.utc))
    connection.profile_refreshed_at = datetime.now(timezone.utc)
    db.commit()
    return connection


def _failure_code(exc: Exception) -> str:
    from app.services.access import SubscriptionRequired
    from app.services.plan_limits._core import LimitExceeded

    if isinstance(exc, LimitExceeded):
        return ACCOUNT_LIMIT
    if isinstance(exc, SubscriptionRequired):
        return SUBSCRIPTION_REQUIRED
    if isinstance(exc, HTTPException) and exc.status_code == 409:
        return ACCOUNT_TAKEN
    return CONNECT_FAILED


async def _say(chat_id: int | None, text: str, **extra) -> None:
    """A note from the bot; a user who never opened the bot (403) is skipped."""
    if not chat_id:
        return
    try:
        await api.send_text(chat_id, text, **extra)
    except api.Unreachable:
        logger.info("Telegram note not sent: unreachable")


async def _complete(db: Session, token: str, state: dict, chat_id: int, connector_tg_id: int,
                    bot_member: dict | None, chat_type: str | None, person: dict | None, *,
                    known_admin: bool = False) -> None:
    """Telegram's half: check the rights and read the chat, then hold the
    connect for the web's confirm (``confirm``) and send the connector — in the
    bot's private chat — the code that confirms it, naming the account.
    ``known_admin``: the update itself proves the connector is the chat's admin.
    ``person``: the connector's Telegram ``User``, shown to the web."""
    code = None
    chat: dict | None = None
    if not api.can_post(bot_member, chat_type):
        code = BOT_CANNOT_POST
    elif not known_admin:
        try:
            member = await api.get_chat_member(chat_id, connector_tg_id)
            if not (member.ok and api.is_admin(member.result)):
                code = NOT_CHAT_ADMIN
        except api.Unreachable:
            code = CONNECT_FAILED
    if code is None:
        try:
            chat = await _read_chat(chat_id)
        except ChatUnreadable:
            logger.warning("Telegram chat connect failed: the chat was not readable")
            code = CONNECT_FAILED
    if code is not None or chat is None:
        _finish(token, state, state="failed", code=code or CONNECT_FAILED)
        await _say(connector_tg_id, SAY_FAILED[code or CONNECT_FAILED])
        return
    pin = f"{secrets.randbelow(10 ** 6):06d}"
    _finish(token, state, state="confirm", confirm_hash=_digest(token, pin),
            chat={"id": chat_id, "type": chat.get("type"), "title": chat["title"], "username": chat.get("username")},
            connector={"id": connector_tg_id, **_person(person)})
    await _say(connector_tg_id, SAY_CONFIRM.format(code=pin, title=chat["title"], account=_account(db, state)))


class WrongCode(Exception):
    """The code typed in Postory is not the one the bot sent; ``left`` tries remain."""

    def __init__(self, left: int) -> None:
        super().__init__("wrong Telegram connect code")
        self.left = left


class NotPending(Exception):
    """The connect waits for no code (not yet, or already settled)."""


def _try_count(token: str) -> int:
    """One more try at the token's code, counted atomically (parallel guesses
    each count)."""
    key = _TRIES_KEY + token
    redis = _redis()
    tries = int(redis.incr(key))
    if tries == 1:
        redis.expire(key, _ttl())
    return tries


async def confirm(db: Session, token: str, user_id: UUID, code: str) -> dict | None:
    """The web's half: the token's own user types the code the bot sent the
    connector, and the held chat is connected to them. The token's state
    after it, or None (unknown, expired or another's). ``NotPending`` when it
    waits for no code; ``WrongCode`` for a wrong one — the ``CONFIRM_TRIES``th
    fails the connect."""
    from app.models.user import User
    from app.services.connector_events import capture_social_connected

    state = status_of(token, user_id)
    if state is None:
        return None
    if state.get("state") != "confirm" or not isinstance(state.get("chat"), dict):
        raise NotPending()
    connector_tg_id = int((state.get("connector") or {}).get("id") or 0)
    if not hmac.compare_digest(str(state.get("confirm_hash") or ""), _digest(token, (code or "").strip())):
        tries = _try_count(token)
        if tries >= CONFIRM_TRIES:
            _finish(token, state, state="failed", code=CONFIRM_FAILED)
            await _say(connector_tg_id, SAY_FAILED[CONFIRM_FAILED])
            return state
        raise WrongCode(CONFIRM_TRIES - tries)
    chat_id = int(state["chat"]["id"])
    try:
        connection = await _connect_chat(db, state, chat_id, connector_tg_id)
    except Exception as exc:
        db.rollback()
        failure = _failure_code(exc)
        if isinstance(exc, ChatUnreadable):
            logger.warning("Telegram chat connect failed: the chat was not readable")
        elif failure == CONNECT_FAILED:
            logger.error("Telegram chat connect failed", exc_info=True)
        _finish(token, state, state="failed", code=failure)
        await _say(connector_tg_id, SAY_FAILED[failure])
        return state
    _finish(token, state, state="connected", connection_id=str(connection.id))
    _forget_user(connector_tg_id)
    user = db.get(User, connection.user_id)
    if user is not None:
        capture_social_connected(db, user, connection, entry_point=state.get("entry_point"),
                                 attempt={"flow": "connect"})
    await _say(connector_tg_id, SAY_CONNECTED.format(title=connection.platform_display_name,
                                                     account=_account(db, state)))
    return state


def _closed(state: dict) -> bool:
    """A connect no Telegram update moves again: connected, or failed on its codes."""
    return state.get("state") == "connected" or (state.get("state") == "failed" and state.get("code") == CONFIRM_FAILED)


def _remember_user(tg_user_id: int, token: str) -> None:
    _redis().set(f"{_USER_KEY}{tg_user_id}", token, ex=_ttl())


def _forget_user(tg_user_id: int) -> None:
    try:
        _redis().delete(f"{_USER_KEY}{tg_user_id}")
    except Exception:
        logger.warning("Telegram connect user key not cleared")


def _token_of_user(tg_user_id: int | None) -> str | None:
    if not isinstance(tg_user_id, int):
        return None
    try:
        return _redis().get(f"{_USER_KEY}{tg_user_id}")
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# The webhook
# --------------------------------------------------------------------------- #


def _command(msg: dict) -> tuple[str, str] | None:
    from app.services.telegram import bot_command

    return bot_command(msg)


async def handle_update(db: Session, update: dict) -> bool:
    """Act on an update about a connected or connecting chat. True when it was
    this flow's (the notification link must not answer it too)."""
    try:
        if "my_chat_member" in update:
            await _on_member_change(db, update["my_chat_member"])
            return False  # the notification link reads it too (its own chats)
        msg = update.get("message")
        if not isinstance(msg, dict):
            return False
        if isinstance(msg.get("migrate_to_chat_id"), int):
            _follow_migration(db, (msg.get("chat") or {}).get("id"), msg["migrate_to_chat_id"])
            return True
        chat = msg.get("chat") or {}
        if chat.get("type") == "private":
            return await _on_private(db, msg)
        if chat.get("type") in ("group", "supergroup"):
            # A group is never the notification link's (its deep link opens a
            # private chat): no other handler answers a member's /start there.
            await _on_group_message(db, msg)
            return True
    except Exception:
        db.rollback()
        logger.error("Telegram chat update failed", exc_info=True)
    return False


async def _on_private(db: Session, msg: dict) -> bool:
    sender = (msg.get("from") or {}).get("id")
    command = _command(msg)
    if command and command[0] == "/start":
        token = command[1]
        state = load(token)
        if state is None or not isinstance(sender, int):
            return False  # the notification link's token, or none
        if _closed(state) or state.get("state") == "confirm":
            return True  # settled, or held for its code: a later Start changes nothing
        _finish(token, state, state="started", tg_user_id=sender, tg_user=_person(msg.get("from")))
        _remember_user(sender, token)
        from app.services import telegram_link

        bot = await telegram_link.resolve_bot_username(retries=0)
        link = links(bot or "", token, state["kind"])["add_link"]
        label = "Add to channel" if state["kind"] == "channel" else "Add to group"
        text = SAY_PICK_CHANNEL if state["kind"] == "channel" else SAY_PICK_GROUP
        await _say(msg["chat"]["id"], text.format(account=_account(db, state)),
                   reply_markup={"inline_keyboard": [[{"text": label, "url": link}]]})
        return True
    origin = msg.get("forward_origin") or {}
    if origin.get("type") == "channel":
        token = _token_of_user(sender)
        state = load(token)
        if state is None or state.get("kind") != "channel" or _closed(state):
            return False
        chat_id = (origin.get("chat") or {}).get("id")
        if not isinstance(chat_id, int):
            return False
        try:
            bot_member = await api.get_chat_member(chat_id, api.bot_id() or 0)
        except api.Unreachable:
            bot_member = None
        member = bot_member.result if bot_member is not None and bot_member.ok else None
        await _complete(db, token, state, chat_id, sender, member, "channel", msg.get("from"))
        return True
    return False


async def _on_group_message(db: Session, msg: dict) -> bool:
    """A group's ``/start@bot <token>``: it names the chat and the token. The
    connector is whoever pressed Start with the token in the bot (``tg_user_id``),
    never the message's sender: the code goes to them in private, and an
    anonymous admin's message names no one."""
    command = _command(msg)
    if not command or command[0] != "/start":
        return False
    token = command[1]
    state = load(token)
    if state is None or state.get("kind") != "group" or _closed(state):
        return False
    chat = msg["chat"]
    starter = state.get("tg_user_id")
    if not isinstance(starter, int):
        # No one opened the bot with this token: no private chat to send the code to.
        _finish(token, state, state="failed", code=NOT_STARTED)
    else:
        try:
            bot_member = await api.get_chat_member(chat["id"], api.bot_id() or 0)
        except api.Unreachable:
            bot_member = None
        member = bot_member.result if bot_member is not None and bot_member.ok else None
        await _complete(db, token, state, chat["id"], starter, member, chat.get("type"), state.get("tg_user"))
    try:
        await api.delete_messages(chat["id"], [msg["message_id"]])
    except api.Unreachable:
        pass
    return True


async def _on_member_change(db: Session, change: dict) -> None:
    """The bot's own membership changed in a chat: connect a channel the user
    is connecting, and keep every row of the chat honest."""
    chat = change.get("chat") or {}
    chat_id = chat.get("id")
    chat_type = chat.get("type")
    if not isinstance(chat_id, int) or chat_type not in ("channel", "group", "supergroup"):
        return
    member = change.get("new_chat_member") or {}
    usable = api.can_post(member, chat_type)
    rows = (
        db.query(SocialConnection)
        .filter(SocialConnection.platform == "telegram", SocialConnection.platform_user_id == str(chat_id))
        .all()
    )
    for row in rows:
        if chat.get("title"):  # the update's chat: its title, and @username only when it has one
            row.platform_display_name = chat["title"]
            row.platform_username = chat.get("username") or None
        if usable and row.token_status != "valid":
            # The bot's return revives only a row whose connector is still the chat's admin.
            if await holder_is_admin(row, cached=False) is False:
                if meta(row).get("lost_reason") != CONNECTOR_NOT_ADMIN:
                    mark_lost(row, CONNECTOR_NOT_ADMIN)
                continue
            row.token_status = "valid"
            row.token_refreshed_at = datetime.now(timezone.utc)  # a new alert episode next time
            row.platform_auth_meta = json.dumps({k: v for k, v in meta(row).items() if k != "lost_reason"})
        elif not usable and row.token_status == "valid":
            mark_lost(row, BOT_REMOVED if member.get("status") in ("left", "kicked") else LOST_BOT_CANNOT_POST)
            logger.warning("Telegram connection %s: the bot lost its chat (%s)", row.id, member.get("status"))
    if rows:
        db.commit()
    if rows and usable:
        await _refresh_photo(db, rows, chat_id)
    if chat_type != "channel":
        return
    adder = (change.get("from") or {}).get("id")
    token = _token_of_user(adder)
    state = load(token)
    if state is None or state.get("kind") != "channel" or _closed(state):
        return
    if member.get("status") in ("left", "kicked"):
        return
    # Only a channel's admin can make the bot one: ``from`` is.
    await _complete(db, token, state, chat_id, adder, member, chat_type, change.get("from"), known_admin=True)


async def _refresh_photo(db: Session, rows: list[SocialConnection], chat_id: int) -> None:
    """A chat still usable: copy its photo again when it changed since the row
    stored it (``photo_id``, Telegram's ``big_file_unique_id``). Best-effort."""
    try:
        chat = await _read_chat(chat_id, retry=False)
    except ChatUnreadable:
        return
    photo_id = _photo(chat).get("big_file_unique_id")
    for row in rows:
        data = meta(row)
        if data.get("photo_id") == photo_id:
            continue
        avatar_url, avatar_key = await _avatar(str(row.user_id), chat_id, chat) if photo_id else (None, None)
        if photo_id and not avatar_key:
            continue  # not copied: keep the old one, try on the next update
        _drop_avatar(data.get("avatar_key"))
        row.platform_avatar_url = avatar_url
        row.platform_auth_meta = json.dumps({**data, "avatar_key": avatar_key, "photo_id": photo_id})
    db.commit()


def _follow_migration(db: Session, old_id: Any, new_id: int) -> None:
    """A group that became a supergroup has a new id: its rows follow it."""
    if not isinstance(old_id, int):
        return
    moved = (
        db.query(SocialConnection)
        .filter(SocialConnection.platform == "telegram", SocialConnection.platform_user_id == str(old_id))
        .update({"platform_user_id": str(new_id)}, synchronize_session=False)
    )
    if moved:
        db.commit()
        logger.info("Telegram: %s connection(s) followed a group to its supergroup id", moved)


# --------------------------------------------------------------------------- #
# Disconnect
# --------------------------------------------------------------------------- #


def leave_if_last(platform_user_id: str | None, platform_auth_meta: str | None, timeout: float) -> None:
    """On disconnect: drop the chat's stored photo, and the bot leaves the chat
    once no Postory row names it. Best-effort (``connector_revoke``)."""
    import httpx

    from app.database import SessionLocal
    from app.services import telegram as tg

    data = meta(type("Row", (), {"platform_auth_meta": platform_auth_meta})())
    _drop_avatar(data.get("avatar_key"))
    if not platform_user_id or not api.configured():
        return
    with SessionLocal() as db:
        still = (
            db.query(SocialConnection.id)
            .filter(SocialConnection.platform == "telegram", SocialConnection.platform_user_id == platform_user_id)
            .first()
        )
    if still is not None:
        return
    with httpx.Client(timeout=timeout, transport=tg._transport()) as client:
        response = client.post(tg._api_url("leaveChat"), json={"chat_id": int(platform_user_id)})
    from app.services.connector_revoke import raise_if_transient

    raise_if_transient(response)  # 5xx / 429: the revoke task tries again
    if response.status_code not in (200, 400, 403):  # 400/403: the bot is already out
        logger.warning("Telegram leaveChat answered %s", response.status_code)
