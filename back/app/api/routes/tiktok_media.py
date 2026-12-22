"""Stream the exact approved R2 object from the HTTPS domain TikTok verified.

TikTok takes JPEG and WebP photos up to 1080p only (its media transfer guide): a PNG
or a larger photo is answered as a JPEG made here, from that same approved object.
"""
import hmac
import re
from threading import BoundedSemaphore
from time import time
from typing import Annotated
from uuid import UUID

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from app.services.publish.tiktok_delivery import signature
from app.services.r2_storage import get_r2_client

router = APIRouter()
#: TikTok pulls a carousel's photos (up to 35) at once; each decode holds up to about 120 MB.
_DECODES = BoundedSemaphore(2)


def _photo(client, kwargs, mime):
    """The approved photo as TikTok takes it: its bytes and type."""
    from app.services.media_image_size import TooLargeToSend, size_of, to_jpeg
    from app.services.networks.tiktok import MAX_PHOTO_SIDES, PHOTO_MIMES

    with _DECODES:
        data = client.get_object(**kwargs)["Body"].read()
        size = size_of(data)
        if mime in PHOTO_MIMES and size and min(size) <= MAX_PHOTO_SIDES[0] and max(size) <= MAX_PHOTO_SIDES[1]:
            return data, mime
        try:
            return to_jpeg(data, MAX_PHOTO_SIDES)[0], "image/jpeg"
        except TooLargeToSend as exc:
            raise HTTPException(422, "This photo has too many pixels to send.") from exc


@router.get("/tiktok-media/{delivery_id}/{media_id}", response_class=Response)
@router.head("/tiktok-media/{delivery_id}/{media_id}", response_class=Response)
def transfer_media(delivery_id: UUID, media_id: UUID, expires: int, sig: str, request: Request,
                   db: Annotated[Session, Depends(get_db)]):
    row = db.get(ScheduledPost, delivery_id)
    media = db.get(PostMedia, media_id)
    stored = (row.confirmed_settings or {}) if row else {}
    if (expires < time() or not row or row.status != "publishing" or not media
            or media.status != "uploaded" or media.user_id != row.user_id or media.post_id != row.post_id
            or str(media_id) not in stored.get("tiktok", {}).get("media", [])
            or not re.fullmatch(r"[0-9a-f]{64}", sig) or not hmac.compare_digest(signature(delivery_id, media, expires), sig)):
        raise HTTPException(404, "Media not found")
    key, mime, size = media.r2_key, media.mime_type, media.file_size
    db.commit()
    kwargs = {"Bucket": settings.r2_bucket_name, "Key": key}
    if etag := (stored["tiktok"].get("asset_versions") or {}).get(str(media_id)):
        kwargs["IfMatch"] = f'"{etag}"'
    photo = media.media_type == "image"
    range_value = None if photo else request.headers.get("range")  # a photo goes whole
    if range_value:
        if not re.fullmatch(r"bytes=(?:[0-9]+-[0-9]*|-[0-9]+)", range_value):
            raise HTTPException(416, headers={"Content-Range": f"bytes */{size}"})
        kwargs["Range"] = range_value
    client = get_r2_client()
    try:
        if photo:
            data, mime = _photo(client, kwargs, mime)
            return Response(data, media_type=mime, headers={"Cache-Control": "private, no-store"})
        obj = client.head_object(**kwargs) if request.method == "HEAD" else client.get_object(**kwargs)
    except ClientError as exc:
        if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") in (404, 412, 416):
            raise HTTPException(exc.response["ResponseMetadata"]["HTTPStatusCode"]) from exc
        raise
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(obj["ContentLength"]),
               "Cache-Control": "private, no-store", "X-Accel-Buffering": "no"}
    if obj.get("ContentRange"):
        headers["Content-Range"] = obj["ContentRange"]
    status = 206 if range_value else 200
    if request.method == "HEAD":
        return Response(media_type=mime, headers=headers, status_code=status)

    def chunks():
        stream = obj["Body"]
        try:
            yield from stream.iter_chunks(chunk_size=1024 * 1024)
        finally:
            stream.close()

    return StreamingResponse(chunks(), media_type=mime, headers=headers, status_code=status)
