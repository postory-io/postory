"""Bind the creator's web confirmation to the current draft, account and delivery time."""
from datetime import timezone
from hashlib import sha256
import json
from urllib.parse import urlencode

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.models.post_media import PostMedia
from app.services.coded_http_error import CodedHTTPException
from app.services.networks.settings_models import TikTokSettings
from app.services.post_plan import effective_delivery_plan


def preview_required(user, post_id, conn, when=None, then=()):
    """``then``: more ``(connection, when)`` of the same request that wait too, each
    ``next=<account>[@<time>]`` in the link: the page offers them once this one is confirmed."""
    from app.services.networks.registry import require_network_available

    require_network_available(user, "tiktok")
    params = {"post": str(post_id), "account": str(conn.id)}
    if when:
        params["at"] = when.isoformat()
    if then:
        params["next"] = [f"{c.id}@{at.isoformat()}" if at else str(c.id) for c, at in then]
    url = settings.frontend_url.rstrip("/") + "/calendar/tiktok?" + urlencode(params, doseq=True)
    return CodedHTTPException(409, code="tiktok_consent_required",
                              detail=f"Review and confirm this TikTok delivery in Postory: {url}",
                              fields={"preview_url": url})


def defer_mixed(user, post_id, items, tiktok_of, when_of=lambda item: None, *, others=False):
    """A web request that names TikTok beside other accounts:
    the TikTok delivery waits on the creator's confirmation, the rest go as asked.

    ``tiktok_of(item)`` is the TikTok connection an item needs that confirmation
    for, or None; ``others``: something besides ``items`` goes ahead anyway (a
    plan's removals). Returns ``(the items that go ahead, the preview URL)``, or
    ``(items, None)`` when nothing waits or one TikTok account is all there is — the
    caller's own ``tiktok_consent_required`` refusal then stands. Several TikTok accounts
    share one link, which leads through each of them; alone, it is refused with here.
    """
    waiting = [(item, conn) for item in items if (conn := tiktok_of(item)) is not None]
    rest = [item for item in items if tiktok_of(item) is None]
    alone = not (rest or others)
    if not waiting or (alone and len(waiting) == 1):
        return list(items), None
    (item, conn), *more = waiting
    refusal = preview_required(user, post_id, conn, when_of(item), [(c, when_of(i)) for i, c in more])
    if alone:
        raise refusal
    return rest, refusal.fields["preview_url"]


def defer_mixed_plan(db, user, post_id, body):
    """:func:`defer_mixed` for a ``PUT /plans/{post_id}`` body: its TikTok create
    or re-arm waits (the plan's own consent condition), the rest applies.
    Unlocked pre-read: ``apply_delivery_plan`` still refuses whatever it judges
    needs the confirmation under its locks."""
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection
    from app.services.publish.schedule_when import is_next_slot, resolve_next_slot

    creates = [e.social_connection_id for e in body.create if e.mode == "auto"]
    tiktok = {c.id: c for c in db.query(SocialConnection).filter(
        SocialConnection.id.in_(creates), SocialConnection.user_id == user.id,
        SocialConnection.platform == "tiktok")} if creates else {}
    updates = [e.scheduled_post_id for e in body.update]
    rows = {r.id: r for r in db.query(ScheduledPost).filter(
        ScheduledPost.id.in_(updates), ScheduledPost.user_id == user.id,
        ScheduledPost.post_id == post_id)} if updates else {}

    def tiktok_of(item):
        kind, entry = item
        if kind == "create":
            return tiktok.get(entry.social_connection_id) if entry.mode == "auto" else None
        row = rows.get(entry.scheduled_post_id)
        conn = row.social_connection if row is not None else None
        if (conn is not None and conn.platform == "tiktok" and (entry.mode or row.mode) == "auto"
                and (entry.scheduled_at or entry.mode == "auto")):
            return conn
        return None

    def when_of(item):
        kind, entry = item
        if kind == "create" and is_next_slot(entry):  # starts at that slot, never at "post now"
            return resolve_next_slot(db, tiktok[entry.social_connection_id])
        return entry.scheduled_at

    items = [("create", e) for e in body.create] + [("update", e) for e in body.update]
    kept, url = defer_mixed(user, post_id, items, tiktok_of, when_of,
                            others=bool(body.remove_ids))
    if url is None:
        return body, None
    return body.model_copy(update={"create": [e for kind, e in kept if kind == "create"],
                                   "update": [e for kind, e in kept if kind == "update"]}), url


def changed():
    return CodedHTTPException(409, code="tiktok_preview_changed",
                              detail="The post or delivery time changed. Review the TikTok preview again.")


def asset_versions(db, files):
    from app.models.media_asset import MediaAsset

    ids = {m.asset_id for m in files if m.asset_id}
    assets = {a.id: a for a in db.query(MediaAsset).filter(MediaAsset.id.in_(ids)).all()} if ids else {}
    return {str(m.id): a.content_etag for m in files if (a := assets.get(m.asset_id))
            and m.r2_key == a.r2_key and a.content_etag}


def holds_ai_video(db: Session, files) -> bool:
    """One of these attachments is an AI-made video (its library file's ``source`` is
    ``ai``, a video): the review starts with TikTok's AI-generated label on;
    the creator can still turn it off."""
    from app.models.media_asset import MediaAsset

    ids = {m.asset_id for m in files if m.asset_id}
    if not ids:
        return False
    return db.query(MediaAsset.id).filter(
        MediaAsset.id.in_(ids), MediaAsset.source == "ai", MediaAsset.mime_type.like("video/%"),
    ).first() is not None


def draft(db: Session, post, conn):
    """Use the same channel-specific caption and attachment order as the publisher."""
    parts = effective_delivery_plan(db, post, conn)
    if len(parts) != 1 or post.reply_to_platform_post_id:
        raise HTTPException(422, "TikTok requires one video or a photo post.")
    part = parts[0]
    ids = part.media_ids
    files = {m.id: m for m in db.query(PostMedia).filter(PostMedia.id.in_(ids),
             PostMedia.post_id == post.id, PostMedia.user_id == post.user_id,
             PostMedia.status == "uploaded").all()}
    if not ids or any(i not in files for i in ids):
        raise HTTPException(422, "Attach a video or photos to this draft before opening the TikTok preview.")
    media = [files[i] for i in ids]
    version = [str(post.id), str(conn.id), conn.platform_user_id, part.text, part.network_settings, asset_versions(db, media),
               [[str(m.id), str(m.asset_id), m.r2_key, m.file_size, str(m.uploaded_at)] for m in media]]
    fingerprint = sha256(json.dumps(version, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    return part.text, media, fingerprint


def validate(options: TikTokSettings, caption, media, creator, scopes):
    from app.services.networks.tiktok import PROVIDER

    direct = options.post_mode == "DIRECT_POST"
    if ("video.publish" if direct else "video.upload") not in scopes:
        raise CodedHTTPException(403, code="tiktok_publish_scope_missing",
                                 detail="Reconnect TikTok to grant the selected posting permission.")
    if options.post_type == "video":
        if len(media) != 1 or media[0].media_type != "video" or media[0].file_size > 4 * 1024**3:
            raise HTTPException(422, "Choose one video up to 4 GB.")
        if direct:
            duration = media[0].duration_seconds
            if not duration or duration > (creator.get("max_video_post_duration_sec") or 0):
                raise HTTPException(422, "This video's duration exceeds the creator limit or could not be verified.")
            if options.video_cover_timestamp_ms > duration * 1000:
                raise HTTPException(422, "Select a cover frame within the video.")
    else:
        if not 1 <= len(media) <= 35 or any(
            m.mime_type not in PROVIDER.media.image_mimes or m.file_size > 20 * 1024**2 for m in media
        ) or options.photo_cover_index >= len(media):
            raise HTTPException(422, "Choose 1–35 JPEG, PNG or WebP photos and a cover from those photos.")
        if options.allow_duet or options.allow_stitch:
            raise HTTPException(422, "Duet and Stitch are available only for video.")
    if len(caption.encode("utf-16-le")) // 2 > 2200:
        raise HTTPException(422, "Shorten the TikTok caption to 2,200 characters.")
    if direct:
        if not options.privacy_level or options.privacy_level not in creator.get("privacy_level_options", []):
            raise HTTPException(422, "Choose a visibility option available on this TikTok account.")
        if options.brand_content_toggle and options.privacy_level not in {"MUTUAL_FOLLOW_FRIENDS", "PUBLIC_TO_EVERYONE"}:
            raise HTTPException(422, "Branded content requires a non-private audience.")
        for feature in ("comment", "duet", "stitch"):
            if getattr(options, "allow_" + feature) and creator.get(feature + "_disabled", True):
                raise HTTPException(422, f"TikTok no longer permits {feature} for this creator.")


def instant(at):
    return at.astimezone(timezone.utc).isoformat()


def ordered_media(media, ids):
    by_id = {str(m.id): m for m in media}
    if len(ids) != len(media) or set(map(str, ids)) != set(by_id):
        raise changed()
    return [by_id[str(i)] for i in ids]
