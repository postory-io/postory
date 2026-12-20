"""Initiate once and resume TikTok transfers using the scheduled delivery's JSON checkpoint.

TikTok's own part — the consent binding, the signed pull URL, the init body, the
status poll, the inbox receipt. The checkpoint, the pending answer and the wait
between runs are every async provider's (``async_delivery``); TikTok's checkpoint
is ``confirmed_settings["tiktok_state"]``.
"""
from datetime import datetime, timezone
from hashlib import sha256
import hmac
from time import time

import httpx
from fastapi import HTTPException

from app.config import settings
from app.models.scheduled_post import ScheduledPost
from app.services.connectors import tiktok
from app.services.networks.settings_models import TikTokSettings
from app.services.publish import async_delivery
from app.services.publish import tiktok_consent as consent
from app.services.publish_failure_codes import OUTCOME_UNCONFIRMED, with_failure_code

PLATFORM = "tiktok"


def signature(delivery_id, file, expires):
    payload = f"tiktok-pull-v1/{delivery_id}/{file.id}/{file.r2_key}/{file.file_size}/{expires}"
    return hmac.digest(settings.jwt_secret_key.encode(), payload.encode(), sha256).hex()


def transfer_url(row, file):
    if not settings.frontend_url.startswith("https://"):
        raise HTTPException(503, "Configure a verified HTTPS media domain before transferring to TikTok.")
    expiry = int(time()) + 86400
    token = signature(row.id, file, expiry)
    return f"{settings.frontend_url.rstrip('/')}/api/posts/tiktok-media/{row.id}/{file.id}?expires={expiry}&sig={token}"


def request_body(options, urls, caption, photo_title=""):
    direct = options.post_mode == "DIRECT_POST"
    info = {}
    if direct:
        info = {"privacy_level": options.privacy_level, "disable_comment": not options.allow_comment,
                "brand_content_toggle": options.brand_content_toggle, "brand_organic_toggle": options.brand_organic_toggle}
    if options.post_type == "photo":
        return "content/init/", {
            "media_type": "PHOTO", "post_mode": options.post_mode,
            "is_aigc": options.is_aigc,
            "post_info": {**info, "title": photo_title, "description": caption},
            "source_info": {"source": "PULL_FROM_URL", "photo_cover_index": options.photo_cover_index, "photo_images": urls},
        }
    source = {"source": "PULL_FROM_URL", "video_url": urls[0]}
    if not direct:
        return "inbox/video/init/", {"source_info": source}
    return "video/init/", {"source_info": source, "post_info": {
        **info, "title": caption, "disable_stitch": not options.allow_stitch,
        "disable_duet": not options.allow_duet, "video_cover_timestamp_ms": options.video_cover_timestamp_ms,
        "is_aigc": options.is_aigc}}


def locked(db, row_id):
    return async_delivery.locked(db, ScheduledPost, row_id)


def mark(db, row, phase, **fields):
    async_delivery.mark(db, row, PLATFORM, phase, **fields)


async def publish_part(db, req):
    row_id = req.settings.get("scheduled_delivery_id")
    if not row_id or not req.is_root:
        raise HTTPException(409, "Review and confirm the TikTok delivery in Postory.")
    row = locked(db, row_id)
    if (not row or str(row.user_id) != str(req.user_id) or str(row.post_id) != str(req.post_id)
            or str(row.social_connection_id) != str(req.connection_id) or row.status != "publishing"):
        raise consent.changed()
    approval = (row.confirmed_settings or {}).get("tiktok")
    if not approval or not row.parts_confirmed_at:
        raise consent.changed()
    conn = row.social_connection
    state = async_delivery.state(row, PLATFORM)
    publish_id = state.get("publish_id")
    if state.get("phase") == "complete":
        return {"post_id": state.get("post_id"), "permalink": state.get("permalink")}
    if not publish_id and state.get("phase") == "starting":
        if time() - state.get("started_at", 0) < 120:
            # A concurrent worker may still be receiving the init response.
            return async_delivery.pending()
        # TikTok has no idempotency key or lookup for a lost init response.
        raise with_failure_code(
            HTTPException(409, "The TikTok transfer could already exist. Check TikTok before starting another."),
            OUTCOME_UNCONFIRMED,
        )
    from app.services.connection_token_preflight import require_fresh_connection_token

    await require_fresh_connection_token(db, conn, action="TikTok delivery")
    options = TikTokSettings.model_validate(approval["options"])
    creator = await tiktok.creator_info(db, conn) if not publish_id and options.post_mode == "DIRECT_POST" else {}
    token = conn.access_token
    headers = {"Authorization": f"Bearer {token}"}
    if not publish_id:
        # Token refresh / creator lookup released the initial lock. Check all bindings again before init.
        row = locked(db, row_id)
        if row is None or row.status != "publishing" or row.cancel_requested_at or not row.parts_confirmed_at:
            raise consent.changed()
        if (row.confirmed_settings or {}).get("tiktok") != approval:
            raise consent.changed()
        if async_delivery.state(row, PLATFORM):
            return async_delivery.pending()
        _, files, version = consent.draft(db, row.post, conn)
        if (approval["version"] != version or approval["when"] != consent.instant(row.scheduled_at)
                or row.scheduled_at > datetime.now(timezone.utc) or approval["caption"] != req.text
                or approval["media"] != [str(i) for i in req.media_ids or []]
                or approval["account"] != conn.platform_user_id):
            raise consent.changed()
        files = consent.ordered_media(files, approval["media"])
        consent.validate(options, req.text, files, creator, (conn.granted_scopes or "").split())
        endpoint, body = request_body(options, [transfer_url(row, file) for file in files], req.text, approval.get("photo_title", ""))
        if req.before_send:
            req.before_send()
        mark(db, row, "starting", started_at=time())
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(f"{tiktok.API}/post/publish/{endpoint}", json=body, headers=headers)
        tiktok.expire_dead_grant(db, conn, token, tiktok.provider_error(response))
        # Never reinitialize on an ambiguous transport/server response. An explicit refusal is terminal:
        # TikTok created no transfer, so the "starting" checkpoint goes and the row fails with its reason.
        if (declined := tiktok.refusal(response)) is not None:
            async_delivery.drop(db, locked(db, row_id), PLATFORM)
            raise declined
        data = tiktok.checked_data(response)
        publish_id = data.get("publish_id")
        if not publish_id:
            raise HTTPException(502, "TikTok returned no transfer ID. Check the account before retrying.")
        row = locked(db, row_id)
        mark(db, row, "processing", publish_id=publish_id)
    db.commit()
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(f"{tiktok.API}/post/publish/status/fetch/", json={"publish_id": publish_id}, headers=headers)
    except httpx.TransportError:
        return delivered_to_inbox() if state.get("phase") == "inbox" else async_delivery.pending()
    if response.status_code == 429 or response.status_code >= 500:
        return delivered_to_inbox() if state.get("phase") == "inbox" else async_delivery.pending()
    tiktok.expire_dead_grant(db, conn, token, tiktok.provider_error(response))
    data = tiktok.checked_data(response)
    status = data["status"]
    row = locked(db, row_id)
    latest = async_delivery.state(row, PLATFORM)
    if latest.get("phase") == "complete":
        return {"post_id": latest.get("post_id"), "permalink": latest.get("permalink")}
    if status == "FAILED":
        reason = data.get("fail_reason") or "unknown"
        mark(db, row, "failed", reason=reason)
        tiktok.expire_dead_grant(db, conn, token, reason)
        raise tiktok.declined(reason)
    if status == "PUBLISH_COMPLETE":
        ids = data.get("publicaly_available_post_id") or []
        # A private publication has no public video id or link. Never use the transfer id as one.
        public_id = str(ids[0]) if ids else None
        handle = conn.platform_username
        permalink = f"https://www.tiktok.com/@{handle}/{options.post_type}/{public_id}" if handle and public_id else None
        mark(db, row, "complete", post_id=public_id, permalink=permalink)
        return {"post_id": public_id, "permalink": permalink}
    if status == "SEND_TO_USER_INBOX":
        mark(db, row, "inbox")
        return delivered_to_inbox()
    mark(db, row, "processing")
    return async_delivery.pending()


def delivered_to_inbox():
    """An upload (MEDIA_UPLOAD) is delivered once TikTok puts it in the creator's inbox.

    TikTok answers SEND_TO_USER_INBOX and, for many uploads, never reports PUBLISH_COMPLETE after the
    creator posts it in the app (still SEND_TO_USER_INBOX 2h+ after the post went up), so
    the inbox answer is the receipt. The row settles like a private direct post — no public id or link —
    and its tiktok_state keeps phase "inbox" as the record of how it ended.
    """
    return {"post_id": None, "permalink": None}
