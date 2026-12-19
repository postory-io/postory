"""What ``/api/mcp/uploads`` does — the operations behind the upload card.

The card (``widgets`` ``media_upload``) holds an upload token
(``mcp/upload_tokens.py``), never the OAuth bearer. A token says WHO (user,
grant, client) and WHERE (post, part); it never says the call is still allowed.
So every use re-runs what an MCP tool call would (:func:`authorize`):

* the grant still exists, is not revoked, belongs to that user and client and
  is current with the user's ``token_version`` (``auth._load_caller_snapshot``,
  the verifier's own one-query read);
* the grant still holds ``postory:drafts``;
* neither "pause AI access" nor this app's pause is on;
* the writes kill switch (``mcp_writes_enabled``) for an upload or a delete;
* the per-user rate bucket — MEDIA for an upload, DELETE for a delete, READ
  for the list. DELETE and READ are charged as the registry wrapper charges a
  tool; MEDIA (shared with ``attach_media_from_url``) is only checked here
  and charged by :func:`upload` once a file is stored, so a refused file
  (HEIC, a fifth image) or a 429 never spends the user's day;

and then the operation itself runs the same checks a media tool does
(``require_writer``, draft-only, nothing mid-publish) through the SAME attach
(``media_ops.attach_one``). An upload is one file: the received bytes are fed
to ``media_bodies`` exactly as a download's chunks are (sniff first; the bytes
decide the type, never the client's MIME or name), then ``media_from_url``
does the rest — rules, quota, ``request_upload``, R2, ``confirm_upload``,
dedupe.

A token of a card that several drafts joined (``upload_tokens.claim``)
reaches every one of them and nothing else: the three verbs go to
``upload_card_multi``, which runs the same attach per draft.

Each upload and delete writes the audit row (``tool="media_upload_card"``:
part, size, type and the bytes' sha256 — never a name or the bytes) and a
call-log row with the same content-free arguments. The token is never logged.
"""

from __future__ import annotations

import functools
import logging
import time
from dataclasses import dataclass
from typing import IO, Optional
from uuid import UUID

from app.mcp import audit, call_log, errors, ratelimit, upload_tokens
from app.mcp.auth import McpCaller, _load_caller_snapshot
from app.mcp.errors import Denied, McpFailure
from app.mcp.gates import access_paused_denial, app_paused_denial
from app.mcp.ratelimit import RateClass
from app.mcp.scopes import SCOPE_DRAFTS, required_for

logger = logging.getLogger(__name__)

#: The audit / call-log tool name of a card action.
AUDIT_TOOL = "media_upload_card"

#: The most one card upload carries, whatever the platform or the plan would
#: allow: under Cloudflare's 100 MB request cap with the multipart envelope on
#: top, so a too-big file gets OUR message, never Cloudflare's bare 413.
CARD_VIDEO_MAX = 95 * 1024 * 1024

#: Room for the multipart envelope around one file.
MULTIPART_OVERHEAD = 1024 * 1024

#: Read size when feeding the received file to the sniff and the body readers.
CHUNK = 256 * 1024

EXPIRED_MESSAGE = (
    "This upload link expired. Ask the assistant to open the upload card again."
)
DISCONNECTED_MESSAGE = (
    "This AI app is no longer connected to Postory, so the upload card cannot "
    "add files. Reconnect it in Postory → Settings → AI agents."
)


@dataclass(frozen=True)
class CardAccess:
    """A token that passed :func:`authorize` — who, where, and as which caller.

    ``post_id``/``part`` is the draft part of the call that showed the card;
    ``extra`` the draft parts that joined it (``upload_tokens.claim``)."""

    caller: McpCaller
    post_id: Optional[UUID]
    part: int
    card_id: Optional[str] = None
    extra: tuple = ()
    #: The card saves to the media library, into ``folder``, and reaches no draft (``library_files_ops``).
    library: bool = False
    folder: Optional[str] = None

    @property
    def targets(self) -> tuple:
        """Every draft part this token reaches: its own first."""
        return ((self.post_id, self.part), *self.extra)


def _expired() -> McpFailure:
    return McpFailure(EXPIRED_MESSAGE, code="upload_link_expired")


def authorize(token: Optional[str], rate_class: RateClass) -> CardAccess:
    """The token's record, re-checked as a tool call would be. Raises
    ``McpFailure`` (``upload_link_expired``, ``app_disconnected``), ``Denied``
    or ``RateLimited``; Redis down is ``temporarily_unavailable``."""
    try:
        record = upload_tokens.load(token)
    except Exception as exc:  # noqa: BLE001 — an outage, not an expiry
        logger.error("upload card: token store unreachable", exc_info=True,
                     extra={"failure_kind": "mcp_upload_token_read"})
        raise errors.Unavailable(
            "Uploads are unavailable right now. Try again in a minute.",
            code="temporarily_unavailable",
        ) from exc
    if record is None:
        raise _expired()
    try:
        user_id = UUID(record["user_id"])
        grant_id = UUID(record["grant_id"])
        library = record.get("library") is True
        post_id = None if library else UUID(record["post_id"])
        part = int(record["part"])
        card_id = str(record["card_id"]) if record.get("card_id") else None
    except (KeyError, TypeError, ValueError):
        raise _expired() from None

    snapshot = _load_caller_snapshot(user_id, grant_id)
    disconnected = McpFailure(DISCONNECTED_MESSAGE, code="app_disconnected")
    if (
        snapshot is None
        or snapshot["grant_revoked_at"] is not None
        or snapshot["grant_user_id"] != user_id
        or snapshot["grant_client_id"] != record.get("client_id")
        or (snapshot["grant_token_version"] or 0) != (snapshot["token_version"] or 0)
    ):
        raise disconnected
    scopes = set(snapshot["grant_scopes"])
    registered = snapshot["client_registered_scopes"]
    if registered:
        scopes &= set(registered)
    if not all(needed in scopes for needed in required_for(SCOPE_DRAFTS)):
        raise Denied(
            "This AI app no longer has permission to edit drafts in Postory.",
            code="insufficient_scope",
        )
    if snapshot["access_paused"]:
        raise access_paused_denial()
    if snapshot["grant_paused"]:
        raise app_paused_denial()
    if rate_class is not RateClass.READ:
        from app.mcp.registry import ToolClass, _check_kill_switch

        _check_kill_switch(ToolClass.MEDIA)
    if rate_class is RateClass.MEDIA:
        ratelimit.check(user_id, rate_class)
    else:
        ratelimit.take(user_id, rate_class)
    caller = McpCaller(
        user_id=user_id,
        is_admin=bool(snapshot["is_admin"]),
        is_app_reviewer=bool(snapshot.get("is_app_reviewer")),
        scopes=frozenset(scopes),
        grant_id=grant_id,
        client_id=record.get("client_id"),
        access_paused=bool(snapshot["access_paused"]),
        grant_paused=bool(snapshot["grant_paused"]),
    )
    if library:
        return CardAccess(caller=caller, post_id=None, part=part, card_id=card_id, library=True,
                          folder=record.get("folder"))
    return CardAccess(caller=caller, post_id=post_id, part=part, card_id=card_id,
                      extra=_joined(card_id, post_id, part))


def _joined(card_id: Optional[str], post_id: UUID, part: int) -> tuple:
    """The draft parts that joined this card, never the token's own again."""
    if not card_id:
        return ()
    try:
        joined = upload_tokens.extra_targets(card_id)
    except Exception as exc:  # noqa: BLE001 — an outage, not a smaller card
        logger.error("upload card: target set unreachable", exc_info=True,
                     extra={"failure_kind": "mcp_upload_token_read"})
        raise errors.Unavailable(
            "Uploads are unavailable right now. Try again in a minute.",
            code="temporarily_unavailable",
        ) from exc
    out = []
    for joined_post, joined_part in joined:
        try:
            target = (UUID(joined_post), int(joined_part))
        except (TypeError, ValueError):
            continue
        if target != (post_id, part) and target not in out:
            out.append(target)
    return tuple(out)


# --------------------------------------------------------------------------- #
# The received file, as a "fetch"
# --------------------------------------------------------------------------- #
def _size_of(fileobj: IO[bytes]) -> int:
    fileobj.seek(0, 2)
    size = fileobj.tell()
    fileobj.seek(0)
    return size


def card_fetch(fileobj: IO[bytes]):
    """A downloader for ``media_from_url`` that reads the uploaded file.

    Built exactly like ``media_fetch.fetch_media`` builds its result: the first
    bytes are sniffed, ``admit`` runs the platform rule on the sniffed type and
    the true size, then the body is read under the image cap (in memory) or the
    video cap (spooled) — ``min(platform, plan, CARD_VIDEO_MAX)``.
    """
    from app.mcp.media_bodies import (
        MIME_BY_FORMAT,
        audio_mime,
        audio_not_taken,
        audio_too_large,
        image_too_large,
        read_image,
        read_prefix,
        sniff_format,
        spool_audio,
        spool_video,
        video_mime,
        video_too_large,
    )
    from app.mcp.media_chat_ops import CONVERT_HINT
    from app.services.media import MAX_IMAGE_SIZE

    def fetch(_url: str, *, video_max_bytes: int, admit=None, audio_max_bytes: int = 0):
        size = _size_of(fileobj)
        chunks = iter(lambda: fileobj.read(CHUNK), b"")
        prefix = read_prefix(chunks)
        if not prefix:
            raise McpFailure("That file is empty.", code="empty_file")
        sniffed = sniff_format(prefix)
        if sniffed is None:
            raise McpFailure(
                "This file is not a JPEG, PNG, GIF or WEBP image, an MP4 or "
                "MOV video or an MP3, M4A, WAV or OGG audio file. " + CONVERT_HINT,
                code="not_an_image",
            )
        if sniffed == "VIDEO":
            cap = min(video_max_bytes, CARD_VIDEO_MAX)
            mime, _ext = video_mime(prefix)
            if admit is not None:
                admit("video", mime, size)
            if size > cap:
                raise video_too_large(cap, size)
            return spool_video(prefix, chunks, cap)
        if sniffed == "AUDIO":
            if admit is not None:
                admit("audio", audio_mime(prefix)[0], size)
            if audio_max_bytes <= 0:
                raise audio_not_taken()
            if size > audio_max_bytes:
                raise audio_too_large(audio_max_bytes, size)
            return spool_audio(prefix, chunks, audio_max_bytes)
        if admit is not None:
            admit("image", MIME_BY_FORMAT[sniffed][0], size)
        if size > MAX_IMAGE_SIZE:
            raise image_too_large()
        return read_image(prefix, chunks, sniffed)

    return fetch


# --------------------------------------------------------------------------- #
# The three verbs
# --------------------------------------------------------------------------- #
def _acting(verb):
    """``verb`` acting for the token's user (``registry.acting_for``): a card's
    draft on a network in preview is that admin's or app reviewer's to fill,
    as it is in their tool calls (``guard.run_guarded``)."""
    from app.services.networks.registry import acting_for

    @functools.wraps(verb)
    def run(access: CardAccess, *args, **kwargs):
        with acting_for(access.caller):
            return verb(access, *args, **kwargs)

    return run


@_acting
def upload(access: CardAccess, fileobj: IO[bytes], file_name: Optional[str]) -> dict:
    """One file onto the token's part, through the one attach. Returns the
    landed file and the part's state. Charges the MEDIA budget only for a
    file it stored (not a refusal, not a duplicate)."""
    from app.mcp.media_ops import attach_one
    from app.mcp.widgets.payloads_media_upload import attached_item

    if access.extra:
        from app.mcp import upload_card_multi

        return upload_card_multi.upload(access, fileobj, file_name)
    started = time.monotonic()
    size = _size_of(fileobj)
    summary = {"action": "upload", "part": access.part, "size_bytes": size}
    saved = None
    try:
        if access.library:
            from app.mcp import library_files_ops

            media, saved = library_files_ops.card_upload(access, fileobj, file_name, card_fetch(fileobj))
            body = {"media": media, "content_sha": media["content_sha"]}
        else:
            body = attach_one(
                access.caller,
                post_id=access.post_id,
                part=access.part,
                file_name=(file_name or "")[:120] or None,
                # Never fetched: ``card_fetch`` reads the received bytes. Kept so
                # the stored name falls back to "image"/"video", never a host.
                url="upload://card",
                fetch=card_fetch(fileobj),
            )
    except Exception as exc:
        _record(access, summary, started, exc=exc)
        raise
    media = body["media"]
    if media.get("duplicate") is not True:
        ratelimit.charge(access.caller.user_id, RateClass.MEDIA)
    summary.update(content_sha=body.get("content_sha"), media_type=media.get("type"))
    result = ({"media": attached_item({**media, "id": media["asset_id"]}), "state": saved} if access.library
              else {"media": attached_item(media), "state": state(access)})
    _record(access, summary, started, response=result)
    return result


@_acting
def remove(access: CardAccess, media_id: UUID) -> dict:
    """Delete one attachment of the token's part — the card shows only that
    part, so a file of another part is ``not_found`` here."""
    from app.mcp import media_ops

    if access.library:  # MCP deletes no library file; the card shows no Remove
        raise McpFailure("Library files are deleted on the Media page in Postory.", code="not_found")
    if access.extra:
        from app.mcp import upload_card_multi

        return upload_card_multi.remove(access, media_id)
    started = time.monotonic()
    summary = {"action": "delete", "part": access.part, "media_id": str(media_id)}
    try:
        if str(media_id) not in {m.get("id") for m in state(access)["media"]}:
            raise McpFailure("That attachment is not on this part of the draft.", code="not_found")
        media_ops.remove(access.caller, {"post_id": access.post_id, "media_id": media_id})
    except Exception as exc:
        _record(access, summary, started, exc=exc)
        raise
    result = {"removed": {"id": str(media_id)}, "state": state(access)}
    _record(access, summary, started, response=result)
    return result


@_acting
def state(access: CardAccess) -> dict:
    """The part as the card draws it: its media, the platform rule, how many
    more fit, and the size caps for this draft. A card several drafts joined
    adds them under ``targets`` (``upload_card_multi.state``)."""
    if access.library:
        from app.mcp import library_files_ops

        return library_files_ops.card_state(access)
    if access.extra:
        from app.mcp import upload_card_multi

        return upload_card_multi.state(access)
    return part_state(access.caller, access.post_id, access.part, handle=True)


def part_state(caller: McpCaller, post_id: UUID, part: int, *, handle: bool = False) -> dict:
    """One draft part as the card draws it (``handle``: its account's handle
    too, which the card names it by)."""
    from app.database import SessionLocal
    from app.mcp.drafts_ops import require_visible
    from app.mcp.media_chat_ops import target_rule_lines
    from app.mcp.media_ops import _media_body
    from app.mcp.widgets.payloads_media_upload import attached_item
    from app.models.user import User
    from app.services import posts as posts_service
    from app.services.media import MAX_IMAGE_SIZE
    from app.services.posts.media_from_url import _existing_part_media, _resolve_part
    from app.services.posts.media_video_caps import _audio_limit, _video_caps
    from app.mcp.media_chat_ops import draft_accounts_of
    from app.services.posts.media_url_rules import _platform_of, rule_targets

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == caller.user_id).first()
        if user is None:
            raise Denied("This Postory account no longer exists.", code="account_gone")
        post, connection = posts_service.get_post(db, user, post_id)
        require_visible(post)
        _resolve_part(post, part)
        platform = _platform_of(db, post)
        # Every account of a draft with several: its rules, caps
        # and room are the strictest of them.
        targets = rule_targets(db, post)
        lines = target_rule_lines(targets)
        rows = _existing_part_media(db, post, part)
        video_cap, _plan = _video_caps(user, targets)
        out = {
            "post_id": str(post.id),
            "part": part,
            "platform": platform,
            "editable": post.status == "draft",
            "rules": " ".join(lines),
            "rule_lines": lines,
            "media": [attached_item(_media_body(row, part)) for row in rows],
            "remaining": min(remaining(target.platform, rows, target.max_items) for target in targets),
            "limits": {
                "image_bytes": MAX_IMAGE_SIZE,
                "video_bytes": min(video_cap, CARD_VIDEO_MAX),
                "audio_bytes": _audio_limit(targets),
            },
        }
        if handle and connection is not None and connection.platform_username:
            out["handle"] = str(connection.platform_username)[:100]
        accounts = draft_accounts_of(db, post) if len(targets) > 1 else None
        if accounts:
            out["accounts"] = [card_account(a) for a in accounts]
        return out
    finally:
        db.close()


def card_account(account: dict) -> dict:
    """One account of a draft as the card names it: platform, its display
    name, the handle (``media_chat_ops.draft_accounts_of`` builds them)."""
    from app.mcp.accounts import platform_name

    out = {"platform": account.get("platform"), "label": platform_name(account.get("platform"))}
    if account.get("handle"):
        out["handle"] = account["handle"]
    return out


def remaining(platform: str, rows: list, max_items: int | None = None) -> int:
    """How many more files this part takes, by the platform's rule."""
    from app.mcp import networks

    found = networks.provider(platform)
    if found is None:
        return 0
    m = found.media_for_limit(max_items)
    audios = sum(1 for r in rows if r.media_type == "audio")
    if audios:  # an audio file goes alone, up to the network's count of them
        return max(0, m.max_audios - audios) if audios == len(rows) else 0
    videos = sum(1 for r in rows if r.media_type == "video")
    gifs = sum(1 for r in rows if r.media_type != "video" and r.mime_type == "image/gif")
    cap = m.max_items_per_part
    images = m.max_images
    if gifs and m.max_gifs:  # a GIF is its own entity even in Telegram albums
        return max(0, min(m.max_gifs, cap) - gifs) if gifs == len(rows) else 0
    if m.mix_images_and_video:
        return max(0, cap - len(rows))
    if not rows:
        return min(cap, max(images, m.max_videos, m.max_gifs, m.max_audios))
    if videos:
        return max(0, min(m.max_videos, cap) - videos) if videos == len(rows) else 0
    return max(0, images - len(rows))


def _record(access: CardAccess, summary: dict, started: float, *, response=None, exc=None) -> None:
    """The audit row and the call-log row of one card action. Never raises."""
    latency_ms = int((time.monotonic() - started) * 1000)
    status, code, outgoing = "ok", None, response
    if exc is not None:
        status = errors.audit_status(exc)
        body = errors.error_body(exc)
        code = str(body.get("code") or "internal_error")
        outgoing = {"code": code, "message": body.get("message")}
    caller = access.caller
    args = audit.summarize(**{k: v for k, v in summary.items() if k != "media_id"})
    try:
        audit.record(
            user_id=caller.user_id, grant_id=caller.grant_id, client_id=caller.client_id,
            tool=AUDIT_TOOL, tool_class="MEDIA", status=status, error_code=code,
            args_summary=args, target_post_id=access.post_id, latency_ms=latency_ms,
        )
        call_log.record(
            user_id=caller.user_id, grant_id=caller.grant_id, client_id=caller.client_id,
            tool=AUDIT_TOOL, status=status, error_code=code,
            args={k: v for k, v in summary.items() if k != "content_sha"},
            response=outgoing, latency_ms=latency_ms,
        )
    except Exception:  # noqa: BLE001 — both writers already swallow; belt and braces
        logger.error("upload card: audit write failed", exc_info=True)
