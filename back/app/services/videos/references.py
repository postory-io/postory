"""The reference videos and reference audio of an AI video: clips a model that takes one follows,
and sound it follows (a beat, a voice, a song — Seedance 2.x).

A reference is ``{"kind": "library" | "post_media" | "chat_video", "id": <uuid>}``: a library
video, a post's video or a chat's video (``chat_attachments``, its length read from its library
file). Only a model with ``takes_reference_video`` (Seedance 2.x) takes them, at most its
``max_reference_videos``, ``max_reference_seconds`` long together (``models.validate_references``).
An ``@slug`` element in the words brings its library videos too, after the request's own
(``videos.element_refs``).

Reference audio is the same ``{kind, id}`` (``library``, ``post_media`` or ``chat_audio``: an audio file sent in the
chat, a link to its library original), checked by
:func:`validate` with ``media="audio"`` (``reference_not_audio``), its length read from the file and sent the same way
(:func:`urls`); a model takes it only beside a reference photo or video (``models.validate_reference_audio``).

* :func:`validate` — the request's check: each the caller's live video with a known length
  (422 ``reference_unavailable``, ``reference_not_video``); the lengths price the clip.
* :func:`urls` — the worker's: each re-read as still live, then a presigned R2 GET URL
  (:data:`URL_EXPIRES_S`) — OpenRouter fetches only HTTPS URLs (a data URL is refused),
  so on a local stack, whose MinIO answers ``http://`` and is out of a provider's reach, the
  file goes on fal's storage and its public HTTPS URL is sent (:func:`public_url`).
* A copy whose AI for that provider goes through Postory Cloud sends every file through the cloud instead
  (:func:`hosted`, ``ai_access.cloud_file``): the cloud's AI reads no address but the ones it made for the
  account's own files, whatever its own storage serves.
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Sequence

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services.media_types import extension_for
from app.services.videos.generate import VideoFailure

logger = logging.getLogger(__name__)

LIBRARY = "library"
POST_MEDIA = "post_media"
CHAT_VIDEO = "chat_video"
#: An audio file sent in the chat: a link to its library original, its length read from there.
CHAT_AUDIO = "chat_audio"
KINDS = (LIBRARY, POST_MEDIA, CHAT_VIDEO)
#: Where a reference audio can be: Media, a post and the chat.
AUDIO_KINDS = (LIBRARY, POST_MEDIA, CHAT_AUDIO)
#: The audio Seedance reads: MP3 and WAV (M4A and OGG/Opus 400 "audio format … not valid").
AUDIO_MIMES = frozenset({"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"})
#: The refusal of a file of another type, by the type asked for.
_NOT_THIS = {"video": "reference_not_video", "audio": "reference_not_audio"}
#: A presigned reference URL lives this long: past a submit and the provider's fetch.
URL_EXPIRES_S = 2 * 3600


@dataclass(frozen=True)
class VideoRef:
    kind: str
    id: uuid.UUID
    #: Its length (s), once read (:func:`validate`).
    seconds: Optional[float] = None
    #: An audio's file name, once read (a card says which sound it follows).
    name: Optional[str] = None
    #: Where in the clip the reference starts (s): a continued clip longer than the model follows is sent as its
    #: last ``seconds`` only ("…"), cut at the submit.
    start: Optional[float] = None

    def as_json(self) -> dict:
        return {"kind": self.kind, "id": str(self.id),
                **({"seconds": round(float(self.seconds), 3)} if self.seconds is not None else {}),
                **({"name": self.name} if self.name else {}),
                **({"start": round(float(self.start), 3)} if self.start else {})}


@dataclass(frozen=True)
class Source:
    r2_key: str
    seconds: Optional[float]
    #: ``image``, ``video`` or ``audio``.
    media_type: str = "video"
    mime_type: str = ""
    name: str = ""
    #: The picture's size in pixels, when its row knows it (an edit names the first clip's shape by it).
    width: Optional[int] = None
    height: Optional[int] = None
    #: Its library file's ``source`` ("ai" for an AI-made one), when it has one: an edit of AI clips stays "ai".
    origin: Optional[str] = None


def _refuse(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": code})


def _field(item: Any, name: str):
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def once(refs: Iterable[VideoRef]) -> list[VideoRef]:
    """Each clip once, the first that named it."""
    out: list[VideoRef] = []
    for ref in refs:
        if all((r.kind, r.id) != (ref.kind, ref.id) for r in out):
            out.append(ref)
    return out


def parse(items: Optional[Iterable[Any]], kinds: Sequence[str] = KINDS) -> list[VideoRef]:
    """``[{kind, id}]`` (dicts or objects), each once; a malformed one (or a kind not in ``kinds``) is 422
    ``reference_unavailable``."""
    out: list[VideoRef] = []
    for item in items or ():
        kind = _field(item, "kind")
        try:
            ref_id = uuid.UUID(str(_field(item, "id")))
        except (TypeError, ValueError):
            raise _refuse("reference_unavailable") from None
        if kind not in kinds:
            raise _refuse("reference_unavailable")
        out.append(VideoRef(kind, ref_id))
    return once(out)


def stored(rows: Optional[list]) -> list[VideoRef]:
    """The row's ``reference_videos`` back as :class:`VideoRef` (written by :func:`VideoRef.as_json`)."""
    return [VideoRef(r["kind"], uuid.UUID(r["id"]), r.get("seconds"), r.get("name"), r.get("start"))
            for r in rows or [] if isinstance(r, dict)]


def _alive(expires_at: Optional[datetime], now: datetime) -> bool:
    return expires_at is None or expires_at > now


def _library(db: Session, user_id, asset_id) -> Optional[MediaAsset]:
    from app.services.media_library import _live

    return _live(db, user_id).filter(MediaAsset.id == asset_id).first()


def _source(db: Session, user_id, ref: VideoRef, now: datetime) -> Optional[Source]:
    """The caller's live file, or None."""
    if ref.kind == LIBRARY:
        asset = _library(db, user_id, ref.id)
        if asset is None:
            return None
        return Source(asset.r2_key, asset.duration_seconds, asset.media_type, asset.mime_type or "", asset.file_name or "",
                      asset.width, asset.height, asset.source)
    if ref.kind == POST_MEDIA:
        media = db.query(PostMedia).filter(PostMedia.id == ref.id, PostMedia.user_id == user_id).first()
        if media is None or media.status != "uploaded" or not _alive(media.expires_at, now):
            return None
        origin = None
        if media.asset_id is not None:
            linked = db.get(MediaAsset, media.asset_id)
            origin = linked.source if linked is not None else None
        return Source(media.r2_key, media.duration_seconds, media.media_type, media.mime_type or "", media.file_name or "",
                      media.width, media.height, origin)
    row = db.query(ChatAttachment).filter(ChatAttachment.id == ref.id, ChatAttachment.user_id == user_id).first()
    if row is None or row.status != "uploaded" or not _alive(row.expires_at, now):
        return None
    mime = row.mime_type or ""
    kind = "video" if mime.startswith("video/") else "audio" if mime.startswith("audio/") else "image"
    if kind == "image":
        return Source(row.r2_key, None, "image", mime)
    # A chat's video or audio keeps no length of its own: its library file's (an AI video always has one).
    asset = db.get(MediaAsset, row.source_asset_id) if row.source_asset_id is not None else None
    return Source(row.r2_key, asset.duration_seconds if asset is not None else None, kind, mime,
                  (asset.file_name or "") if asset is not None and kind == "audio" else "", row.width, row.height,
                  asset.source if asset is not None else None)


def _measured(db: Session, user_id, ref: VideoRef) -> Optional[float]:
    """The length of an audio used before the worker read it (just sent or uploaded), read now and kept on its library
    file; None when it cannot be read."""
    from app.services import media_audio

    asset_id = db.query(ChatAttachment.source_asset_id).filter(
        ChatAttachment.id == ref.id, ChatAttachment.user_id == user_id).scalar() if ref.kind == CHAT_AUDIO else ref.id
    if asset_id is None:
        return None
    try:
        return media_audio.store_audio_facts(db, "media" if ref.kind == POST_MEDIA else "asset", asset_id)
    except Exception:  # noqa: BLE001 - storage down: the length stays unknown
        logger.warning("Reference audio %s: its length not read", ref.id, exc_info=True)
        return None


def validate(db: Session, user_id, refs: Sequence[VideoRef], media: str = "video", *,
             any_format: bool = False) -> list[VideoRef]:
    """The request's check: ``refs`` with their lengths. 422 ``reference_unavailable`` (not the
    caller's live file, or its length unknown), ``reference_not_video`` / ``reference_not_audio`` (another type
    than ``media``), ``reference_audio_format`` (an audio the model cannot read, :data:`AUDIO_MIMES`; ``any_format``:
    any audio, for ffmpeg reads them all — an edit's sound track)."""
    now = datetime.now(timezone.utc)
    out: list[VideoRef] = []
    for ref in refs:
        source = _source(db, user_id, ref, now)
        if source is None:
            raise _refuse("reference_unavailable")
        if source.media_type != media:
            raise _refuse(_NOT_THIS[media])
        if media == "audio" and not any_format and source.mime_type not in AUDIO_MIMES:
            raise _refuse("reference_audio_format")
        seconds = source.seconds or (_measured(db, user_id, ref) if media == "audio" else None)
        if not seconds or seconds <= 0:
            raise _refuse("reference_unavailable")
        out.append(VideoRef(ref.kind, ref.id, float(seconds),
                            (source.name or None) if media == "audio" else None))
    return out


def hosted(path: str, mime: str, provider: str = "openrouter", name: str = "") -> str:
    """A file only this server holds, where ``provider`` (``openrouter`` or ``fal``) can fetch it: through Postory
    Cloud when that provider's AI goes there, or when no fal key here can put it on fal's storage
    (``ai_access.cloud_files``); else on fal's storage. ``VideoFailure``: ``video_too_large`` (past the cloud
    account's size cap), ``storage_unavailable``, ``provider_error``, ``provider_unavailable`` or fal's own code."""
    from app.services import ai_access
    from app.services.videos import fal

    if not ai_access.cloud_files(provider):
        return fal.upload(path, mime)
    from app.services.cloud_link import client

    try:
        return ai_access.cloud_file(path, mime, name or os.path.basename(path))
    except LookupError:
        raise VideoFailure("provider_unavailable") from None
    except client.Refused as no:
        logger.error("AI video: Postory Cloud refused a file for the AI (%s %s)", no.status, no.code,
                     extra={"failure_kind": "ai_video_reference"})
        if no.status == 413:
            raise VideoFailure("video_too_large") from None
        if no.code == client.FILE_STUCK:
            raise VideoFailure("storage_unavailable") from None
        raise VideoFailure("provider_unavailable" if no.code == client.KEY_REFUSED else "request_rejected") from None
    except client.Unreachable:
        logger.error("AI video: Postory Cloud is unreachable for a file", extra={"failure_kind": "ai_video_reference"})
        raise VideoFailure("provider_error") from None


def staged_url(user_id, path: str, provider: str = "openrouter", name: str = "") -> str:
    """The MP4 at ``path`` where ``provider`` can fetch it for an hour: a staging key (the bucket expires it) as a
    presigned HTTPS URL; through Postory Cloud, or on a local stack, whose MinIO is http, :func:`hosted`. Raises
    storage's own error, or ``VideoFailure``."""
    from app.services import ai_access, r2_storage

    if ai_access.through_cloud(provider):
        return hosted(path, "video/mp4", provider, name)
    key = r2_storage.staging_key(user_id, f"video-ref-{uuid.uuid4()}.mp4")
    with open(path, "rb") as fh:
        r2_storage.upload_fileobj(key, fh, "video/mp4")
    url = r2_storage.generate_presigned_get_url(key, expires_in=URL_EXPIRES_S)
    return url if url.startswith("https://") else hosted(path, "video/mp4", provider, name)


def _tail(user_id, url: str, start: float, seconds: float) -> str:
    """The clip at ``url`` from ``start`` for ``seconds``, re-encoded, at most 1080p (a reference only guides the
    model), into a staging key the bucket expires after an hour, as a presigned HTTPS URL (on a local stack, whose MinIO is http, the
    cut on fal's storage). ``VideoFailure`` ``storage_unavailable``
    when it cannot be cut or kept."""
    import subprocess
    import tempfile

    from app.services.videos import encode

    with tempfile.TemporaryDirectory() as tmp:
        cut = f"{tmp}/tail.mp4"
        try:
            with encode.one_at_a_time():
                subprocess.run(["ffmpeg", "-v", "error", "-y", *encode.READ, "-ss", f"{start:.3f}", "-f", "mov", "-i", url,
                                "-t", f"{seconds:.3f}", "-vf", encode.within(1920), *encode.H264, "-crf", "18",
                                "-c:a", "aac", "-movflags", "+faststart", cut], check=True, capture_output=True,
                               timeout=180)
            return staged_url(user_id, cut, name=f"AI input - end of a clip ({seconds:.0f} s).mp4")
        except VideoFailure:
            raise
        except Exception as exc:  # noqa: BLE001 - ffmpeg or storage
            logger.error("AI video: the continued clip's last %.1f s could not be cut: %s", seconds,
                         type(exc).__name__, extra={"failure_kind": "ai_video_reference"})
            raise VideoFailure("storage_unavailable") from exc


def tail_of(ref: VideoRef, most: float) -> VideoRef:
    """``ref`` (its seconds read) as its last ``most`` seconds when it runs past ``most`` and the slack, else as it
    is: Seedance follows 15 s of reference video, and a continuation needs only where the clip ends."""
    from app.services.videos.models import REFERENCE_VIDEO_SLACK

    if ref.seconds is None or float(ref.seconds) <= most + REFERENCE_VIDEO_SLACK:
        return ref
    return VideoRef(ref.kind, ref.id, float(most), ref.name, round(float(ref.seconds) - most, 3))


def shape(db: Session, user_id, ref: VideoRef) -> tuple[Optional[int], Optional[int]]:
    """The live clip's picture size ``(width, height)`` when its row knows it (a continued clip keeps its shape)."""
    source = _source(db, user_id, ref, datetime.now(timezone.utc))
    return (source.width, source.height) if source is not None else (None, None)


def sources(db: Session, user_id, refs: Sequence[VideoRef], media: str = "video") -> list[Source]:
    """Each reference re-read as the user's live ``media`` file, in the order given (an edit's, ``videos.edit``).
    ``VideoFailure`` ``reference_unavailable`` for one that is gone or of another type."""
    now = datetime.now(timezone.utc)
    out: list[Source] = []
    for ref in refs:
        source = _source(db, user_id, ref, now)
        if source is None or source.media_type != media:
            raise VideoFailure("reference_unavailable")
        out.append(source)
    return out


def public_url(source: Source, provider: str = "openrouter") -> str:
    """A URL ``provider`` can fetch: the file's presigned HTTPS URL, else (through Postory Cloud, or a local MinIO's
    ``http://``) the file put where it can (:func:`hosted`). ``VideoFailure`` ``storage_unavailable``, or
    :func:`hosted`'s."""
    import tempfile

    from app.services import ai_access, r2_storage

    if not ai_access.through_cloud(provider):
        try:
            url = r2_storage.generate_presigned_get_url(source.r2_key, expires_in=URL_EXPIRES_S)
        except Exception as exc:  # noqa: BLE001 - storage unconfigured
            raise VideoFailure("storage_unavailable") from exc
        if url.startswith("https://"):
            return url
    fd, path = tempfile.mkstemp(prefix="ref-src-", suffix=f".{extension_for(source.mime_type)}")
    os.close(fd)
    try:
        try:
            with open(path, "wb") as fh:
                r2_storage.download_fileobj(source.r2_key, fh)
        except Exception as exc:  # noqa: BLE001 - storage down or the object gone
            raise VideoFailure("storage_unavailable") from exc
        return hosted(path, source.mime_type or "video/mp4", provider, source.name or os.path.basename(source.r2_key))
    finally:
        os.unlink(path)


def urls(db: Session, user_id, refs: Sequence[VideoRef], media: str = "video") -> list[str]:
    """The worker's: each reference re-read as the user's live ``media`` file, as an HTTPS URL (:func:`public_url`).
    ``VideoFailure``: ``reference_unavailable`` (gone), ``storage_unavailable`` (storage unconfigured)."""
    from app.services import r2_storage

    now = datetime.now(timezone.utc)
    keys = []
    for ref in refs:
        source = _source(db, user_id, ref, now)
        if source is None or source.media_type != media:
            raise VideoFailure("reference_unavailable")
        keys.append((source, ref))
    db.rollback()  # nothing open across storage
    out = []
    for source, ref in keys:
        if not ref.start:
            out.append(public_url(source))
            continue
        try:
            url = r2_storage.generate_presigned_get_url(source.r2_key, expires_in=URL_EXPIRES_S)
        except Exception as exc:  # noqa: BLE001 - storage unconfigured
            raise VideoFailure("storage_unavailable") from exc
        out.append(_tail(user_id, url, float(ref.start), float(ref.seconds or 0)))
    return out


__all__ = ["AUDIO_KINDS", "AUDIO_MIMES", "CHAT_AUDIO", "CHAT_VIDEO", "KINDS", "LIBRARY", "POST_MEDIA", "URL_EXPIRES_S", "VideoRef", "hosted",
           "once", "parse", "public_url", "shape", "sources", "staged_url", "stored", "urls", "validate"]
