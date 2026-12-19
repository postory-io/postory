"""LinkedIn media upload: an image (``/rest/images``) or a video (``/rest/videos``).

Each answers the asset URN a post's ``content.media.id`` or
``content.multiImage.images[].id`` carries (``linkedin_connector.publish_to_linkedin``).
Images API and Videos API, ``LinkedIn-Version`` ``linkedin_connector.LINKEDIN_API_VERSION``.
"""

import logging

import httpx
from fastapi import HTTPException, status

from app.services.linkedin_connector import (
    LINKEDIN_IMAGES_URL,
    LINKEDIN_VIDEOS_URL,
    _linkedin_headers,
)

logger = logging.getLogger(__name__)


async def _upload_image_to_linkedin(
    client: httpx.AsyncClient,
    access_token: str,
    member_id: str,
    image_bytes: bytes,
) -> str:
    """Upload image to LinkedIn. Returns urn:li:image:xxx."""
    headers = _linkedin_headers(access_token)

    init_resp = await client.post(
        f"{LINKEDIN_IMAGES_URL}?action=initializeUpload",
        headers=headers,
        json={
            "initializeUploadRequest": {
                "owner": f"urn:li:person:{member_id}",
            }
        },
    )
    if init_resp.status_code not in (200, 201):
        logger.error(
            "LinkedIn image init failed (status=%d): %s",
            init_resp.status_code,
            init_resp.text,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to initialize LinkedIn image upload",
        )
    init_data = init_resp.json().get("value", {})
    upload_url = init_data.get("uploadUrl")
    image_urn = init_data.get("image")

    if not upload_url or not image_urn:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="LinkedIn image init response missing uploadUrl or image URN",
        )

    upload_resp = await client.put(
        upload_url,
        content=image_bytes,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/octet-stream",
        },
    )
    if upload_resp.status_code not in (200, 201):
        logger.error(
            "LinkedIn image upload failed (status=%d): %s",
            upload_resp.status_code,
            upload_resp.text,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to upload image to LinkedIn",
        )

    return image_urn


async def _upload_video_to_linkedin(
    client: httpx.AsyncClient,
    access_token: str,
    member_id: str,
    video_bytes: bytes,
) -> str:
    """Upload video to LinkedIn. Returns urn:li:video:xxx."""
    headers = _linkedin_headers(access_token)
    total_bytes = len(video_bytes)

    init_resp = await client.post(
        f"{LINKEDIN_VIDEOS_URL}?action=initializeUpload",
        headers=headers,
        json={
            "initializeUploadRequest": {
                "owner": f"urn:li:person:{member_id}",
                "fileSizeBytes": total_bytes,
                "uploadCaptions": False,
                "uploadThumbnail": False,
            }
        },
    )
    if init_resp.status_code not in (200, 201):
        logger.error(
            "LinkedIn video init failed (status=%d): %s",
            init_resp.status_code,
            init_resp.text,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to initialize LinkedIn video upload",
        )
    init_data = init_resp.json().get("value", {})
    video_urn = init_data.get("video")
    upload_instructions = init_data.get("uploadInstructions", [])

    upload_token = init_data.get("uploadToken", "")

    if not video_urn or not upload_instructions:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="LinkedIn video init response missing video URN or upload instructions",
        )

    # Upload chunks and collect ETags
    uploaded_part_ids: list[str] = []
    for instruction in upload_instructions:
        upload_url = instruction.get("uploadUrl")
        first_byte = instruction.get("firstByte", 0)
        last_byte = instruction.get("lastByte", total_bytes - 1)
        chunk = video_bytes[first_byte : last_byte + 1]

        chunk_resp = await client.put(
            upload_url,
            content=chunk,
            headers={
                "Content-Type": "application/octet-stream",
            },
        )
        if chunk_resp.status_code not in (200, 201):
            logger.error(
                "LinkedIn video chunk upload failed (status=%d): %s",
                chunk_resp.status_code,
                chunk_resp.text,
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to upload video chunk to LinkedIn",
            )
        # Collect ETag from response header — required for finalize
        etag = chunk_resp.headers.get("etag", "").strip('"')
        if etag:
            uploaded_part_ids.append(etag)
            logger.info("LinkedIn video chunk uploaded: bytes %d-%d, etag=%s", first_byte, last_byte, etag[:20])

    # Finalize upload with ETags
    finalize_resp = await client.post(
        f"{LINKEDIN_VIDEOS_URL}?action=finalizeUpload",
        headers=headers,
        json={
            "finalizeUploadRequest": {
                "video": video_urn,
                "uploadToken": upload_token,
                "uploadedPartIds": uploaded_part_ids,
            }
        },
    )
    if finalize_resp.status_code not in (200, 201):
        logger.warning(
            "LinkedIn video finalize returned %d: %s",
            finalize_resp.status_code,
            finalize_resp.text[:200],
        )

    return video_urn
