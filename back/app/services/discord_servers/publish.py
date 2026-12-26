"""Publish one part to a Discord channel, edit it, delete it.

A part is one message: its text and up to 10 files. A thread's later part
replies to the part before (``message_reference``) in the same channel.

**The id Postory keeps** is ``<channel id>:<message id>``: an edit, a delete and
a reply all need the channel, which is the post's setting, not the account's.

**No duplicate on retry.** Every send carries a ``nonce`` made from the delivery
part with ``enforce_nonce``: Discord answers a repeat within a few minutes with
the message it already made. So a send whose answer was lost is asked once more
at once; still no answer and the part fails for good (check the channel), and
the memory in Redis keeps a later retry from sending it again. The memory also
holds when the earliest send still without an answer went out (``sending_at``),
written before the request, so a worker killed mid-send leaves it: a retry goes
under the nonce only while Discord still knows it, then the outcome is unknown.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import tempfile
import time
from collections.abc import Callable
from contextlib import ExitStack
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.coded_http_error import CodedHTTPException
from app.services.discord_servers import api, connect
from app.services.networks import deletion
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

MEMORY_PREFIX = "discord:send:"
#: A rate-limit wait sat out inline before the part goes back to the publisher's retry.
INLINE_WAIT_SECONDS = 15
#: How long after a send without an answer a repeat is still sent. Discord knows a nonce for "a few minutes";
#: the first retry after a soft time limit comes about 3 minutes after the send.
NONCE_SECONDS = 4 * 60
SUPPRESS_EMBEDS = 1 << 2
SUPPRESS_NOTIFICATIONS = 1 << 12


def parse_post_id(value: str | None) -> tuple[str, str] | None:
    """(channel id, message id), or None when ``value`` is not one of ours."""
    channel, _, message = (value or "").partition(":")
    return (channel, message) if channel.isdigit() and message.isdigit() else None


def message_link(guild_id: str, channel_id: str, message_id: str) -> str:
    return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"


def _error(status: int, detail: str, code: str, kind: str | None = None, **fields: Any) -> HTTPException:
    exc = CodedHTTPException(status, detail=detail, code=code, fields=fields)
    return with_failure_code(exc, kind) if kind else exc


def _removed() -> HTTPException:
    return with_failure_code(connect.bot_removed(), failure_codes.AUTH)


def _unreachable() -> HTTPException:
    return _error(502, "Discord could not be reached. Postory tries again.", "discord_unavailable")


def _unknown() -> HTTPException:
    return with_failure_code(CodedHTTPException(
        409,
        detail="Discord did not confirm whether the message went out. Check the channel before publishing it again.",
        code="discord_outcome_unknown",
    ), failure_codes.OUTCOME_UNCONFIRMED)


async def _refused(db: Session, connection: SocialConnection, reply: api.Reply, what: str) -> HTTPException:
    """Discord's refusal, terminal or retryable, by its status and code."""
    fields = {"provider_status": reply.status, "provider_code": reply.code}
    logger.warning("Discord refused %s: HTTP %s code %s", what, reply.status, reply.code)
    if reply.status == 429:
        return _error(503, "Discord asked Postory to slow down. Postory tries again shortly.",
                      "discord_rate_limited", **fields)
    if reply.status >= 500:
        return _error(502, "Discord could not take the message. Postory tries again.", "discord_unavailable", **fields)
    if reply.status in (403, 404):
        if not await connect.still_on_server(db, connection):
            return _removed()
        if reply.code == api.UNKNOWN_CHANNEL:
            return _error(422, "This Discord channel no longer exists. Choose another channel.",
                          "discord_channel_gone", failure_codes.CLIENT_ERROR, **fields)
        if reply.code == api.UNKNOWN_MESSAGE:
            return _error(422, "This message is no longer on Discord.", "discord_message_gone",
                          failure_codes.CLIENT_ERROR, **fields)
        return _error(422, "Postory's bot may not post in this Discord channel. Give it access to the channel or "
                           "choose another.", "discord_channel_forbidden", failure_codes.CLIENT_ERROR, **fields)
    if reply.status == 413 or reply.code == api.TOO_LARGE:
        return _error(422, "The files are larger than Discord takes in one message.", "discord_files_too_large",
                      failure_codes.CLIENT_ERROR, **fields)
    return _error(422, "Discord declined the message.", "discord_refused", failure_codes.CLIENT_ERROR, **fields)


def _connection(db: Session, user_id, connection_id) -> SocialConnection:
    connection = db.query(SocialConnection).filter(
        SocialConnection.id == connection_id, SocialConnection.user_id == user_id,
        SocialConnection.platform == "discord",
    ).first()
    if connection is None:
        raise HTTPException(404, detail="No Discord connection found. Connect the server first.")
    return connection


async def _require_own_channel(db: Session, connection: SocialConnection, channel_id: str) -> None:
    """The bot is on many users' servers: a post goes only to a channel of this row's own."""
    try:
        reply = await api.call("GET", f"/channels/{channel_id}")
    except api.Unreachable:
        raise _unreachable() from None
    if not reply.ok:
        raise await _refused(db, connection, reply, "the channel read")
    if str(reply.body.get("guild_id")) != str(connection.platform_user_id) or reply.body.get("type") not in connect.POSTABLE:
        raise _error(422, "This channel is not on the connected Discord server. Choose another channel.",
                     "discord_channel_not_on_server", failure_codes.CLIENT_ERROR)


def _past_nonce(sending_at: float | None) -> bool:
    return sending_at is not None and time.time() - sending_at > NONCE_SECONDS


async def _send(
    db: Session, connection: SocialConnection, channel_id: str, payload: dict, files: dict,
    *, key: str | None = None, unanswered: float | None = None,
) -> str:
    """The message's id. A lost answer is asked once more under the same nonce.

    ``unanswered``: when the earliest send of this part whose outcome nobody knows
    went out, this call's or an earlier try's (the memory's ``sending_at``). Only a
    send with none before it clears the memory when Discord refuses it."""
    from app.services.connectors.instagram_publish import remember

    lost = False
    for _attempt in range(3):
        for _name, handle, _mime in files.values():
            handle.seek(0)
        body: dict = {"data": {"payload_json": json.dumps(payload)}, "files": files} if files else {"json": payload}
        if _past_nonce(unanswered):
            raise _unknown()
        sent_at = time.time()
        if unanswered is None:
            remember(key, {"sending_at": sent_at}, MEMORY_PREFIX)
        try:
            reply = await api.call("POST", f"/channels/{channel_id}/messages", timeout=api.SEND_TIMEOUT, **body)
        except api.Unreachable as exc:
            if lost:
                raise _unknown() from None
            if not exc.maybe_sent:
                if unanswered is None:
                    remember(key, {}, MEMORY_PREFIX)
                raise _unreachable() from None
            lost = True
            unanswered = sent_at if unanswered is None else unanswered
            continue
        if reply.ok:
            return str(reply.body["id"])
        if unanswered is None:
            remember(key, {}, MEMORY_PREFIX)  # Discord answered: nothing was made
        if reply.status == 429 and (reply.retry_after or 0) <= INLINE_WAIT_SECONDS:
            await asyncio.sleep(reply.retry_after or 1)
            continue
        if lost and reply.status >= 500:
            raise _unknown()
        raise await _refused(db, connection, reply, "a message")
    raise _unknown() if lost else await _refused(db, connection, reply, "a message")


async def publish_to_discord(
    db: Session, *, user_id: UUID, connection_id: UUID, text: str, post_id: UUID | None,
    delivery_post_id: UUID | str | None, reply_to: str | None, media_ids: list[UUID] | None,
    channel_id: str | None, silent: bool = False, disable_link_preview: bool = False,
    alt_texts: dict | None = None, finish_prepare: Callable[[], None] | None = None,
) -> dict:
    """Publish one part: ``{"post_id", "permalink"}``."""
    from app.services.connectors.instagram_publish import content_digest, part_in_flight, recall, remember
    from app.services.networks.discord import PROVIDER
    from app.services.publish.media_selection import load_publish_media
    from app.services.r2_storage import download_fileobj

    connect.require_configured()
    text = text or ""
    connection = _connection(db, user_id, connection_id)
    if connection.token_status not in (None, "valid"):
        raise _removed()
    if len(text) > PROVIDER.text.limit:
        raise _error(400, f"Text exceeds Discord's {PROVIDER.text.limit} character limit", "discord_text_too_long",
                     failure_codes.CLIENT_ERROR)
    media = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)
    if not text.strip() and not media:
        raise HTTPException(400, detail="Text cannot be empty")
    if len(media) > PROVIDER.media.max_items_per_part:
        raise _error(400, "A Discord message takes up to 10 files.", "discord_too_many_files",
                     failure_codes.CLIENT_ERROR)
    parent = parse_post_id(reply_to)
    target = parent[0] if parent else channel_id
    if not target:
        raise _error(422, "Choose a Discord channel for this post.", "discord_channel_required",
                     failure_codes.CLIENT_ERROR)
    part, _earlier = part_in_flight(db, connection.id, post_id=delivery_post_id)
    if finish_prepare is not None:
        finish_prepare()
    else:
        db.commit()  # no transaction stays open across the calls

    digest = content_digest(part=part, connection=connection.id, channel=target, reply_to=reply_to, text=text,
                            media=[m.id for m in media], silent=silent, no_preview=disable_link_preview)
    key = digest if part else None
    seen = recall(key, MEMORY_PREFIX)
    if seen.get("result"):
        return seen["result"]
    unanswered = seen.get("sending_at")
    if seen.get("unknown") or _past_nonce(unanswered):
        raise _unknown()
    await _require_own_channel(db, connection, target)

    flags = (SUPPRESS_NOTIFICATIONS if silent else 0) | (SUPPRESS_EMBEDS if disable_link_preview else 0)
    # A person or a role the text names is pinged; @everyone and @here never are.
    payload: dict = {"content": text, "allowed_mentions": {"parse": ["users", "roles"]}}
    if flags:
        payload["flags"] = flags
    if part:
        payload.update(nonce=hashlib.sha256(digest.encode()).hexdigest()[:25], enforce_nonce=True)
    if parent:
        payload["message_reference"] = {"message_id": parent[1], "fail_if_not_exists": False}
    with ExitStack() as stack:
        files: dict = {}
        for index, item in enumerate(media):
            handle = stack.enter_context(tempfile.TemporaryFile())
            await asyncio.to_thread(download_fileobj, item.r2_key, handle)
            mime = item.mime_type or "application/octet-stream"
            name = f"{item.id}{mimetypes.guess_extension(mime) or ''}"  # Discord shows a file by its extension
            files[f"files[{index}]"] = (name, handle, mime)
            alt = (getattr(item, "alt_text", None) or "")[: PROVIDER.media.alt_text_max]
            payload.setdefault("attachments", []).append(
                {"id": index, "filename": name, **({"description": alt} if alt else {})})
        try:
            message_id = await _send(db, connection, target, payload, files, key=key, unanswered=unanswered)
        except CodedHTTPException as exc:
            if exc.code == "discord_outcome_unknown":
                remember(key, {"unknown": True}, MEMORY_PREFIX)
            raise
    result = {"post_id": f"{target}:{message_id}",
              "permalink": message_link(connection.platform_user_id, target, message_id)}
    remember(key, {"result": result}, MEMORY_PREFIX)
    return result


async def edit_on_discord(db: Session, connection: SocialConnection, platform_post_id: str, text: str) -> None:
    """Replace the message's text; its files stay."""
    ids = parse_post_id(platform_post_id)
    if ids is None:
        raise _error(422, "This message is no longer on Discord.", "discord_message_gone")
    if connection.token_status not in (None, "valid"):
        raise _removed()
    db.commit()
    try:
        reply = await api.call("PATCH", f"/channels/{ids[0]}/messages/{ids[1]}",
                               json={"content": text, "allowed_mentions": {"parse": ["users", "roles"]}})
    except api.Unreachable:
        raise _unreachable() from None
    if not reply.ok:
        raise await _refused(db, connection, reply, "an edit")


async def delete_from_discord(db: Session, connection: SocialConnection, platform_post_id: str) -> str:
    """``DELETED`` or ``ALREADY_GONE``, else ``DeleteFailed`` by status."""
    ids = parse_post_id(platform_post_id)
    if ids is None:
        return deletion.ALREADY_GONE
    if connection.token_status not in (None, "valid"):
        raise deletion.DeleteFailed(deletion.AUTH, "The bot is no longer on this server")
    db.commit()
    try:
        reply = await api.call("DELETE", f"/channels/{ids[0]}/messages/{ids[1]}")
    except api.Unreachable as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, str(exc)) from exc
    if reply.ok:
        return deletion.DELETED
    if reply.status in (403, 404):
        if not await connect.still_on_server(db, connection):
            raise deletion.DeleteFailed(deletion.AUTH, "The bot is no longer on this server")
        if reply.code in (api.UNKNOWN_MESSAGE, api.UNKNOWN_CHANNEL):
            return deletion.ALREADY_GONE
        raise deletion.DeleteFailed(deletion.FORBIDDEN, f"Discord answered {reply.status} ({reply.code})")
    if reply.status == 429:
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, "Discord answered 429")
    raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Discord answered {reply.status}")
