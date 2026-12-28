"""``get_draft_media``: a draft's files as pictures the model sees, free (a link to a draft pasted
into an AI app must give it "all the media attached").

A photo is shown small; a video as still frames (``videos.read``'s own moments), its speech staying with the paid
``read_video``. One call answers at most :data:`MAX_PICTURES` pictures of :data:`TOTAL_BYTES` in all, what a client takes
in one tool result. A file that cannot be shown says why in ``not_shown`` and never fails the rest.

The row is read and its database session closed before any file is fetched.
"""

from __future__ import annotations

import io
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
from typing import Any, Optional
from uuid import UUID

from app.mcp.errors import McpFailure

logger = logging.getLogger(__name__)

MAX_PICTURES = 8
#: Frames of each video when the call shows the whole draft; a ``media_id`` call shows all of ``moments``.
FRAMES_EACH = 3
#: All the pictures of one answer, before base64: clients refuse a tool result over about 1 MB.
TOTAL_BYTES = 700_000
PHOTO_SIDE = 1280
#: A stored photo read whole, and the pixels it may unpack to.
PHOTO_MAX_BYTES = 30 * 1024 * 1024
PHOTO_MAX_PIXELS = 40_000_000
WORKERS = 2
DEADLINE_S = 25.0

LIMIT = "limit"
UNREADABLE = "unreadable"
NOT_VISUAL = "audio"
TIMED_OUT = "timeout"


@dataclass(frozen=True)
class File:
    """One attachment, off the session."""

    id: str
    part: int
    kind: str
    url: str
    r2_key: str
    size: int
    seconds: Optional[float]
    asset_id: Optional[str]


@dataclass
class Picture:
    media_id: str
    part: int
    data: bytes
    #: A video frame's time; None on a photo.
    at: Optional[float] = None


@dataclass
class Shown:
    info: dict[str, Any]
    pictures: list[Picture] = field(default_factory=list)


def _files(caller, ref: Any) -> tuple[UUID, list[File]]:
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.mcp import identity
    from app.mcp.drafts_ops import caller_user, require_visible
    from app.mcp.id_kinds import post_id_of, raise_post_not_found
    from app.services import posts as posts_service
    from app.services.media import get_post_media
    from app.services.posts.serialize import _group_media, agent_media

    with SessionLocal() as db:
        user = caller_user(db, caller)
        post_id = post_id_of(db, user.id, ref)
        try:
            post, connection = posts_service.get_post(db, user, post_id)
        except HTTPException as exc:
            raise_post_not_found(db, user.id, post_id, exc)
        require_visible(post)
        identity.noted(connection)
        first, by_segment = _group_media(post, agent_media(get_post_media(db, post.id)))
        segments = sorted(post.segments, key=lambda s: s.position)
        parts = [first] + [by_segment.get(s.id, []) for s in segments]
        return post.id, [
            File(
                id=str(m.id), part=n, kind=m.media_type, url=m.public_url, r2_key=m.r2_key, size=m.file_size or 0,
                seconds=m.duration_seconds, asset_id=str(m.asset_id) if m.asset_id else None,
            )
            for n, items in enumerate(parts, start=1)
            for m in sorted(items, key=lambda x: x.position)
        ]


def _fit(data: bytes, budget: int, side: int) -> bytes:
    """``data`` as a JPEG of at most ``budget`` bytes, smaller step by step."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > PHOTO_MAX_PIXELS:
            raise ValueError("too many pixels")
        image.draft("RGB", (side, side))
        shown = ImageOps.exif_transpose(image).convert("RGBA")
    shown.thumbnail((side, side))
    flat = Image.new("RGB", shown.size, "white")
    flat.paste(shown, mask=shown.getchannel("A"))
    for scale, quality in ((1.0, 82), (0.8, 75), (0.6, 70), (0.4, 60), (0.25, 50)):
        small = flat.copy()
        small.thumbnail((max(1, int(side * scale)), max(1, int(side * scale))))
        out = io.BytesIO()
        small.save(out, "JPEG", quality=quality)
        if out.tell() <= budget:
            return out.getvalue()
    raise ValueError("over the byte budget")


def _photo(file: File, budget: int) -> Optional[bytes]:
    from app.services import r2_storage

    if file.size > PHOTO_MAX_BYTES:
        return None
    return _fit(r2_storage.read_range(file.r2_key, 0, PHOTO_MAX_BYTES), budget, PHOTO_SIDE)


def _video_frame(file: File, at: float, budget: int) -> Optional[bytes]:
    from app.services.video_frames import _source_url
    from app.services.videos.read import FRAME_SIDE, _frame

    data = _frame(_source_url(file.r2_key, file.url), at)
    return data if data is None or len(data) <= budget else _fit(data, budget, FRAME_SIDE)


def _take(file: File, at: Optional[float], budget: int) -> Optional[bytes]:
    try:
        return _photo(file, budget) if at is None else _video_frame(file, at, budget)
    except Exception:  # noqa: BLE001 - one file's storage or decode failure is its own "unreadable"
        logger.warning("draft media: a file could not be shown", exc_info=True)
        return None


def _wanted(files: list[File], alone: bool) -> tuple[list[tuple[File, Optional[float]]], dict[str, str]]:
    """What to picture, in the post's order, and why each other file is not."""
    from app.services.videos.read import moments

    wanted: list[tuple[File, Optional[float]]] = []
    missing: dict[str, str] = {}
    for file in files:
        if file.kind == "video":
            times: list[Optional[float]] = list(moments(file.seconds, MAX_PICTURES)) if file.seconds else [0.0]
            if not alone and len(times) > FRAMES_EACH:
                times = [times[0], times[len(times) // 2], times[-1]]
        elif file.kind == "image":
            times = [None]
        else:
            missing[file.id] = NOT_VISUAL
            continue
        if len(wanted) + len(times) > MAX_PICTURES:
            missing[file.id] = LIMIT
            continue
        wanted.extend((file, at) for at in times)
    return wanted, missing


def _pictures(wanted: list[tuple[File, Optional[float]]], missing: dict[str, str]) -> list[Picture]:
    if not wanted:
        return []
    budget = TOTAL_BYTES // len(wanted)
    until = time.monotonic() + DEADLINE_S
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    taken: list[Picture] = []
    failed: dict[str, str] = {}
    try:
        jobs = [(file, at, pool.submit(_take, file, at, budget)) for file, at in wanted]
        for file, at, job in jobs:
            try:
                data = job.result(timeout=max(0.0, until - time.monotonic()))
            except FuturesTimeout:
                failed.setdefault(file.id, TIMED_OUT)
                continue
            if data is None:
                failed.setdefault(file.id, UNREADABLE)
            else:
                taken.append(Picture(file.id, file.part, data, at))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    seen = {p.media_id for p in taken}
    # A video with some frames taken is shown.
    missing.update({media_id: why for media_id, why in failed.items() if media_id not in seen})
    return taken


def show(caller, ref: Any, media_id: Optional[UUID]) -> Shown:
    from app.mcp.links import draft_url

    post_id, files = _files(caller, ref)
    if media_id is not None:
        files = [f for f in files if f.id == str(media_id)]
        if not files:
            raise McpFailure(
                "That file is not on this draft.", code="not_found",
                hint="get_draft lists the draft's files: parts[n].media[].id.", hint_id="draft_media_ids",
            )
    wanted, missing = _wanted(files, alone=media_id is not None)
    pictures = _pictures(wanted, missing)
    items = []
    for file in files:
        item: dict[str, Any] = {"media_id": file.id, "part": file.part, "type": file.kind, "url": file.url}
        if file.asset_id:
            item["asset_id"] = file.asset_id
        if file.seconds:
            item["seconds"] = round(file.seconds, 1)
        frames = [p.at for p in pictures if p.media_id == file.id and p.at is not None]
        if frames:
            item["frames_at"] = frames
        if file.id in missing:
            item["not_shown"] = missing[file.id]
        items.append(item)
    return Shown({"post_id": str(post_id), "url": draft_url(post_id), "media": items}, pictures)


__all__ = ["File", "Picture", "Shown", "show"]
