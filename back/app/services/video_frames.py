"""A still of a video at a moment: "Save frame".

:func:`grab` decodes the one frame a player shows at ``at_seconds`` — the last frame whose time is not after it —
from the stored file's own URL (HTTP ranges: only the bytes from the keyframe before it), turned upright by the
file's rotation, as a PNG (a JPEG when the PNG is past ``max_bytes``). The app's button takes the frame in the
browser first and calls the server only when the browser could not; the agent, MCP and API call it always.

:func:`frame_to_chat` and :func:`frame_to_temporary` make it an unsent chat photo with no library file (the
composer's tile, an input of the next generation): the sweep deletes it a day later, or 30 days after a chat took it
(``binding.TEMPORARY_PHOTO_DAYS``). Only an ask to keep it makes it a file of the user's media library
(:func:`frame_to_library`): a still cut on the way to the next clip only littered it ("…").
All read the source by the user's own row, never a URL from the caller.
"""

from __future__ import annotations

import io
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

#: A chat photo's cap (``chat_attachments.uploads.MAX_IMAGE_SIZE``): a bigger PNG goes out as a JPEG.
DEFAULT_MAX_BYTES = 8 * 1024 * 1024
#: How long the decoder waits on storage for one read, in seconds.
READ_TIMEOUT_S = 20.0

#: What one grab may decode. A file says nothing true of itself: its declared size and length are the uploader's
#: words, and one keyframe followed by millions of empty frames, or a picture of a billion pixels, would hold a
#: request thread and every core for as long as it likes. Past a limit the frame is unreadable.
MAX_DECODE_FRAMES = 3000  # frames from the keyframe before the moment: 50 s of a 60 fps video with no keyframe
DECODE_DEADLINE_S = 20.0
MAX_FRAME_PIXELS = 40_000_000  # ``images.generate.MAX_PIXELS``: past 8K
DECODE_THREADS = 2


class FrameRefused(Exception):
    """A frame that cannot be taken: ``code`` says why (``video_not_found``, ``frame_time_out_of_range``,
    ``frame_unreadable``)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Frame:
    data: bytes
    mime_type: str
    width: int
    height: int
    #: The time of the frame taken (at or just before the one asked).
    at_seconds: float


def _encode(image, max_bytes: int) -> tuple[bytes, str]:
    out = io.BytesIO()
    image.save(out, "PNG", optimize=False, compress_level=6)
    if out.tell() <= max_bytes:
        return out.getvalue(), "image/png"
    for quality in (95, 88, 80):
        out = io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=quality)
        if out.tell() <= max_bytes:
            return out.getvalue(), "image/jpeg"
    raise FrameRefused("frame_unreadable")


#: How far past a video's end a moment still means its last frame.
END_SLACK_S = 0.25


def grab(url: str, at_seconds: float, *, max_bytes: int = DEFAULT_MAX_BYTES) -> Frame:
    """The frame shown at ``at_seconds`` of the video at ``url``; raises :class:`FrameRefused`."""
    import av  # noqa: PLC0415 - a heavy native import, only on a frame's call

    if at_seconds < 0:
        raise FrameRefused("frame_time_out_of_range")
    options = {}
    if url.startswith("https://"):
        import certifi  # noqa: PLC0415 - the wheel's TLS finds no system CA list: an https open fails EIO without it

        options["ca_file"] = certifi.where()
    try:
        # Only the mov/mp4 demuxer (every stored video is mp4 or mov): the stored key's extension comes from the
        # user's file name, and a probe would pick the HLS/DASH demuxer for a ".m3u8" key and GET every URL the
        # playlist names from inside this container.
        container = av.open(url, format="mov", options=options, timeout=(READ_TIMEOUT_S, READ_TIMEOUT_S))
    except Exception as exc:  # noqa: BLE001 - storage or format failure: one code
        logger.warning("video frame: could not open the video", exc_info=True)
        raise FrameRefused("frame_unreadable") from exc
    try:
        if not container.streams.video:
            raise FrameRefused("frame_unreadable")
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        stream.codec_context.thread_count = DECODE_THREADS
        if (stream.codec_context.width or 0) * (stream.codec_context.height or 0) > MAX_FRAME_PIXELS:
            raise FrameRefused("frame_unreadable")
        ends = [float(stream.duration * stream.time_base)] if stream.duration is not None and stream.time_base else []
        if container.duration is not None:
            ends.append(container.duration / av.time_base)
        # A player's end shows the last frame: a time up to END_SLACK_S past the end (the file's length, its sound
        # often longer than its picture; a length shown rounded) is the last frame ("the last frame"
        # of a 10.08 s clip asked at 10.1 s was refused).
        if ends and at_seconds > max(ends) + END_SLACK_S:
            raise FrameRefused("frame_time_out_of_range")
        if ends:
            at_seconds = min(at_seconds, ends[0])
        if stream.time_base is not None:
            container.seek(int(at_seconds / stream.time_base), stream=stream, backward=True, any_frame=False)
        chosen = None
        deadline = time.monotonic() + DECODE_DEADLINE_S
        for decoded, frame in enumerate(container.decode(stream), start=1):
            # The stream's own words above may differ from what its pictures are.
            if (decoded > MAX_DECODE_FRAMES or time.monotonic() > deadline
                    or frame.width * frame.height > MAX_FRAME_PIXELS):
                raise FrameRefused("frame_unreadable")
            if frame.time is None:
                continue
            if chosen is not None and frame.time > at_seconds + 1e-3:
                break
            chosen = frame
        if chosen is None:
            raise FrameRefused("frame_unreadable")
        image = chosen.to_image()
        rotation = int(getattr(chosen, "rotation", 0) or 0)
        if rotation % 360:
            # The display matrix's angle is counter-clockwise; PIL's rotate is too.
            image = image.rotate(rotation, expand=True)
        data, mime = _encode(image, max_bytes)
        return Frame(data=data, mime_type=mime, width=image.width, height=image.height,
                     at_seconds=round(float(chosen.time), 3))
    except FrameRefused:
        raise
    except Exception as exc:  # noqa: BLE001 - a decode failure is the same refusal
        logger.warning("video frame: could not decode the frame", exc_info=True)
        raise FrameRefused("frame_unreadable") from exc
    finally:
        container.close()


def http_refusal(exc: FrameRefused):
    """The route's answer to a refusal, by ``code``."""
    from fastapi import status

    from app.services.coded_http_error import CodedHTTPException

    if exc.code == "video_not_found":
        return CodedHTTPException(status.HTTP_404_NOT_FOUND, "Video not found.", code=exc.code)
    if exc.code == "frame_time_out_of_range":
        return CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "That moment is past the end of the video.", code=exc.code,
        )
    return CodedHTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT, "Couldn't read a frame from this video.", code="frame_unreadable",
    )


def _source_url(r2_key: str, public_url: Optional[str]) -> str:
    """A URL the decoder reads the stored file by: a signed one from storage, else its public one."""
    from app.services import r2_storage

    try:
        return r2_storage.generate_presigned_get_url(r2_key, expires_in=600)
    except Exception:  # noqa: BLE001 - no storage client (tests, a misconfigured dev): the public URL
        if public_url:
            return public_url
        raise FrameRefused("frame_unreadable") from None


def _file_name(stem: Optional[str], at_seconds: float, mime: str) -> str:
    base = (stem or "video").rsplit(".", 1)[0][:80] or "video"
    ext = "png" if mime == "image/png" else "jpg"
    return f"{base} frame {at_seconds:.2f}s.{ext}"


def frame_to_chat(db: Session, user, attachment_id: uuid.UUID, at_seconds: float):
    """The frame of the user's chat video ``attachment_id`` as an unsent chat photo (what a confirmed upload makes):
    the composer sends it by ``attachment_ids``, Save to Media and Download take it as any chat photo. The upload's
    quota and the library's room judge it as they judge an upload. Raises :class:`FrameRefused`."""
    from app.models.chat_attachment import ChatAttachment

    source = db.query(ChatAttachment).filter(
        ChatAttachment.id == attachment_id, ChatAttachment.user_id == user.id,
        ChatAttachment.status == "uploaded",
    ).first()
    if source is None or not (source.mime_type or "").startswith("video/"):
        raise FrameRefused("video_not_found")
    url = _source_url(source.r2_key, source.public_url)
    db.rollback()  # nothing held across the decode and the PUT
    frame = grab(url, at_seconds)
    return _store_temporary(db, user, frame), frame


def frame_to_temporary(db: Session, user, clip_id: uuid.UUID, at_seconds: float):
    """The frame of any of the user's videos (named as :func:`frame_to_library` names it) as an unsent chat photo no
    library file stands behind: ``(row, frame)``. Its id is an image input of the generations; the sweep deletes it
    ``cleanup.UNSENT_MAX_AGE`` later. Raises :class:`FrameRefused`."""
    frame, _name, _folder = frame_of(db, user.id, clip_id, at_seconds)
    return _store_temporary(db, user, frame), frame


def _store_temporary(db: Session, user, frame: Frame):
    import hashlib

    from app.models.chat_attachment import ChatAttachment
    from app.services import plan_limits, r2_storage
    from app.services.chat_attachments import uploads
    from app.services.media_library import _lock_library, _public_url
    from app.services.media_quota import check_upload_quota

    _lock_library(db, user.id)
    check_upload_quota(db, user, len(frame.data))
    plan_limits.check_library_room(db, user, len(frame.data))
    db.rollback()
    new_id = uuid.uuid4()
    key = uploads.final_key(user.id, new_id, "png" if frame.mime_type == "image/png" else "jpg")
    r2_storage.upload_bytes(key, frame.data, frame.mime_type)
    try:
        row = ChatAttachment(
            id=new_id, user_id=user.id, r2_key=key, incoming_key=uploads.incoming_key(user.id, new_id),
            public_url=_public_url(key), mime_type=frame.mime_type, file_size=len(frame.data),
            width=frame.width, height=frame.height, status="uploaded",
            original_etag=hashlib.md5(frame.data).hexdigest(), original_size=len(frame.data),  # noqa: S324 - an etag
        )
        db.add(row)
        db.commit()
    except BaseException:
        db.rollback()
        try:
            r2_storage.delete_object(key)
        except Exception:  # noqa: BLE001 - the original failure is the one to raise
            logger.error("video frame: could not drop object %s", key, exc_info=True)
        raise
    db.refresh(row)
    return row


#: ``frame_to_library``'s folder when none is named: the library video's own (a draft's or chat's: where new files land).
SAME_FOLDER = object()


def _video_row(db: Session, user_id, clip_id: uuid.UUID):
    """The user's video by id — a library file, a draft's media or a chat video: ``(r2_key, public_url, name,
    folder_id)``; raises :class:`FrameRefused` ``video_not_found``."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia

    asset = db.query(MediaAsset).filter(
        MediaAsset.id == clip_id, MediaAsset.user_id == user_id, MediaAsset.deleted_at.is_(None),
    ).first()
    if asset is not None:
        if asset.media_type != "video" or asset.status == "pending":
            raise FrameRefused("video_not_found")
        return asset.r2_key, asset.public_url, asset.file_name, asset.folder_id
    media = db.query(PostMedia).filter(PostMedia.id == clip_id, PostMedia.user_id == user_id).first()
    if media is not None:
        if media.media_type != "video":
            raise FrameRefused("video_not_found")
        return media.r2_key, media.public_url, media.file_name, None
    chat = db.query(ChatAttachment).filter(
        ChatAttachment.id == clip_id, ChatAttachment.user_id == user_id, ChatAttachment.status == "uploaded",
    ).first()
    if chat is not None and (chat.mime_type or "").startswith("video/"):
        return chat.r2_key, chat.public_url, "Chat video", None
    raise FrameRefused("video_not_found")


def frame_of(db: Session, user_id, clip_id: uuid.UUID, at_seconds: float):
    """The frame of the user's video ``clip_id`` (as :func:`frame_to_library` names it), saved nowhere:
    ``(frame, video name, its folder)`` — a Download from Media where the browser could not take it. Raises
    :class:`FrameRefused`."""
    r2_key, public_url, name, own_folder = _video_row(db, user_id, clip_id)
    url = _source_url(r2_key, public_url)
    db.rollback()  # nothing held across the decode
    return grab(url, at_seconds), name, own_folder


def frame_file_name(name: Optional[str], frame: Frame) -> str:
    """``"<video> frame 2.40s.png"``: the name a frame of a video is saved or downloaded by."""
    return _file_name(name, frame.at_seconds, frame.mime_type)


def frame_to_library(db: Session, user, clip_id: uuid.UUID, at_seconds: float, *, source: str = "api",
                     folder_id=SAME_FOLDER):
    """The frame of the user's video ``clip_id`` (a library ``asset_id``, a draft's ``media_id`` or a chat video's
    id) as a new file of their media library: ``(asset, duplicate, frame)``. It lands in ``folder_id`` (None: where
    new files land), by default the library video's own folder. The library's own rules judge it (``save_file``).
    Raises :class:`FrameRefused`."""
    from app.services import media_library_uploads

    frame, name, own_folder = frame_of(db, user.id, clip_id, at_seconds)
    asset, duplicate = media_library_uploads.save_file(
        db, user, frame.data, file_name=frame_file_name(name, frame),
        mime_type=frame.mime_type, source=source, folder_id=own_folder if folder_id is SAME_FOLDER else folder_id,
    )
    return asset, duplicate, frame
