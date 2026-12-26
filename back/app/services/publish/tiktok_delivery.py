"""Initiate once and resume TikTok transfers using the delivery row's JSON checkpoint.

TikTok's own part — what the owner chose against what the account allows now, the
signed pull URL, the init body, the status poll, the inbox receipt. The checkpoint,
the pending answer and the wait between runs are every async provider's
(``async_delivery``); TikTok's checkpoint is ``confirmed_settings["tiktok_state"]``,
which also names the files TikTok may pull (``media``: id → the library file's version).
"""
from hashlib import sha256
import hmac
from time import time

import httpx
from fastapi import HTTPException

from app.config import settings
from app.models.post_media import PostMedia
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import tiktok
from app.services.publish import async_delivery
from app.services.publish_failure_codes import OUTCOME_UNCONFIRMED, with_failure_code

PLATFORM = "tiktok"
#: How long a post TikTok already published waits for its public id (phase "live"). TikTok names the id
#: only once its moderation ends, usually within a minute, sometimes hours; then it settles without a link.
PUBLIC_ID_WAIT_SECONDS = 300


def signature(delivery_id, file, expires):
    payload = f"tiktok-pull-v1/{delivery_id}/{file.id}/{file.r2_key}/{file.file_size}/{expires}"
    return hmac.digest(settings.jwt_secret_key.encode(), payload.encode(), sha256).hex()


def transfer_url(row, file):
    if not settings.frontend_url.startswith("https://"):
        raise HTTPException(503, "Configure a verified HTTPS media domain before transferring to TikTok.")
    expiry = int(time()) + 86400
    token = signature(row.id, file, expiry)
    return f"{settings.frontend_url.rstrip('/')}/api/posts/tiktok-media/{row.id}/{file.id}?expires={expiry}&sig={token}"


def asset_versions(db, files):
    """Each file with the library version it was sent as (None: not a library file)."""
    from app.models.media_asset import MediaAsset

    ids = {m.asset_id for m in files if m.asset_id}
    assets = {a.id: a for a in db.query(MediaAsset).filter(MediaAsset.id.in_(ids)).all()} if ids else {}
    return {str(m.id): a.content_etag if (a := assets.get(m.asset_id)) and m.r2_key == a.r2_key else None
            for m in files}


def holds_ai_video(db, files) -> bool:
    """One of these attachments is an AI-made video (its library file's ``source`` is
    ``ai``, a video): the owner left TikTok's AI-generated label unset, so it goes on."""
    from app.models.media_asset import MediaAsset

    ids = {m.asset_id for m in files if m.asset_id}
    if not ids:
        return False
    return db.query(MediaAsset.id).filter(
        MediaAsset.id.in_(ids), MediaAsset.source == "ai", MediaAsset.mime_type.like("video/%"),
    ).first() is not None


def resolve(options, files, creator, scopes, *, ai_video=False):
    """The settings as this send applies them, held against the files and what the account
    allows now (``creator``: ``creator_info``, {} for an inbox upload). A Duet, Stitch or
    comment the account no longer allows goes out off; an audience it no longer offers is
    never replaced: the send is refused, and the owner picks again."""
    from app.services.publish_media_networks import TIKTOK_BRANDED_AUDIENCES

    direct = options.post_mode == "DIRECT_POST"
    if ("video.publish" if direct else "video.upload") not in scopes:
        raise CodedHTTPException(403, code="tiktok_publish_scope_missing",
                                 detail="Reconnect TikTok and allow Postory to post to it.")
    video = files[0].media_type == "video"
    changes = {
        "post_type": "video" if video else "photo",
        "is_aigc": ai_video if options.is_aigc is None else options.is_aigc,
        "photo_cover_index": options.photo_cover_index if options.photo_cover_index < len(files) else 0,
    }
    seconds = files[0].duration_seconds if video else None
    if seconds and options.video_cover_timestamp_ms > seconds * 1000:
        changes["video_cover_timestamp_ms"] = 0
    if direct:
        if not options.privacy_level:
            raise HTTPException(422, "Choose who can view this TikTok post, then publish again.")
        if options.privacy_level not in (creator.get("privacy_level_options") or []):
            raise tiktok.declined("privacy_level_option_mismatch")
        if options.brand_content_toggle and options.privacy_level not in TIKTOK_BRANDED_AUDIENCES:
            raise HTTPException(422, "TikTok takes branded content only for Everyone or Friends. Choose one of them.")
        if seconds and seconds > (creator.get("max_video_post_duration_sec") or seconds):
            raise tiktok.declined("duration_check_failed")
        for feature in ("comment", "duet", "stitch"):
            allowed = not creator.get(feature + "_disabled", True) and (video or feature == "comment")
            changes["allow_" + feature] = getattr(options, "allow_" + feature) and allowed
    return options.model_copy(update=changes)


def request_body(options, urls, caption):
    direct = options.post_mode == "DIRECT_POST"
    info = {}
    if direct:
        info = {"privacy_level": options.privacy_level, "disable_comment": not options.allow_comment,
                "brand_content_toggle": options.brand_content_toggle, "brand_organic_toggle": options.brand_organic_toggle}
    if options.post_type == "photo":
        return "content/init/", {
            "media_type": "PHOTO", "post_mode": options.post_mode,
            "is_aigc": options.is_aigc,
            "post_info": {**info, "title": options.photo_title or "", "description": caption},
            "source_info": {"source": "PULL_FROM_URL", "photo_cover_index": options.photo_cover_index, "photo_images": urls},
        }
    source = {"source": "PULL_FROM_URL", "video_url": urls[0]}
    if not direct:
        return "inbox/video/init/", {"source_info": source}
    return "video/init/", {"source_info": source, "post_info": {
        **info, "title": caption, "disable_stitch": not options.allow_stitch,
        "disable_duet": not options.allow_duet, "video_cover_timestamp_ms": options.video_cover_timestamp_ms,
        "is_aigc": options.is_aigc}}


def _row_ref(req):
    if req.settings.get("scheduled_delivery_id"):
        return ScheduledPost, req.settings["scheduled_delivery_id"]
    if req.settings.get("publish_task_id"):
        return PublishTask, req.settings["publish_task_id"]
    raise HTTPException(409, "A TikTok post needs its delivery in Postory. Publish it again.")


def changed():
    return HTTPException(409, "This TikTok delivery changed. Check it in Postory.")


def mark(db, row, phase, **fields):
    async_delivery.mark(db, row, PLATFORM, phase, **fields)


def _files(db, req):
    """The part's files in the order they go out, as their rows."""
    from app.services.networks.tiktok import PROVIDER
    from app.services.publish.media_selection import load_publish_media

    media = load_publish_media(db, req.user_id, post_id=req.post_id, media_ids=req.media_ids)
    videos = [item for item in media if item.media_type == "video"]
    if not media or len(videos) > 1 or (videos and len(media) > 1) or len(media) > PROVIDER.media.max_images:
        raise HTTPException(422, "A TikTok post needs one video, or 1–35 photos.")
    rows = {row.id: row for row in db.query(PostMedia).filter(PostMedia.id.in_([item.id for item in media]))}
    return [rows[item.id] for item in media]


async def publish_part(db, req, options):
    model, row_id = _row_ref(req)
    row = async_delivery.locked(db, model, row_id)
    if (not req.is_root or not row or str(row.user_id) != str(req.user_id) or str(row.post_id) != str(req.post_id)
            or str(row.social_connection_id) != str(req.connection_id) or row.status != "publishing"):
        raise changed()
    # A delivery confirmed on the old review page (until 2026-12-25) keeps its title beside its options.
    approval = (row.confirmed_settings or {}).get("tiktok") or {}
    if approval.get("photo_title") and not options.photo_title:
        options = options.model_copy(update={"photo_title": approval["photo_title"]})
    conn = db.get(SocialConnection, row.social_connection_id)
    state = async_delivery.state(row, PLATFORM)
    publish_id = state.get("publish_id")
    if state.get("phase") == "complete":
        return {"post_id": state.get("post_id"), "permalink": state.get("permalink")}
    live = state.get("phase") == "live"
    if live and time() - state.get("live_at", 0) >= PUBLIC_ID_WAIT_SECONDS:
        return settled(db, row)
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

    try:
        await require_fresh_connection_token(db, conn, action="TikTok delivery")
    except HTTPException:
        if live:  # The post is out: a grant lost since then never fails it.
            return settled(db, async_delivery.locked(db, model, row_id))
        raise
    creator = await tiktok.creator_info(db, conn) if not publish_id and options.post_mode == "DIRECT_POST" else {}
    token = conn.access_token
    headers = {"Authorization": f"Bearer {token}"}
    if not publish_id:
        # Token refresh / creator lookup released the initial lock: read the row again before init.
        row = async_delivery.locked(db, model, row_id)
        if row is None or row.status != "publishing" or row.cancel_requested_at:
            raise changed()
        if async_delivery.state(row, PLATFORM):
            return async_delivery.pending()
        files = _files(db, req)
        options = resolve(options, files, creator, (conn.granted_scopes or "").split(),
                          ai_video=holds_ai_video(db, files))
        endpoint, body = request_body(options, [transfer_url(row, file) for file in files], req.text)
        media = asset_versions(db, files)
        if req.before_send:
            req.before_send()
        mark(db, row, "starting", started_at=time(), media=media, post_type=options.post_type,
             public=options.post_mode == "DIRECT_POST" and options.privacy_level != "SELF_ONLY")
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(f"{tiktok.API}/post/publish/{endpoint}", json=body, headers=headers)
        tiktok.expire_dead_grant(db, conn, token, tiktok.provider_error(response))
        # Never reinitialize on an ambiguous transport/server response. An explicit refusal is terminal:
        # TikTok created no transfer, so the "starting" checkpoint goes and the row fails with its reason.
        if (declined := tiktok.refusal(response)) is not None:
            async_delivery.drop(db, async_delivery.locked(db, model, row_id), PLATFORM)
            raise declined
        data = tiktok.checked_data(response)
        publish_id = data.get("publish_id")
        if not publish_id:
            raise HTTPException(502, "TikTok returned no transfer ID. Check the account before retrying.")
        row = async_delivery.locked(db, model, row_id)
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
    try:
        data = tiktok.checked_data(response)
    except HTTPException:
        if live:
            return settled(db, async_delivery.locked(db, model, row_id))
        raise
    status = data["status"]
    row = async_delivery.locked(db, model, row_id)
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
        public = latest.get("public", options.post_mode == "DIRECT_POST" and options.privacy_level != "SELF_ONLY")
        if public_id is None and public:
            # Out, but its id waits for TikTok's moderation (a new account's first video).
            mark(db, row, "live", live_at=latest.get("live_at") or time())
            return async_delivery.pending()
        handle = conn.platform_username
        kind = latest.get("post_type") or options.post_type
        permalink = f"https://www.tiktok.com/@{handle}/{kind}/{public_id}" if handle and public_id else None
        return settled(db, row, public_id, permalink)
    if status == "SEND_TO_USER_INBOX":
        mark(db, row, "inbox")
        return delivered_to_inbox()
    mark(db, row, "processing")
    return async_delivery.pending()


def settled(db, row, post_id=None, permalink=None):
    mark(db, row, "complete", post_id=post_id, permalink=permalink)
    return {"post_id": post_id, "permalink": permalink}


def delivered_to_inbox():
    """An upload (MEDIA_UPLOAD) is delivered once TikTok puts it in the creator's inbox.

    TikTok answers SEND_TO_USER_INBOX and, for many uploads, never reports PUBLISH_COMPLETE after the
    creator posts it in the app (still SEND_TO_USER_INBOX 2h+ after the post went up), so
    the inbox answer is the receipt. The row settles like a private direct post — no public id or link —
    and its tiktok_state keeps phase "inbox" as the record of how it ended.
    """
    return {"post_id": None, "permalink": None}
