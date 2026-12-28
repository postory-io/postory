"""Publish one part to a Telegram channel or group, edit it, delete it.

A part is one message, or an album (``sendMediaGroup``, 2-10 photos and videos)
— the text its first item's caption; one photo, video, GIF (an animation) or
MP3/M4A (``sendAudio``, its title the file's name) carries the text as its caption. A caption holds 1024 characters, so a longer
text goes out as its own message right after the media. A thread's later part
replies to the part before (``reply_parameters``). The post's options ride
every message: ``disable_notification``, ``protect_content``, and on a text
message ``link_preview_options`` (``TelegramSettings``); part 1's first video
also its ``cover`` (the ``thumbnail_media_id`` setting, uploaded beside it). The files are uploaded
(multipart): Telegram fetches a URL only up to 5 MB for a photo, 20 MB else,
but takes an upload of 10 MB and 50 MB.

**The id Postory keeps** is every message the part made, in order, the one its
text lives in marked — ``c`` its caption, ``t`` a text message: ``"41t"`` (a
text), ``"42c"`` (a captioned photo), ``"43c,44,45"`` (an album),
``"46,47,48t"`` (an album, then its long text). Delete removes them all
(``deleteMessages``); an edit changes the marked one; a reply answers the first.

**No duplicate on retry.** Telegram takes no idempotency key and a bot cannot
read a chat back, so a send keeps a journal in Redis keyed by the part in
flight (its delivery row and index, ``instagram_publish.part_in_flight``) and
what it sends: each step (the media, the text) writes ``sent`` before its call
and its message ids once Telegram answers. A retry skips a finished step and
returns a finished part, sending nothing. A step whose answer never came (a
read timeout after the request left) cannot be checked, so the part fails for
good — the user is told to look at the chat — rather than posting twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import tempfile
from collections.abc import Callable
from contextlib import ExitStack
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.coded_http_error import CodedHTTPException
from app.services.networks import deletion
from app.services.publish_failure_codes import with_failure_code
from app.services.telegram_channels import api

logger = logging.getLogger(__name__)

JOURNAL_PREFIX = "tgch:send:"
JOURNAL_TTL_SECONDS = 24 * 3600
#: A flood wait Postory sits out inline before it hands the part back to the
#: publisher's retry (``constants.RETRY_DELAYS`` / ``SCHEDULED_RETRY_DELAYS``).
INLINE_WAIT_SECONDS = 15
_ID = re.compile(r"^(\d+)([ct]?)$")


# --------------------------------------------------------------------------- #
# The id Postory keeps
# --------------------------------------------------------------------------- #


def encode_post_id(ids: list[int], text_at: int | None, kind: str) -> str:
    """``ids`` comma-joined, the one at ``text_at`` marked ``kind`` (``c``/``t``)."""
    return ",".join(f"{mid}{kind if i == text_at else ''}" for i, mid in enumerate(ids))


def parse_post_id(value: str | None) -> tuple[list[int], tuple[int, str] | None]:
    """(every message id, (the text's message id, ``c``/``t``) or None)."""
    ids: list[int] = []
    marked: tuple[int, str] | None = None
    for piece in (value or "").split(","):
        match = _ID.match(piece.strip())
        if not match:
            continue
        mid = int(match.group(1))
        ids.append(mid)
        if match.group(2):
            marked = (mid, match.group(2))
    return ids, marked


def message_link(connection: SocialConnection, message_id: int) -> str | None:
    """A message's link: ``t.me/<username>/<id>`` in a public chat; in a private
    channel or supergroup ``t.me/c/<id>/<id>`` (opens for its members); a basic
    group's messages have none."""
    if connection.platform_username:
        return f"https://t.me/{connection.platform_username}/{message_id}"
    chat = str(connection.platform_user_id or "")
    if chat.startswith("-100"):
        return f"https://t.me/c/{chat[4:]}/{message_id}"
    return None


# --------------------------------------------------------------------------- #
# The journal
# --------------------------------------------------------------------------- #


class _Journal:
    """One part's steps in Redis. Redis down: the send goes on unjournaled (logged)."""

    def __init__(self, key: str | None) -> None:
        self.key = key
        self.data: dict = {}
        if key is None:
            return
        try:
            from app.services.task_redis import get_redis

            raw = get_redis().get(key)
            self.data = json.loads(raw) if raw else {}
        except Exception:
            logger.error("Telegram send journal unreadable; a retry cannot dedupe", exc_info=True)

    def save(self, **values) -> None:
        self.data.update(values)
        if self.key is None:
            return
        try:
            from app.services.task_redis import get_redis

            get_redis().set(self.key, json.dumps(self.data), ex=JOURNAL_TTL_SECONDS)
        except Exception:
            logger.error("Telegram send journal not written; a retry cannot dedupe", exc_info=True)


def _journal_key(part: str | None, connection_id, *content) -> str | None:
    if part is None:
        return None
    digest = hashlib.sha256(json.dumps([part, str(connection_id), *map(str, content)]).encode()).hexdigest()
    return f"{JOURNAL_PREFIX}{digest}"


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #


def mark_bot_removed(db: Session, connection: SocialConnection) -> None:
    """The bot lost the chat (removed, or its rights to post): ``token_status``
    revoked — the reconnect alert (``connection_auth_alerts``), the Channels card
    and the next Schedule see it."""
    if connection.token_status != "revoked":
        from app.services.telegram_channels.connect import BOT_REMOVED, mark_lost

        mark_lost(connection, BOT_REMOVED)
        db.commit()
        logger.warning("Telegram connection %s: the bot can no longer post in its chat", connection.id)


def _bot_removed() -> HTTPException:
    return with_failure_code(CodedHTTPException(
        401,
        detail="Postory's bot can no longer post in this Telegram chat. Add the bot back as an admin, then reconnect.",
        code="telegram_bot_removed",
    ), failure_codes.AUTH)


def _connector_not_admin() -> HTTPException:
    return with_failure_code(CodedHTTPException(
        401,
        detail="The Telegram account that connected this chat is no longer its admin. "
               "An admin of the chat must connect it to Postory again.",
        code="telegram_connector_not_admin",
    ), failure_codes.AUTH)


async def holder_lost(db: Session, connection: SocialConnection) -> bool:
    """Whether the row's connector is no longer the chat's admin (``holder_is_admin``):
    then the row is revoked with that reason and committed, and the caller refuses.
    Unknown (Telegram silent) lets the call go on: it answers for itself."""
    from app.services.telegram_channels.connect import CONNECTOR_NOT_ADMIN, holder_is_admin, mark_lost

    if await holder_is_admin(connection) is not False:
        return False
    mark_lost(connection, CONNECTOR_NOT_ADMIN)
    db.commit()
    logger.warning("Telegram connection %s: its connector is no longer the chat's admin", connection.id)
    return True


def _refused(db: Session, connection: SocialConnection, reply: api.Reply, what: str) -> HTTPException:
    """Telegram's refusal as a terminal or retryable exception: 403 → the bot
    lost the chat (reconnect); 429 / 5xx → 503 / 502, retried; a 400 → 422
    with Telegram's own reason (a restricted group, a file it cannot take)."""
    fields = {"provider_status": reply.status, "provider_code": reply.error_code}
    if reply.status == 403 or reply.error_code == 403:
        mark_bot_removed(db, connection)
        return _bot_removed()
    if reply.status == 429:
        return CodedHTTPException(503, detail="Telegram asked Postory to slow down. Postory tries again shortly.",
                                  code="telegram_rate_limited", fields=fields)
    if reply.status >= 500:
        return CodedHTTPException(502, detail="Telegram could not take the message. Postory tries again.",
                                  code="telegram_unavailable", fields=fields)
    logger.warning("Telegram refused %s: %s %s", what, reply.status, reply.description)
    return with_failure_code(CodedHTTPException(
        422, detail=f"Telegram refused the message: {reply.description or reply.status}",
        code="telegram_refused", fields=fields,
    ), failure_codes.CLIENT_ERROR)


def _unknown() -> HTTPException:
    return with_failure_code(CodedHTTPException(
        409,
        detail="Telegram did not confirm whether the message went out. Check the chat before publishing it again.",
        code="telegram_outcome_unknown",
    ), failure_codes.OUTCOME_UNCONFIRMED)


def _unreachable() -> HTTPException:
    return CodedHTTPException(502, detail="Telegram could not be reached. Postory tries again.",
                              code="telegram_unavailable")


# --------------------------------------------------------------------------- #
# Publish
# --------------------------------------------------------------------------- #


def _connection(db: Session, user_id, connection_id) -> SocialConnection:
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id, SocialConnection.user_id == user_id,
                SocialConnection.platform == "telegram")
        .first()
    )
    if connection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="No Telegram connection found. Connect the channel or group first.")
    return connection


#: The multipart name a video's cover goes up under (``cover``: ``attach://cover``).
COVER_FILE = "cover"


def _cover(db: Session, user_id, asset_id: str, journal: _Journal):
    """The part's video cover (the ``thumbnail_media_id`` setting) as a media item to
    upload. One that can no longer be the cover (``networks/cover_file``) refuses the
    part while nothing of it was sent, as the preflight said; once a step of it went
    out (a retry), the part goes on without it, never stuck on a picture."""
    from app.services.networks.cover_file import cover_asset, cover_problem
    from app.services.publish.media_selection import PublishMedia

    asset = cover_asset(db, user_id, asset_id)
    problem = cover_problem(asset, "telegram")
    if problem is None:
        return PublishMedia(asset.id, asset.r2_key, asset.media_type, asset.mime_type, asset.file_size)
    code, message = problem
    if any(journal.data.get(k) for k in ("result", "media", "media_sent", "text", "text_sent")):
        logger.warning("Telegram: a part's cover can't go (%s) after the part began; going on without it", code)
        return None
    raise with_failure_code(HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message),
                            failure_codes.MEDIA_UNAVAILABLE if code == "cover_unavailable"
                            else failure_codes.CLIENT_ERROR)


def _kind(item) -> str:
    if item.media_type in ("video", "audio"):
        return item.media_type
    return "animation" if item.mime_type == "image/gif" else "photo"


def _audio_fields(item) -> dict:
    """``sendAudio``'s player facts: the title is the file's name without its
    extension, the length (whole seconds) when the upload read one."""
    name = (getattr(item, "file_name", None) or "").rsplit("/", 1)[-1]
    title = name.rsplit(".", 1)[0] if "." in name else name
    fields: dict = {"title": title[:64]} if title else {}
    seconds = getattr(item, "duration_seconds", None)
    if seconds:
        fields["duration"] = max(1, round(seconds))
    return fields


async def _send(db: Session, connection: SocialConnection, journal: _Journal, step: str,
                method: str, payload: dict, files: dict | None = None) -> list[int]:
    """One step of the part: its message ids, sent at most once (the journal).
    A chat that became a supergroup is followed (``migrate_to_chat_id``), a
    short flood wait sat out."""
    done = journal.data.get(step)
    if isinstance(done, list):
        return done
    if journal.data.get(f"{step}_sent"):
        logger.warning("Telegram: step %s of a part may have gone out; not sending it twice", step)
        raise _unknown()
    for _attempt in range(3):
        payload["chat_id"] = int(connection.platform_user_id)
        journal.save(**{f"{step}_sent": True})
        try:
            if files:
                form = {k: (json.dumps(v) if isinstance(v, (dict, list, bool)) else str(v)) for k, v in payload.items()}
                for handle in files.values():
                    handle[1].seek(0)
                reply = await api.call(method, data=form, files=files, timeout=api.SEND_TIMEOUT)
            else:
                reply = await api.call(method, json=payload, timeout=api.SEND_TIMEOUT)
        except api.Unreachable as exc:
            if exc.maybe_sent:
                raise _unknown() from None
            journal.save(**{f"{step}_sent": False})
            raise _unreachable() from None
        if reply.ok:
            result = reply.result
            messages = result if isinstance(result, list) else [result]
            ids = [int(m["message_id"]) for m in messages if isinstance(m, dict) and "message_id" in m]
            journal.save(**{step: ids})
            return ids
        journal.save(**{f"{step}_sent": False})  # Telegram answered: nothing was made
        if reply.migrate_to_chat_id:
            connection.platform_user_id = str(reply.migrate_to_chat_id)
            db.commit()
            continue
        if reply.status == 429 and (reply.retry_after or 0) <= INLINE_WAIT_SECONDS:
            await asyncio.sleep(reply.retry_after or 1)
            continue
        raise _refused(db, connection, reply, method)
    raise _refused(db, connection, reply, method)


async def publish_to_telegram(
    db: Session, *, user_id: UUID, connection_id: UUID, text: str, post_id: UUID | None,
    delivery_post_id: UUID | str | None, reply_to: str | None, media_ids: list[UUID] | None,
    silent: bool = False, disable_link_preview: bool = False, protect_content: bool = False,
    alt_texts: dict | None = None, finish_prepare: Callable[[], None] | None = None,
    cover_media_id: str | None = None,
) -> dict:
    """Publish one part: ``{"post_id", "permalink"}``. ``post_id`` (part 1 only)
    lends its media when ``media_ids`` is None; ``delivery_post_id`` (every part)
    finds the delivery row the part belongs to. ``cover_media_id`` (part 1 only,
    the ``thumbnail_media_id`` setting) is the cover of the part's first video:
    uploaded beside it, named in its ``cover`` (``attach://``)."""
    from app.services.connectors.instagram_publish import part_in_flight
    from app.services.networks.telegram import CAPTION_LIMIT, PROVIDER
    from app.services.post_length import utf16_length
    from app.services.publish.media_selection import load_publish_media
    from app.services.r2_storage import download_fileobj

    text = text or ""
    if not api.configured():
        raise CodedHTTPException(503, detail="Telegram is not set up on this server.", code="telegram_not_configured")
    connection = _connection(db, user_id, connection_id)
    if connection.token_status not in (None, "valid"):
        raise _bot_removed()
    if utf16_length(text) > PROVIDER.text.limit:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Text exceeds Telegram's 4096 character limit",
        ), failure_codes.CLIENT_ERROR)
    media = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)
    if not text.strip() and not media:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Text cannot be empty")
    alone = [m for m in media if _kind(m) in ("animation", "audio")]
    if len(media) > PROVIDER.media.max_items_per_part or (alone and len(media) > 1):
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A Telegram post takes up to 10 photos and videos, or one GIF or audio file alone.",
        ), failure_codes.CLIENT_ERROR)
    part, _earlier = part_in_flight(db, connection.id, post_id=delivery_post_id)
    video_at = next((i for i, m in enumerate(media) if _kind(m) == "video"), None)
    cover_id = cover_media_id if video_at is not None and cover_media_id else None
    journal = _Journal(_journal_key(part, connection.id, text, [str(m.id) for m in media], reply_to,
                                    silent, disable_link_preview, protect_content,
                                    *([f"cover:{cover_id}"] if cover_id else [])))
    cover = _cover(db, user_id, cover_id, journal) if cover_id else None
    if finish_prepare is not None:
        finish_prepare()
    else:
        db.commit()  # no transaction stays open across the Telegram calls
    if await holder_lost(db, connection):
        raise _connector_not_admin()

    options ={"disable_notification": silent, "protect_content": protect_content}
    reply_ids, _ = parse_post_id(reply_to)
    if reply_ids:
        options["reply_parameters"] = {"message_id": reply_ids[0], "allow_sending_without_reply": True}
    if journal.data.get("result"):
        logger.info("Telegram: part %s already went out as %s; not sending again", part, journal.data["result"]["post_id"])
        return journal.data["result"]

    caption = text if text.strip() and utf16_length(text) <= CAPTION_LIMIT else ""
    ids: list[int] = []
    text_at: int | None = None
    kind = "t"
    if media:
        with ExitStack() as stack:
            files: dict = {}
            for index, item in enumerate(media):
                handle = stack.enter_context(tempfile.TemporaryFile())
                await asyncio.to_thread(download_fileobj, item.r2_key, handle)
                name = item.file_name if _kind(item) == "audio" and item.file_name else f"{item.id}"
                files[f"f{index}"] = (name, handle, item.mime_type or "application/octet-stream")
            if cover is not None:
                handle = stack.enter_context(tempfile.TemporaryFile())
                await asyncio.to_thread(download_fileobj, cover.r2_key, handle)
                files[COVER_FILE] = (f"{cover.id}", handle, cover.mime_type or "image/jpeg")
            if len(media) == 1:
                field = _kind(media[0])
                method = {"photo": "sendPhoto", "video": "sendVideo", "animation": "sendAnimation",
                          "audio": "sendAudio"}[field]
                payload = {**options}
                sent_files = {field: files["f0"]}
                if field == "video":
                    payload["supports_streaming"] = True
                    if cover is not None:
                        payload["cover"] = f"attach://{COVER_FILE}"
                        sent_files[COVER_FILE] = files[COVER_FILE]
                if field == "audio":
                    payload.update(_audio_fields(media[0]))
                if caption:
                    payload["caption"] = caption
                ids = await _send(db, connection, journal, "media", method, payload, sent_files)
            else:
                items = []
                for index, item in enumerate(media):
                    entry = {"type": _kind(item), "media": f"attach://f{index}"}
                    if index == 0 and caption:
                        entry["caption"] = caption
                    if entry["type"] == "video":
                        entry["supports_streaming"] = True
                    if index == video_at and cover is not None:
                        entry["cover"] = f"attach://{COVER_FILE}"
                    items.append(entry)
                ids = await _send(db, connection, journal, "media", "sendMediaGroup", {**options, "media": items}, files)
        if caption:
            text_at, kind = 0, "c"
        if text.strip() and not caption:
            follow = {k: v for k, v in options.items() if k != "reply_parameters"}
            payload = {**follow, "text": text, "link_preview_options": {"is_disabled": disable_link_preview}}
            text_ids = await _send(db, connection, journal, "text", "sendMessage", payload)
            text_at = len(ids)
            ids = ids + text_ids
    else:
        payload = {**options, "text": text, "link_preview_options": {"is_disabled": disable_link_preview}}
        ids = await _send(db, connection, journal, "text", "sendMessage", payload)
        text_at = 0
    result = {"post_id": encode_post_id(ids, text_at, kind), "permalink": message_link(connection, ids[0])}
    journal.data = {}
    journal.save(result=result)
    return result


# --------------------------------------------------------------------------- #
# Edit and delete
# --------------------------------------------------------------------------- #


async def edit_on_telegram(
    db: Session, connection: SocialConnection, platform_post_id: str, text: str, *, disable_link_preview: bool = False,
) -> None:
    """Replace the part's text: ``editMessageText`` on a text message (it makes
    the link preview anew, so it says whether there is one),
    ``editMessageCaption`` on a caption (1024 at most)."""
    from app.services.networks.telegram import CAPTION_LIMIT
    from app.services.post_length import utf16_length

    _ids, marked = parse_post_id(platform_post_id)
    if marked is None:
        raise CodedHTTPException(422, detail="This Telegram post has no text to edit.", code="telegram_no_text")
    message_id, kind = marked
    if connection.token_status not in (None, "valid"):
        raise _bot_removed()
    if kind == "c" and utf16_length(text) > CAPTION_LIMIT:
        raise CodedHTTPException(422, detail="A caption under media holds up to 1024 characters on Telegram.",
                                 code="telegram_caption_too_long")
    chat_id = int(connection.platform_user_id)
    db.commit()
    if await holder_lost(db, connection):
        raise _connector_not_admin()
    if kind == "c":
        method, payload = "editMessageCaption", {"chat_id": chat_id, "message_id": message_id, "caption": text}
    else:
        method, payload = "editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text,
                                              "link_preview_options": {"is_disabled": disable_link_preview}}
    try:
        reply = await api.call(method, json=payload)
    except api.Unreachable:
        raise _unreachable() from None
    # Telegram's fixed answer to an edit that changes nothing (it gives no code
    # beyond 400 for it): the text is already what the user wants.
    if reply.ok or "message is not modified" in reply.description:
        return
    raise _refused(db, connection, reply, method)


async def delete_from_telegram(db: Session, connection: SocialConnection, platform_post_id: str) -> str:
    """``deleteMessages`` for every message of the part: ``DELETED`` (Telegram
    skips one already gone), else ``DeleteFailed`` by status — 403 the bot lost
    the chat, 400 a message it may not delete (older than 48 hours)."""
    ids, _marked = parse_post_id(platform_post_id)
    if not ids:
        return deletion.ALREADY_GONE
    if connection.token_status not in (None, "valid"):
        raise deletion.DeleteFailed(deletion.AUTH, "The bot can no longer post in this chat")
    chat_id = int(connection.platform_user_id)
    db.commit()  # never hold a transaction across the call
    if await holder_lost(db, connection):
        raise deletion.DeleteFailed(deletion.AUTH, "The Telegram account that connected the chat is no longer its admin")
    try:
        reply = await api.delete_messages(chat_id, ids)
    except api.Unreachable as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, str(exc)) from exc
    if reply.ok:
        return deletion.DELETED
    if reply.status == 403:
        mark_bot_removed(db, connection)
        raise deletion.DeleteFailed(deletion.AUTH, "Telegram answered 403")
    if reply.status == 429:
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, "Telegram answered 429")
    if reply.status == 400:
        raise deletion.DeleteFailed(deletion.FORBIDDEN, reply.description or "Telegram answered 400")
    raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Telegram answered {reply.status}")
