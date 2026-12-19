"""A TikTok delivery can be confirmed only in the signed-in creator's web session."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, network_gate
from app.database import get_db
from app.models.post import Post
from app.models.user import User
from app.services import plan_limits
from app.services.connectors.tiktok import creator_info
from app.services.mentions import owned_connection
from app.services.networks.settings_models import TikTokSettings
from app.services.post_plan import PlannedPart
from app.services.publish import tiktok_consent as consent
from app.services.publish.schedule import (
    live_schedule_for, load_post_for_schedule, schedule_entry, schedule_for_idempotency_key, schedule_post,
)

router = APIRouter(dependencies=[network_gate("tiktok")])
UserDep = Annotated[User, Depends(get_current_active_user)]
DbDep = Annotated[Session, Depends(get_db)]


class Confirmation(BaseModel):
    version: str = Field(min_length=64, max_length=64)
    caption: str = Field(max_length=2200)
    photo_title: str = Field(default="", max_length=90)
    previous_delivery: str | None = None
    media_ids: list[UUID] = Field(min_length=1, max_length=35)
    options: TikTokSettings
    scheduled_at: AwareDatetime | None = None
    music_consent: Literal[True]
    idempotency_key: UUID


def delivery_version(row):
    return f"{row.id}/{row.status}/{consent.instant(row.scheduled_at)}" if row else None


def replay(row, post_id, account_id, body):
    approval = (row.confirmed_settings or {}).get("tiktok") or {}
    if (row.post_id != post_id or row.social_connection_id != account_id or approval.get("version") != body.version
            or approval.get("media") != [str(i) for i in body.media_ids] or approval.get("caption") != body.caption
            or approval.get("photo_title", "") != body.photo_title or approval.get("options") != body.options.model_dump()
            or approval.get("requested_when") != (consent.instant(body.scheduled_at) if body.scheduled_at else None)):
        raise consent.changed()
    return {"delivery_id": row.id, "status": row.status}


def account(db, user, account_id):
    conn = owned_connection(db, user.id, account_id)
    if conn is None or conn.platform != "tiktok":
        raise HTTPException(404, "Connection not found")
    plan_limits.require_connection_active(db, user, conn.id)
    return conn


@router.get("/{post_id}/tiktok/{account_id}/preview")
async def preview(post_id: UUID, account_id: UUID, user: UserDep, db: DbDep):
    conn = account(db, user, account_id)
    post = db.query(Post).filter_by(id=post_id, user_id=user.id).first()
    if post is None:
        raise HTTPException(404, "Post not found")
    caption, files, version = consent.draft(db, post, conn)
    scopes = (conn.granted_scopes or "").split()
    result = {
        "account": conn.platform_username or conn.platform_display_name,
        "previous_delivery": delivery_version(live_schedule_for(db, post.id, conn.id)),
        "version": version, "caption": caption, "scopes": scopes,
        "media": [{"id": str(f.id), "url": f.public_url, "type": f.media_type,
                   "name": f.file_name, "duration": f.duration_seconds} for f in files],
        # What the review's choices start at: AI-generated on for an AI-made video.
        "defaults": {"is_aigc": consent.holds_ai_video(db, files)},
    }
    result["creator"] = await creator_info(db, conn) if "video.publish" in scopes else None
    return result


@router.post("/{post_id}/tiktok/{account_id}/confirm")
async def confirm(post_id: UUID, account_id: UUID, body: Confirmation, user: UserDep, db: DbDep):
    conn = account(db, user, account_id)
    existing = schedule_for_idempotency_key(db, user.id, body.idempotency_key)
    if existing:
        return replay(existing, post_id, account_id, body)
    # A new automatic delivery: a paused network refuses before the creator lookup's token call.
    from app.services.networks.registry import require_publishing_enabled

    require_publishing_enabled(conn.platform)
    creator = await creator_info(db, conn) if body.options.post_mode == "DIRECT_POST" else {}
    # The creator lookup can release the transaction. Lock the draft and read its version afterwards:
    # the post row, then the delivery lock — the order every delivery writer takes.
    from app.services.publish.locks import take_delivery_lock

    post = load_post_for_schedule(db, user, post_id)
    take_delivery_lock(db, user.id, post_id, conn.id)
    existing = schedule_for_idempotency_key(db, user.id, body.idempotency_key)
    if existing:
        return replay(existing, post_id, account_id, body)
    previous = live_schedule_for(db, post_id, conn.id)
    if previous:
        db.refresh(previous, with_for_update=True)
    if delivery_version(previous) != body.previous_delivery or (previous and previous.status == "publishing"):
        raise consent.changed()
    _, files, version = consent.draft(db, post, conn)
    if version != body.version:
        raise consent.changed()
    files = consent.ordered_media(files, body.media_ids)
    consent.validate(body.options, body.caption, files, creator, (conn.granted_scopes or "").split())
    if body.photo_title and (body.options.post_type != "photo" or len(body.photo_title.encode("utf-16-le")) // 2 > 90):
        raise HTTPException(422, "Use a photo title of up to 90 characters.")
    now = datetime.now(timezone.utc)
    when = body.scheduled_at or now
    if body.scheduled_at and when <= now:
        raise HTTPException(422, "Choose a future time.")
    snapshot = {"photo_title": body.photo_title, "asset_versions": consent.asset_versions(db, files), "requested_when": consent.instant(when) if body.scheduled_at else None, "version": version, "account": conn.platform_user_id, "when": consent.instant(when),
                "options": body.options.model_dump(), "media": [str(m.id) for m in files], "caption": body.caption}
    if previous:
        # Replacing this intent and creating its successor commit atomically.
        previous.status = "cancelled"
        db.flush()
    result = schedule_post(db, user, post, [schedule_entry(conn.id, when)], mode="auto", created_via="web",
                           confirmed_parts=[PlannedPart(body.caption, body.media_ids, network_settings=body.options.model_dump())],
                           confirmed_settings={"tiktok": snapshot, "community_id": None, "share_with_followers": True}, idempotency_key=body.idempotency_key)
    if not result.created:
        existing = schedule_for_idempotency_key(db, user.id, body.idempotency_key)
        if existing:
            return replay(existing, post_id, account_id, body)
        raise HTTPException(409, "Cancel the existing TikTok delivery before confirming a new one.")
    return {"delivery_id": result.created[0].id, "status": result.created[0].status}
