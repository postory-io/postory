"""The files of a ``generate_post`` request: ``media`` (https links, library ids) and, from an AI app's file
params, ``files``.

A file becomes what the web chat makes of the same file: an image a chat photo
(``chat_attachments.uploads``: re-encoded, with its library file), a video a library upload and a chat link to it, a
library id a chat link (``chat_attachments.library.from_library``). Its turn gets them as the message's photos, in the
order given (``media`` first), so the chat's own limits, rules and prices hold and nothing on a photo is an instruction.

**The order.** The call claims the request, checks what needs no file and gives it to a worker's job (:func:`launch`,
``tasks/generation_media``), then waits as it always does: the files, the turn. The job takes the claim once
(``post_generations.renew``), fetches and stores each file under one wall clock (:data:`FETCH_BUDGET_S`), runs the same
checks again with the photos in hand and dispatches the turn. A call past its wait answers ``queued``.

**A refusal** (a file that cannot be kept, a check that fails) ends the request ``failed``, uncharged, with its key
freed, the chat this request made and the files it stored removed (:func:`drop`; a library file it only matched
stays), and the refusal kept on the row: the waiting call raises it (:func:`raised`), ``get_generation`` says it.
A job that died is ended the same way by the sweep (:func:`recover_lost`), or taken over by a retry with its key.

**Links** are whole only in the job's own arguments, gone with it. The claim's row keeps ``media``'s without what may
sign them (:func:`bare_link`), and hashes them whole: another link, a newly signed one too, is another request. An AI
app's file is kept and hashed by its ``file_id`` (:func:`payload_files`), so a retry whose signed links changed is the
same request. Every fetch goes through ``media_fetch`` (its SSRF guard, its sniff).
"""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from app.mcp.audit import bare_link
from app.mcp.errors import McpFailure, error_body
from app.models.post_generation import FAILED, PostGeneration

logger = logging.getLogger(__name__)

#: Most files one request brings, ``media`` and ``files`` together: a chat message's photos.
MAX_FILES = 10
#: Wall clock of one request's downloads and uploads.
FETCH_BUDGET_S = 120.0
#: The most a video without a plan cap may weigh.
VIDEO_CAP = 1024 * 1024 * 1024

URL, FILE, LIBRARY, DOCUMENT = "url", "file", "library", "document"
#: Most documents one request brings (``documents`` and document ``files``): a chat message's.
MAX_DOCUMENTS = 5
#: An AI app's file read as a document by its name (``files`` carry no sniffable type before the fetch).
_DOCUMENT_NAMES = (".pdf", ".docx", ".txt", ".md", ".markdown")
#: A chat document's refusals (``uploads.DOCUMENT_REFUSALS``) as the API's media codes; its words say which.
_DOCUMENT_CODES = {
    "chat_document_type": "unsupported_media_type", "chat_document_too_large": "too_large",
    "chat_document_too_many_pages": "too_large", "chat_document_too_long": "too_large",
    "chat_document_no_text": "unreadable_document", "chat_document_unreadable": "unreadable_document",
}
#: A chat photo's own refusals (``uploads.refuse``), as the media code the API documents.
_MEDIA_CODES = {
    "chat_photo_type": "unsupported_media_type", "chat_photo_too_large": "too_large",
    "chat_photo_too_many_pixels": "not_an_image", "chat_photo_too_many_frames": "not_an_image",
    "chat_photo_timeout": "not_an_image", "chat_photo_unreadable": "not_an_image",
}


# --------------------------------------------------------------------------- #
# What the caller gave
# --------------------------------------------------------------------------- #
def read_media(values: Optional[list[str]]) -> list[str]:
    """``media`` as given: web links and library ids (lower case), each once. Refuses any other value."""
    out: list[str] = []
    for n, raw in enumerate(values or (), start=1):
        value = raw.strip()
        if value.lower().startswith(("https://", "http://")):
            out.append(value)
            continue
        try:
            out.append(str(UUID(value)))
        except ValueError:
            raise McpFailure(
                f"media {n}: that is neither a web link nor a media library id.", code="not_a_web_url",
                media_failed={"field": "media", "n": n},
                hint="A file of this chat goes in `files`. In an app that passes none, describe it in `request` and "
                "attach it to the draft after (attach_media_from_chat).",
                hint_id="generation_media",
            ) from None
    return list(dict.fromkeys(out))


def read_documents(values: Optional[list[str]]) -> list[str]:
    """``documents`` as given: https links to PDF, DOCX, TXT or Markdown files, each once."""
    out: list[str] = []
    for n, raw in enumerate(values or (), start=1):
        value = raw.strip()
        if not value.lower().startswith(("https://", "http://")):
            raise McpFailure(
                f"documents {n}: that is not a web link to a document.", code="not_a_web_url",
                media_failed={"field": "documents", "n": n},
                hint="Give a public https:// link to the file, or send its text in `sources`.",
            )
        out.append(value)
    return list(dict.fromkeys(out))


def is_document_file(given: dict) -> bool:
    return str(given.get("name") or "").strip().lower().endswith(_DOCUMENT_NAMES)


def read_files(raw: Any) -> list[dict]:
    """An AI app's file params (``media_chat_ops``): each with its link, or refused as not received."""
    from app.mcp.media_chat_ops import NOT_RECEIVED, _download_url, _file_name, normalize_files

    out = []
    for n, item in enumerate(normalize_files(raw), start=1):
        url = _download_url(item)
        if url is None:
            raise McpFailure(
                f"files {n}: {NOT_RECEIVED}", code="file_not_received", media_failed={"field": "files", "n": n},
                hint="Describe it in `request` and attach it to the draft after (attach_media_from_chat).",
                hint_id="generation_media",
            )
        file_id = item.get("file_id")
        out.append({
            "url": url, "file_id": file_id.strip() if isinstance(file_id, str) else "", "name": _file_name(item),
        })
    return out


def payload_files(files: Optional[list[dict]]) -> list[str]:
    """What an AI app's files are known by: the app's own id, else the link without what signs it."""
    return [f["file_id"] or bare_link(f["url"]) for f in files or ()]


def payload_media(values: Optional[list[str]]) -> list[str]:
    """``media`` as the row keeps it: no link whole."""
    return [bare_link(v) if v.lower().startswith("http") else v for v in values or ()]


def items_of(params: dict) -> list[dict]:
    """The request's files in the order the turn gets them."""
    out = []
    for n, value in enumerate(params.get("media") or (), start=1):
        kind = URL if value.lower().startswith("http") else LIBRARY
        out.append({"kind": kind, "field": "media", "n": n, "value": value})
    for n, given in enumerate(params.get("files") or (), start=1):
        kind = DOCUMENT if is_document_file(given) else FILE
        out.append({"kind": kind, "field": "files", "n": n, "value": given["url"], "name": given.get("name")})
    for n, value in enumerate(params.get("documents") or (), start=1):
        out.append({"kind": DOCUMENT, "field": "documents", "n": n, "value": value})
    return out


def require_count(params: dict) -> None:
    from app.mcp.common import invalid_argument

    files = params.get("files") or ()
    document_files = sum(1 for f in files if is_document_file(f))
    documents = len(params.get("documents") or ()) + document_files
    if len(params.get("media") or ()) + len(files) - document_files > MAX_FILES:
        raise invalid_argument(f"media and files take at most {MAX_FILES} photos and videos together.")
    if documents > MAX_DOCUMENTS:
        raise invalid_argument(f"documents and document files take at most {MAX_DOCUMENTS} together.")


# --------------------------------------------------------------------------- #
# The call's half
# --------------------------------------------------------------------------- #
def launch(caller, claim, items: list[dict]) -> None:
    """Give a claimed request's files to the worker. Refuses a library id that is not the user's."""
    from app.mcp import ratelimit
    from app.mcp.generation_ops import _session
    from app.mcp.ratelimit import RateClass
    from app.services import media_library, post_generations
    from app.tasks.generation_media import fetch_and_start

    db = _session()
    try:
        for item in items:
            if item["kind"] == LIBRARY:
                try:
                    media_library.owned_asset(db, caller.user_id, UUID(item["value"]))
                except Exception as exc:
                    raise _told(item, exc) from exc
        ratelimit.take(caller.user_id, RateClass.MEDIA)
        if not post_generations.hold_media(db, claim.generation.id, claim.token):
            return  # another call's now: this one reads it
    finally:
        db.close()
    try:
        fetch_and_start.delay(str(claim.generation.id), claim.token.isoformat(), pack_caller(caller), items)
    except Exception as exc:
        raise McpFailure("Postory could not start this now. Try again in a minute.",
                         code="temporarily_unavailable") from exc


def raised(caller, generation_id: UUID) -> None:
    """Raise the refusal a request with files ended by before its turn, if it did."""
    from app.mcp.generation_ops import _owned, _session

    db = _session()
    try:
        body = refusal(_owned(db, caller, generation_id))
    finally:
        db.close()
    if body is not None:
        raise McpFailure(body.pop("message"), code=body.pop("code"), **body)


def refusal(row: PostGeneration) -> Optional[dict]:
    """The refusal a request with files ended by before its turn: ``{code, message, media_failed…}``."""
    body = (row.media or {}).get("refusal")
    return dict(body) if row.status == FAILED and isinstance(body, dict) else None


#: What of the caller the checks and the start read; the rest (a token's, a person's) stays out of the broker.
_CALLER = ("is_admin", "client_id", "plan", "pricing_link", "claude_host", "transport", "credential", "key_kind",
           "key_name", "is_app_reviewer")


def pack_caller(caller) -> dict:
    return {
        **{k: getattr(caller, k) for k in _CALLER}, "user_id": str(caller.user_id), "scopes": sorted(caller.scopes),
        "grant_id": str(caller.grant_id) if caller.grant_id else None,
    }


def unpack_caller(packed: dict):
    from app.mcp.auth import McpCaller

    return McpCaller(
        **{k: packed[k] for k in _CALLER if k in packed}, user_id=UUID(packed["user_id"]),
        scopes=frozenset(packed["scopes"]), grant_id=UUID(packed["grant_id"]) if packed.get("grant_id") else None,
    )


# --------------------------------------------------------------------------- #
# The job
# --------------------------------------------------------------------------- #
def run(generation_id: str, token: str, caller: dict, items: list[dict]) -> str:
    """Store the files, then start the turn (module docstring). A job delivered twice, or whose claim was
    taken over or ended, does nothing."""
    from app.mcp import links
    from app.mcp.generation_ops import _session
    from app.services import post_generations
    from app.services.feeds.studio import run_async
    from app.services.llm.local_ai_access import permissions
    from app.models.user import User

    who = unpack_caller(caller)
    links.begin_call(pricing_link=who.pricing_link)
    db = _session()
    try:
        fresh = post_generations.renew(db, UUID(generation_id), datetime.fromisoformat(token))
        if fresh is None:
            return "skipped"
        row = db.get(PostGeneration, UUID(generation_id))
        db.refresh(row)
        user = db.get(User, who.user_id)
        preferences = user.agent_preferences if user else None
        left_over = list((row.media or {}).get("stored") or [])
        params = stored_params(row)
        db.expunge(row)
    finally:
        db.close()
    with permissions(preferences):
        if left_over:  # an earlier job of this claim that died
            drop(who.user_id, left_over)
            _note(row.id, [])
        stored: list[dict] = []
        try:
            attachment_ids, document_ids = _store_all(who, row.id, items, stored)
        except Exception as exc:
            run_async(_refused(who, row, fresh, exc, [], stored))
            return "refused"
        return run_async(_dispatch(who, row, fresh, params, attachment_ids, stored, document_ids))


def stored_params(row: PostGeneration) -> dict:
    """The request as its claim kept it, typed as the tool gives it (its files apart)."""
    params = {k: v for k, v in (row.request or {}).items() if k not in ("media", "files", "documents")}
    if params.get("connection_ids"):
        params["connection_ids"] = [UUID(i) for i in params["connection_ids"]]
    if params.get("reply_to"):
        params["reply_to"] = UUID(params["reply_to"])
    return params


async def _dispatch(caller, row: PostGeneration, token: datetime, params: dict, attachment_ids: list[UUID],
                    stored: list[dict], document_ids: Optional[list[UUID]] = None) -> str:
    from app.mcp import generation_ops
    from app.services.post_generations import Claim

    made: list[str] = []
    try:
        run_ = generation_ops._prepare(caller, params, row, token, attachment_ids=attachment_ids,
                                       document_ids=document_ids or ())
        started = await generation_ops._start(caller, params, Claim(row, True, token), run_, made)
    except Exception as exc:
        await _refused(caller, row, token, exc, made, stored)
        return "refused"
    logger.info("[GENERATION] started with files generation=%s files=%d", row.id, len(attachment_ids))
    return "started" if started else "skipped"


async def _refused(caller, row: PostGeneration, token: datetime, exc: Exception, made: list[str],
                   stored: list[dict]) -> None:
    """The request's end before its turn (module docstring); a turn that may be in the queue is left to run."""
    from app.services.adk_session import delete_session

    body = error_body(exc)
    if body.get("code") == "internal_error":
        logger.error("[GENERATION] its files failed generation=%s", row.id, exc_info=exc,
                     extra={"failure_kind": "generation_media_error"})
    if not _end(row, token, body):
        return
    for session_id in made:
        await delete_session(caller.user_id, session_id)
    await _drop(caller.user_id, stored)


def _end(row: PostGeneration, token: datetime, body: dict) -> bool:
    from app.mcp.generation_ops import _session
    from app.services import post_generations

    db = _session()
    try:
        return not post_generations.turn_exists(db, row) and post_generations.refuse(
            db, row.id, str(body.get("code") or "internal_error")[:64], body=body, token=token)
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Storing
# --------------------------------------------------------------------------- #
def _store_all(caller, generation_id: UUID, items: list[dict], stored: list[dict]) -> tuple[list[UUID], list[UUID]]:
    """The chat attachments of ``items``, in order — ``(photos and videos, documents)``; ``stored`` grows as they
    are made, on the row too."""
    from app.mcp.gates import require_writer
    from app.mcp.generation_ops import _session

    deadline = time.monotonic() + FETCH_BUDGET_S
    out: list[UUID] = []
    documents: list[UUID] = []
    db = _session()
    try:
        for item in items:
            user = require_writer(db, caller)
            try:
                made = _store(db, user, generation_id, item, stored, deadline)
            except Exception as exc:
                db.rollback()
                raise _told(item, exc) from exc
            (documents if item["kind"] == DOCUMENT else out).append(made)
    finally:
        db.close()
    return list(dict.fromkeys(out)), list(dict.fromkeys(documents))


def _store(db, user, generation_id: UUID, item: dict, stored: list[dict], deadline: float) -> UUID:
    from app.services.chat_attachments import library

    if item["kind"] == LIBRARY:
        attachment_id = library.from_library(db, user, UUID(item["value"])).id
        db.commit()
        _record(generation_id, stored, attachment=str(attachment_id))
        return attachment_id
    db.commit()  # nothing held while the file comes
    if item["kind"] == DOCUMENT:
        return _store_document(db, user, generation_id, item, stored, deadline)
    fetched = _fetch(user, item["value"], deadline)
    try:
        if fetched.media_type == "video":
            return _store_video(db, user, generation_id, item, fetched, stored, deadline)
        return _store_image(db, user, generation_id, fetched, stored)
    finally:
        fetched.close()


def _fetch(user, url: str, deadline: float):
    from app.mcp import media_fetch
    from app.services import plan_limits

    left = deadline - time.monotonic()
    if left < 1:
        raise McpFailure("The files took too long to download.", code="too_large",
                         hint="Send fewer or smaller files.")
    return media_fetch.fetch_media(
        url, video_max_bytes=plan_limits.video_size_limit(user) or VIDEO_CAP, deadline_s=left,
    )


def _store_image(db, user, generation_id: UUID, fetched, stored: list[dict]) -> UUID:
    """The web's chat upload, its PUT ours (``chat_attachments.uploads``)."""
    from app.models.chat_attachment import ChatAttachment
    from app.services import r2_storage
    from app.services.chat_attachments import uploads

    started = uploads.request_upload(db, user, f"photo.{fetched.ext}", fetched.mime, fetched.size)
    attachment_id = started["attachment_id"]
    _record(generation_id, stored, attachment=str(attachment_id), new=True)
    incoming = db.get(ChatAttachment, attachment_id).incoming_key
    db.commit()
    r2_storage.upload_bytes(incoming, fetched.data, fetched.mime)
    return uploads.confirm_upload(db, user, attachment_id).id


def _store_document(db, user, generation_id: UUID, item: dict, stored: list[dict], deadline: float) -> UUID:
    """The web chat's document upload, its PUT ours: its text read at the confirm."""
    from app.mcp import media_fetch
    from app.models.chat_attachment import ChatAttachment
    from app.services import r2_storage
    from app.services.chat_attachments import uploads
    from app.services.chat_attachments.documents import DOCUMENT_EXTENSIONS

    left = deadline - time.monotonic()
    if left < 1:
        raise McpFailure("The files took too long to download.", code="too_large", hint="Send fewer or smaller files.")
    data, mime = media_fetch.fetch_document(item["value"], deadline_s=left)
    name = str(item.get("name") or "").strip() or item["value"].split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    name = name[:200] or f"document.{DOCUMENT_EXTENSIONS[mime]}"
    started = uploads.request_upload(db, user, name, mime, len(data))
    attachment_id = started["attachment_id"]
    _record(generation_id, stored, attachment=str(attachment_id), new=True)
    incoming = db.get(ChatAttachment, attachment_id).incoming_key
    db.commit()
    r2_storage.upload_bytes(incoming, data, mime)
    return uploads.confirm_upload(db, user, attachment_id).id


def _store_video(db, user, generation_id: UUID, item: dict, fetched, stored: list[dict], deadline: float) -> UUID:
    """The web's library upload (its duplicates by MD5, its room), its PUT ours, then the chat's link to it."""
    from app.models.media_asset import MediaAsset
    from app.services import media_library_uploads as uploads
    from app.services import r2_storage
    from app.services.chat_attachments import library
    from app.services.posts.media_claim import DeadlineReader
    from app.services.posts.media_from_url import _safe_file_name

    digest = hashlib.md5(usedforsecurity=False)
    fetched.file.seek(0)
    while chunk := fetched.file.read(1024 * 1024):
        digest.update(chunk)
    fetched.file.seek(0)
    md5 = digest.hexdigest()
    name = _safe_file_name(item.get("name"), item["value"], fetched.ext, fallback="video")
    # `original` too: a multipart object's ETag is not its MD5, so the next upload of it is known by this.
    started = uploads.request_upload(db, user, name, fetched.mime, fetched.size, content_md5=md5,
                                     original=(md5, fetched.size), keep=False, source="chat")
    twin = started.get("duplicate")
    if twin is not None:
        asset_id = twin.id
    else:
        asset_id = started["asset_id"]
        _record(generation_id, stored, asset=str(asset_id))
        key = db.get(MediaAsset, asset_id).r2_key
        db.commit()
        r2_storage.upload_fileobj(key, DeadlineReader(fetched.file, max(deadline, time.monotonic() + 30)),
                                  fetched.mime)
        asset, _ = uploads.confirm_upload(db, user, asset_id)
        asset_id = asset.id
    attachment_id = library.from_library(db, user, asset_id).id
    db.commit()
    _record(generation_id, stored, attachment=str(attachment_id))
    return attachment_id


def _record(generation_id: UUID, stored: list[dict], **entry: Any) -> None:
    """Keep what was just made before it is used, so a job that dies leaves nothing unknown."""
    stored.append(entry)
    _note(generation_id, stored)


def _note(generation_id: UUID, stored: list[dict]) -> None:
    from app.mcp.generation_ops import _session
    from app.services import post_generations

    db = _session()
    try:
        post_generations.note_stored(db, generation_id, stored)
    finally:
        db.close()


def _told(item: dict, exc: Exception) -> McpFailure:
    """``exc`` as the refusal of the file ``item``: the media code, and which file. Never its link."""
    from app.mcp import media_chat_ops
    from app.services.posts.media_claim import STORAGE_ERRORS, storage_unavailable

    if isinstance(exc, STORAGE_ERRORS):
        exc = storage_unavailable("generation")
    body = error_body(exc)
    code = str(body.pop("code", None) or "internal_error")
    message = str(body.pop("message", ""))
    if code == "internal_error":
        logger.error("[GENERATION] a file failed kind=%s", item["kind"], exc_info=exc,
                     extra={"failure_kind": "generation_media_error"})
    elif item["kind"] == LIBRARY and code == "not_found":
        code, message = "media_not_found", "no file of this user's media library has that id."
    elif item["kind"] == FILE and code in ("unreachable_url", "private_address", "not_an_image"):
        told = media_chat_ops._failed(item["n"], exc)
        code, message = told["code"], told["message"]
        body.pop("hint", None)
        body.pop("hint_id", None)
    code = _MEDIA_CODES.get(code, _DOCUMENT_CODES.get(code, code))
    return McpFailure(f"{item['field']} {item['n']}: {message}", code=code,
                      **{**body, "media_failed": {"field": item["field"], "n": item["n"]}})


# --------------------------------------------------------------------------- #
# What a refusal takes back
# --------------------------------------------------------------------------- #
def drop(user_id: UUID, stored: list[dict]) -> None:
    from app.services.feeds.studio import run_async

    run_async(_drop(user_id, stored))


async def _drop(user_id: UUID, stored: list[dict], lease_token: Optional[str] = None) -> None:
    """Remove what a request stored: its chat attachments, and a library file only when the request made
    it and nothing else uses it. Best effort: what is left is an unsent chat file, swept a day later.
    ``lease_token``: the chat's edit lease, held by the caller."""
    from app.mcp.generation_ops import _session
    from app.services.chat_attachments import removal

    db = _session()
    try:
        assets = _made_assets(db, user_id, stored)
        for attachment_id in _held(db, user_id, _ids(stored, "attachment")):
            try:
                await removal.delete_photo(db, user_id, attachment_id, lease_token=lease_token)
            except Exception:  # noqa: BLE001 - the others still go
                db.rollback()
                logger.warning("[GENERATION] a chat file was not removed", exc_info=True)
        for asset_id in assets:
            try:
                _drop_asset(db, user_id, asset_id)
            except Exception:  # noqa: BLE001
                db.rollback()
                logger.warning("[GENERATION] a library file was not removed", exc_info=True)
    finally:
        db.close()


def _held(db, user_id: UUID, attachment_ids: list[UUID]) -> list[UUID]:
    """Those of ``attachment_ids`` not removed yet, in order."""
    from app.models.chat_attachment import ChatAttachment

    held = {i for (i,) in db.query(ChatAttachment.id).filter(
        ChatAttachment.id.in_(attachment_ids), ChatAttachment.user_id == user_id, ChatAttachment.status != "removed")}
    db.commit()
    return [i for i in attachment_ids if i in held]


def _ids(stored: list[dict], key: str) -> list[UUID]:
    return [UUID(entry[key]) for entry in stored if entry.get(key)]


def _made_assets(db, user_id: UUID, stored: list[dict]) -> list[UUID]:
    """The library files the request made: a video's own, and the one a new chat photo's confirm added
    (a photo that matched a library file is newer than it)."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset

    new = [UUID(e["attachment"]) for e in stored if e.get("new") and e.get("attachment")]
    photos = db.query(MediaAsset.id).join(ChatAttachment, ChatAttachment.source_asset_id == MediaAsset.id).filter(
        ChatAttachment.id.in_(new), ChatAttachment.user_id == user_id,
        MediaAsset.user_id == user_id, MediaAsset.created_at >= ChatAttachment.created_at,
    ).all() if new else []
    out = list(dict.fromkeys([*_ids(stored, "asset"), *(i for (i,) in photos)]))
    db.commit()
    return out


def _drop_asset(db, user_id: UUID, asset_id: UUID) -> None:
    """Delete a library file the request made, decided under the library's lock and the file's row lock on what
    holds it now: kept by the user, or used by a chat photo (and, in ``delete_asset``, a post, an element or
    a skill), it stays."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.services import media_library

    media_library._lock_library(db, user_id)  # an attach of it waits for this transaction
    asset = db.query(MediaAsset).filter(
        MediaAsset.id == asset_id, MediaAsset.user_id == user_id, MediaAsset.deleted_at.is_(None),
    ).with_for_update().populate_existing().first()
    used = db.query(ChatAttachment.id).filter(
        ChatAttachment.source_asset_id == asset_id, ChatAttachment.status != "removed").first()
    if asset is None or asset.keep_in_library or used is not None:
        db.commit()
        return
    media_library.delete_asset(db, user_id, asset_id)  # one a post, an element or a skill uses stays


def recover_lost() -> int:
    """End the requests whose job died before their turn was queued (the 15 s sweep): ``not_started``,
    uncharged, their key freed, the chat they made and their files removed."""
    from app.mcp.generation_ops import _session
    from app.services import post_generations
    from app.services.feeds.studio import run_async

    db = _session()
    try:
        lost = [
            (row.id, row.user_id, list((row.media or {}).get("stored") or []), row.parent_id is None)
            for row in post_generations.lost_media(db) if post_generations.lose(db, row)
        ]
    finally:
        db.close()
    for generation_id, user_id, stored, own_chat in lost:
        logger.warning("[GENERATION] a request's files job was lost generation=%s", generation_id)
        run_async(_clear(user_id, str(generation_id) if own_chat else None, stored))
    return len(lost)


async def _clear(user_id: UUID, session_id: Optional[str], stored: list[dict]) -> None:
    """The chat a request made (``session_id``) with every file sent into it, and what it stored."""
    from app.services.adk_session import delete_session, get_session
    from app.services.loop_safe_locks import run_off_loop

    if session_id is not None:
        if await get_session(user_id, session_id, with_events=False) is not None:
            await delete_session(user_id, session_id)
        await run_off_loop(_purge, user_id, session_id)
    await _drop(user_id, stored)


def _purge(user_id: UUID, session_id: str) -> None:
    from app.mcp.generation_ops import _session
    from app.services.chat_attachments.removal import purge_session_photos

    db = _session()
    try:
        purge_session_photos(db, user_id, session_id)
    finally:
        db.close()


async def clear_refused(generation_id: UUID, session_id: str) -> None:
    """Once, right after the turn of a run refused before it did anything (``post_generations.undone``) let go
    of the chat's slot: under that chat's edit lease, what the run stored goes and, when it made the chat, the
    chat. Anything in the chat after that turn — a turn, a message or state written, a photo sent — or a lease
    held by another, or a step that fails, leaves the rest as it is: a file or a chat left over is harmless.
    Never raises."""
    from app.services.loop_safe_locks import run_off_loop
    from app.services.session_edit_lease import async_session_edit_lease

    try:
        found = await run_off_loop(_undone_run, generation_id, session_id)
        if found is None:
            return
        user_id, own, stored = found
        async with async_session_edit_lease(user_id, session_id) as token:
            if await _touched(user_id, session_id, generation_id):
                logger.info("[GENERATION] a refused run's chat was used since; left generation=%s", generation_id)
                return
            if own:
                await _clear(user_id, session_id, stored)
            else:
                await _drop(user_id, stored, lease_token=token)
    except Exception:  # noqa: BLE001 - left over, harmless
        logger.warning("[GENERATION] a refused run's chat or files were left generation=%s", generation_id,
                       exc_info=True)


def _undone_run(generation_id: UUID, session_id: str) -> Optional[tuple[UUID, bool, list[dict]]]:
    """``(user, whether it made the chat, its stored files)`` of an undone run, else None."""
    from app.mcp.generation_ops import _session
    from app.services import post_generations

    db = _session()
    try:
        row = db.get(PostGeneration, generation_id)
        if row is None or not post_generations.undone(row):
            return None
        own = row.parent_id is None and session_id == str(row.id)
        return row.user_id, own, list((row.media or {}).get("stored") or [])
    finally:
        db.close()


async def _touched(user_id: UUID, session_id: str, generation_id: UUID) -> bool:
    """Whether anything happened in the chat after the refused run's turn ended (read under its lease).
    An unknown time counts as something."""
    from app.services.adk_session import get_session
    from app.services.loop_safe_locks import run_off_loop

    ended = await run_off_loop(_ended, generation_id)
    session = await get_session(user_id, session_id, with_events=False)
    if session is not None:
        written = getattr(session, "last_update_time", None)
        if not isinstance(written, (int, float)) or written > ended:
            return True
    return await run_off_loop(_used_since, user_id, session_id, generation_id)


def _ended(generation_id: UUID) -> float:
    from app.mcp.generation_ops import _session

    db = _session()
    try:
        return db.get(PostGeneration, generation_id).finished_at.timestamp()
    finally:
        db.close()


def _used_since(user_id: UUID, session_id: str, generation_id: UUID) -> bool:
    """Another turn of the chat since the run was claimed, or a photo sent into it after the run ended."""
    from app.mcp.generation_ops import _session
    from app.models.agent_request import AgentRequest
    from app.models.chat_attachment import ChatAttachment

    db = _session()
    try:
        row = db.get(PostGeneration, generation_id)
        turn = db.query(AgentRequest.id).filter(
            AgentRequest.user_id == user_id, AgentRequest.session_id == session_id,
            AgentRequest.task_id.is_distinct_from(row.task_id), AgentRequest.created_at > row.claimed_at,
        ).first()
        sent = db.query(ChatAttachment.id).filter(
            ChatAttachment.user_id == user_id, ChatAttachment.session_id == session_id,
            ChatAttachment.sent_at > row.finished_at,
        ).first()
        return turn is not None or sent is not None
    finally:
        db.close()


__all__ = [
    "MAX_DOCUMENTS", "MAX_FILES", "clear_refused", "drop", "items_of", "launch", "payload_files", "payload_media", "raised",
    "read_documents", "read_files", "read_media", "recover_lost", "refusal", "require_count", "run",
]
