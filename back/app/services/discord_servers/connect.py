"""Connecting a Discord server, and the channels its posts can go to.

The user adds Postory's bot to a server they manage through Discord's own
consent screen (OAuth2 authorization code with the ``bot`` scope: Discord offers
only servers where they hold Manage Server). The token answer names the server
(``guild``): that, never the redirect's ``guild_id``, is what is connected. The
user's own token is dropped: the bot does all the work.

One ``social_connections`` row per server (``platform_user_id``: its id). The
channel is each post's own setting (``DiscordSettings.channel_id``): its choices
are the text and announcement channels the bot may post in.
"""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlencode

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services import oauth_attempts
from app.services.cloud_accounts import on_cloud
from app.services.cloud_link import choices as cloud_choices
from app.services.coded_http_error import CodedHTTPException
from app.services.discord_servers import api
from app.services.oauth_state import consume_state, issue_state

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
#: ``identify`` is the least scope that makes Discord answer a bot install with a code.
SCOPES = ("bot", "identify")
STATE_PREFIX = "discord:state:"

ADMINISTRATOR = 1 << 3
VIEW_CHANNEL = 1 << 10
SEND_MESSAGES = 1 << 11
EMBED_LINKS = 1 << 14
ATTACH_FILES = 1 << 15
READ_MESSAGE_HISTORY = 1 << 16  # a reply (a thread's later part) needs it
PERMISSIONS = VIEW_CHANNEL | SEND_MESSAGES | EMBED_LINKS | ATTACH_FILES | READ_MESSAGE_HISTORY
#: What a channel must allow the bot to be offered.
NEEDED = VIEW_CHANNEL | SEND_MESSAGES

TEXT, CATEGORY, ANNOUNCEMENT = 0, 4, 5
POSTABLE = (TEXT, ANNOUNCEMENT)


def require_configured() -> None:
    if not api.configured():
        raise CodedHTTPException(503, detail="Discord connection is unavailable.", code="discord_not_configured")


def unavailable() -> CodedHTTPException:
    return CodedHTTPException(502, detail="Discord could not be reached. Try again.", code="discord_unavailable")


def bot_removed() -> CodedHTTPException:
    return CodedHTTPException(401, detail="Postory's bot is no longer on this Discord server. Reconnect Discord.",
                              code="discord_bot_removed")


def auth_url(user_id) -> dict:
    require_configured()
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state(STATE_PREFIX, user_id, attempt)
    query = urlencode({
        "client_id": settings.discord_client_id, "redirect_uri": settings.discord_redirect_uri,
        "response_type": "code", "scope": " ".join(SCOPES), "permissions": str(PERMISSIONS), "state": state,
    })
    oauth_attempts.capture_started(attempt, platform="discord", distinct_id=user_id)
    return {"auth_url": f"{AUTHORIZE_URL}?{query}", "state": state}


def icon_url(guild: dict) -> str | None:
    return f"https://cdn.discordapp.com/icons/{guild['id']}/{guild['icon']}.png?size=256" if guild.get("icon") else None


async def _exchange(code: str) -> dict:
    """The server the code's consent added the bot to."""
    try:
        async with httpx.AsyncClient(timeout=api.READ_TIMEOUT, transport=api.transport()) as client:
            reply = api.reply_of(await client.post(
                f"{api.BASE}/oauth2/token", headers={"User-Agent": api.USER_AGENT},
                auth=(settings.discord_client_id, settings.discord_client_secret),
                data={"grant_type": "authorization_code", "code": code, "redirect_uri": settings.discord_redirect_uri},
            ))
    except httpx.HTTPError:
        raise unavailable() from None
    if reply.status >= 500 or reply.status == 429:
        raise unavailable()
    guild = reply.body.get("guild") if reply.ok and isinstance(reply.body, dict) else None
    if not isinstance(guild, dict) or not guild.get("id"):
        logger.warning("Discord code exchange gave no server: HTTP %s", reply.status)
        raise CodedHTTPException(400, detail="Connect Discord again.", code="discord_exchange_failed")
    return guild


async def read_guild(guild_id: str) -> api.Reply:
    return await api.call("GET", f"/guilds/{guild_id}", params={"with_counts": "true"})


async def connect(db: Session, user_id, state: str, code: str) -> SocialConnection:
    from app.services.connectors.meta_connect import upsert_connection

    require_configured()
    consume_state(STATE_PREFIX, user_id, state)
    db.commit()
    guild = await _exchange(code)
    try:
        seen = await read_guild(guild["id"])
    except api.Unreachable:
        raise unavailable() from None
    if not seen.ok:
        logger.warning("Discord server unreadable after connect: HTTP %s code %s", seen.status, seen.code)
        raise unavailable()
    guild = seen.body
    connection = upsert_connection(
        db, user_id, "discord", platform_user_id=str(guild["id"]), username=None,
        display_name=guild.get("name"), avatar_url=icon_url(guild),
        followers_count=guild.get("approximate_member_count"),
        # No token of the user's: the row names the bot that works for it, so it reads as connected.
        access_token=f"bot:{settings.discord_client_id}", refresh_token=None, expires_in=None, granted=list(SCOPES), auth_meta={},
    )
    oauth_attempts.mark_exchanged()
    return connection


def mark_removed(db: Session, connection: SocialConnection) -> None:
    """The bot left the server: revoked, so Channels and the reconnect alert say so."""
    if connection.token_status != "revoked":
        connection.token_status = "revoked"
        db.commit()
        logger.warning("Discord connection %s: the bot is no longer on its server", connection.id)


async def still_on_server(db: Session, connection: SocialConnection) -> bool:
    """False (and the row revoked) once the bot is out of the server; an unclear answer is True."""
    try:
        reply = await read_guild(connection.platform_user_id)
    except api.Unreachable:
        return True
    if reply.status in (403, 404):
        mark_removed(db, connection)
        return False
    return True


def channel_permissions(guild_id: str, roles: list[dict], member: dict, channel: dict) -> int:
    """The bot's permissions in ``channel`` (docs: topics/permissions → Permission Overwrites)."""
    held = {guild_id, *(str(r) for r in member.get("roles") or [])}
    base = 0
    for role in roles:
        if str(role["id"]) in held:
            base |= int(role["permissions"])
    if base & ADMINISTRATOR:
        return ~0
    rules = {str(o["id"]): (int(o["allow"]), int(o["deny"])) for o in channel.get("permission_overwrites") or []}

    def apply(value: int, ids) -> int:
        allow = deny = 0
        for key in ids:
            a, d = rules.get(key, (0, 0))
            allow, deny = allow | a, deny | d
        return (value & ~deny) | allow

    for ids in ({guild_id}, held - {guild_id}, {str(member["user"]["id"])}):
        base = apply(base, ids)
    return base


async def list_channels(db: Session, connection: SocialConnection) -> list[dict]:
    """The server's channels the bot may post in, in Discord's own order, as choices."""
    if on_cloud(connection):
        return await asyncio.to_thread(cloud_choices.read, connection, "channel_id")
    require_configured()
    guild_id = str(connection.platform_user_id)
    if connection.token_status not in (None, "valid"):
        raise bot_removed()
    db.commit()  # no transaction stays open across the calls
    try:
        channels, roles, member = await asyncio.gather(
            api.call("GET", f"/guilds/{guild_id}/channels"),
            api.call("GET", f"/guilds/{guild_id}/roles"),
            api.call("GET", f"/guilds/{guild_id}/members/{settings.discord_client_id}"),
        )
    except api.Unreachable:
        raise unavailable() from None
    for reply in (channels, roles, member):
        if reply.ok:
            continue
        if reply.status in (403, 404) and not await still_on_server(db, connection):
            raise bot_removed()
        logger.warning("Discord channel list refused: HTTP %s code %s", reply.status, reply.code)
        raise unavailable()
    groups = {str(c["id"]): c for c in channels.body if c.get("type") == CATEGORY}

    def place(channel: dict) -> tuple:
        group = groups.get(str(channel.get("parent_id")))
        return (group.get("position", 0) if group else -1, channel.get("position", 0), int(channel["id"]))

    return [
        {"value": str(c["id"]), "label": f"#{c['name']}",
         "detail": (groups.get(str(c.get("parent_id"))) or {}).get("name")}
        for c in sorted((c for c in channels.body if c.get("type") in POSTABLE), key=place)
        if channel_permissions(guild_id, roles.body, member.body, c) & NEEDED == NEEDED
    ]


def leave_if_last(guild_id: str | None, timeout: float) -> None:
    """On disconnect: the bot leaves the server once no Postory row names it."""
    from app.database import SessionLocal
    from app.services.connector_revoke import raise_if_transient

    if not guild_id or not api.configured():
        return
    with SessionLocal() as db:
        if db.query(SocialConnection.id).filter(
            SocialConnection.platform == "discord", SocialConnection.platform_user_id == guild_id,
        ).first() is not None:
            return
    response = httpx.delete(f"{api.BASE}/users/@me/guilds/{guild_id}", headers=api.bot_headers(), timeout=timeout)
    raise_if_transient(response)
    if response.status_code not in (204, 403, 404):  # 403/404: the bot is already out
        logger.warning("Discord leave answered %s", response.status_code)
