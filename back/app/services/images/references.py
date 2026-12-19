"""The input photos of a generation.

A reference is ``{"kind": "chat_photo" | "post_media" | "library", "id": <uuid>}`` (``library``: a
library file, a Elements image of an AI app's or the API's prompt), with
``"role": "example"`` when the image model follows it as an example of the style and
format and keeps none of its subject (no role = a base, changed and kept),
at most the model's ``max_references`` (3) in all, bases first, duplicates dropped (the
first stays, a base before an example) — a post's copy of a chat photo named too among
them (:func:`without_copies`). At
request time :func:`validate` checks each is the caller's and alive — a chat
photo ``uploaded`` and not expired (an unsent one, ``session_id`` NULL, too);
a post media ``uploaded``, not expired and an image — and answers the first
photo's size for "match photo". Refusals are 422 ``{"code": …}``:
``too_many_references``, ``reference_unavailable``, ``reference_not_image``.

The worker reads them again by id (:func:`load`): a photo deleted or expired
since is ``ImageFailure("reference_unavailable")`` (no charge). The bytes come
from R2 (at most ``MAX_IMAGE_SIZE``, as the chat's photo reader reads them) and
go out as ``generate.reference_jpeg`` data URIs.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.post_media import PostMedia
from app.services.images import generate

CHAT_PHOTO = "chat_photo"
POST_MEDIA = "post_media"
LIBRARY = "library"
KINDS = (CHAT_PHOTO, POST_MEDIA, LIBRARY)
#: A reference the image model follows as an example (its look, layout, kind of humour), never changes.
EXAMPLE = "example"


@dataclass(frozen=True)
class Reference:
    kind: str
    id: uuid.UUID
    #: data:`EXAMPLE`, or None for a base (every row before).
    role: Optional[str] = None

    @property
    def example(self) -> bool:
        return self.role == EXAMPLE

    def as_json(self) -> dict:
        return {"kind": self.kind, "id": str(self.id), **({"role": EXAMPLE} if self.example else {})}


@dataclass(frozen=True)
class Source:
    """One live reference as read from its row."""

    r2_key: str
    width: Optional[int]
    height: Optional[int]


def _refuse(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": code})


def _field(item: Any, name: str):
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def ordered(refs: list[Reference]) -> list[Reference]:
    """Bases first, then examples (each in its order), one image once — a base before an
    example of it: the image model is told which is which by their order (``generate``)."""
    out: list[Reference] = []
    for ref in [*(r for r in refs if not r.example), *(r for r in refs if r.example)]:
        if all((r.kind, r.id) != (ref.kind, ref.id) for r in out):
            out.append(ref)
    return out


def parse(items: Optional[Iterable[Any]]) -> list[Reference]:
    """``[{kind, id, role?}]`` (dicts or objects with those fields), bases first then
    examples, duplicates dropped (:func:`ordered`)."""
    out: list[Reference] = []
    for item in items or ():
        kind = _field(item, "kind")
        try:
            ref_id = uuid.UUID(str(_field(item, "id")))
        except (TypeError, ValueError):
            raise _refuse("reference_unavailable") from None
        if kind not in KINDS:
            raise _refuse("reference_unavailable")
        out.append(Reference(kind, ref_id, EXAMPLE if _field(item, "role") == EXAMPLE else None))
    return ordered(out)


def without_copies(db: Session, user_id, refs: list[Reference]) -> list[Reference]:
    """``refs`` with each image once (the offer card's own rule, ``graph/pipeline/
    image_offer_card.without_copies``, again at the request): a post media that is a
    copy of a chat photo also named (its file name, ``chat_attachments.attach.file_photo_key``)
    is dropped — the chat photo is the same bytes and outlives a replace of the copy.
    Order kept."""
    from app.services.chat_attachments.attach import file_photo_key, photo_key

    photos = {photo_key(r.id) for r in refs if r.kind == CHAT_PHOTO}
    media_ids = [r.id for r in refs if r.kind == POST_MEDIA]
    if not photos or not media_ids:
        return refs
    copies = {
        media_id
        for media_id, name in db.query(PostMedia.id, PostMedia.file_name).filter(
            PostMedia.id.in_(media_ids), PostMedia.user_id == user_id,
        ).all()
        if file_photo_key(name) in photos
    }
    return [r for r in refs if not (r.kind == POST_MEDIA and r.id in copies)]


def _alive(expires_at: Optional[datetime], now: datetime) -> bool:
    return expires_at is None or expires_at > now


def _source(db: Session, user_id, ref: Reference, now: datetime) -> tuple[Optional[Source], bool]:
    """``(source, is_image)``; source None when it is not the caller's live file."""
    if ref.kind == CHAT_PHOTO:
        row = db.query(ChatAttachment).filter(
            ChatAttachment.id == ref.id, ChatAttachment.user_id == user_id,
        ).first()
        if row is None or row.status != "uploaded" or not _alive(row.expires_at, now):
            return None, True
        return Source(row.r2_key, row.width, row.height), row.mime_type.startswith("image/")
    if ref.kind == LIBRARY:
        from app.services.elements import live_files

        # A live video of theirs is theirs, but no image: reference_not_image, never "unavailable".
        asset = live_files(db, user_id, [str(ref.id)]).get(str(ref.id))
        if asset is None:
            return None, True
        return Source(asset.r2_key, asset.width, asset.height), asset.media_type == "image"
    media = db.query(PostMedia).filter(PostMedia.id == ref.id, PostMedia.user_id == user_id).first()
    if media is None or media.status != "uploaded" or not _alive(media.expires_at, now):
        return None, True
    return Source(media.r2_key, media.width, media.height), media.media_type == "image"


def validate(db: Session, user_id, refs: list[Reference], max_references: int) -> list[Source]:
    """The request-time check; the sources in order. Raises the coded 422."""
    if len(refs) > max_references:
        raise _refuse("too_many_references")
    now = datetime.now(timezone.utc)
    sources: list[Source] = []
    for ref in refs:
        source, is_image = _source(db, user_id, ref, now)
        if source is None:
            raise _refuse("reference_unavailable")
        if not is_image:
            raise _refuse("reference_not_image")
        sources.append(source)
    return sources


def stored(row_references: Optional[list]) -> list[Reference]:
    """The row's ``references`` back as :class:`Reference` (written by this module)."""
    return [Reference(r["kind"], uuid.UUID(r["id"]), EXAMPLE if r.get("role") == EXAMPLE else None)
            for r in row_references or []]


def load(db: Session, user_id, refs: list[Reference]) -> list[Source]:
    """The worker's re-read: every reference still live, else ``reference_unavailable``."""
    now = datetime.now(timezone.utc)
    sources: list[Source] = []
    for ref in refs:
        source, is_image = _source(db, user_id, ref, now)
        if source is None or not is_image:
            raise generate.ImageFailure("reference_unavailable")
        sources.append(source)
    return sources


def read_jpeg(source: Source) -> bytes:
    """The photo's bytes from R2, as sent (``generate.reference_jpeg``). No DB use."""
    from app.services import r2_storage
    from app.services.media import MAX_IMAGE_SIZE

    from botocore.exceptions import ClientError

    try:
        data = r2_storage.read_range(source.r2_key, 0, MAX_IMAGE_SIZE + 1)
    except ClientError as exc:
        # The object is gone (deleted, swept): the photo is; anything else is storage.
        code = str((exc.response.get("Error") or {}).get("Code") or "")
        raise generate.ImageFailure(
            "reference_unavailable" if code in ("NoSuchKey", "404") else "storage_unavailable"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - R2 unconfigured or unreachable
        raise generate.ImageFailure("storage_unavailable") from exc
    if not data or len(data) > MAX_IMAGE_SIZE:
        raise generate.ImageFailure("reference_unavailable")
    return generate.reference_jpeg(data)


def size_of(jpeg: bytes) -> tuple[int, int]:
    from PIL import Image
    import io

    with Image.open(io.BytesIO(jpeg)) as img:
        return img.width, img.height
