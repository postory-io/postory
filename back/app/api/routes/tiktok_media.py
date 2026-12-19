"""Stream the exact approved R2 object from the HTTPS domain TikTok verified."""
import hmac
import re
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
    range_value = request.headers.get("range")
    if range_value:
        if not re.fullmatch(r"bytes=(?:[0-9]+-[0-9]*|-[0-9]+)", range_value):
            raise HTTPException(416, headers={"Content-Range": f"bytes */{size}"})
        kwargs["Range"] = range_value
    client = get_r2_client()
    try:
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
