"""The gallery's filters, sorts, the posts each listed file is on and the AI model that
made it.

Every filter but ``source`` is read at query time, so it is always true and needs no
setup: ``used_in`` and ``account_id`` are EXISTS over ``post_media.asset_id`` (indexed)
→ ``posts`` / ``scheduled_posts`` under ``media_library._posts_using``'s rules — a
Studio session's shadow draft and an attachment the retention sweep removed are no use.
A post's status reads as the posts list shows it: ``draft``, ``scheduled``, and
``archived`` = published (``services/post_status.py``). An account is the post's own
connection or any of its schedules'. Several values of one filter are OR; filters are
AND, and status and account apply to the same post.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Literal, Optional
from uuid import UUID

from sqlalchemy import exists, false, func, not_, or_, select
from sqlalchemy.orm import Session

from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection

UsedIn = Literal["draft", "scheduled", "published", "unused"]
Sort = Literal["newest", "oldest", "recently_used", "largest", "name"]

#: The filter's word for each post status that has one.
STATUS_OF = {"draft": "draft", "scheduled": "scheduled", "archived": "published"}
POST_STATUS = {word: status for status, word in STATUS_OF.items()}
#: Posts listed per file (the tile's popover); ``used_in_posts`` keeps the full count.
POSTS_PER_FILE = 10
EXCERPT_CHARS = 60


def _live_use(*post_conditions):
    """EXISTS a visible use of the listed file on a post meeting ``post_conditions``."""
    return exists(
        select(PostMedia.id)
        .join(Post, Post.id == PostMedia.post_id)
        .where(
            PostMedia.asset_id == MediaAsset.id,
            PostMedia.status != "removed",
            Post.status != "session_shadow",
            *post_conditions,
        )
        .correlate(MediaAsset)
    )


def _on_accounts(account_ids: list[UUID]):
    scheduled = exists(
        select(ScheduledPost.id).where(
            ScheduledPost.post_id == Post.id, ScheduledPost.social_connection_id.in_(account_ids),
        ).correlate(Post)
    )
    return or_(Post.social_connection_id.in_(account_ids), scheduled)


def owned_accounts(db: Session, user_id: UUID, account_ids: Iterable[UUID]) -> list[UUID]:
    """The ids among ``account_ids`` that are the user's connections: another's filters to
    nothing, and so does a channel paused past the plan's channels."""
    ids = list(dict.fromkeys(account_ids))
    if not ids:
        return []
    from app.services.plan_limits import paused_connection_ids

    paused = paused_connection_ids(db, user_id)
    return [cid for cid in db.scalars(
        select(SocialConnection.id).where(SocialConnection.id.in_(ids), SocialConnection.user_id == user_id)
    ) if cid not in paused]


def apply_filters(
    db: Session, query, user_id: UUID, *, media_type: Optional[str] = None,
    used_in: Optional[list[UsedIn]] = None, account_ids: Optional[list[UUID]] = None,
    sources: Optional[list[str]] = None,
):
    """``query`` (over the user's live ``MediaAsset`` rows) narrowed by the filters given."""
    if media_type:
        query = query.filter(MediaAsset.media_type == media_type)
    if sources:
        query = query.filter(MediaAsset.source.in_(list(dict.fromkeys(sources))))
    statuses = [POST_STATUS[word] for word in dict.fromkeys(used_in or []) if word in POST_STATUS]
    want_unused = "unused" in (used_in or [])
    status_rule = [Post.status.in_(statuses)] if statuses else []
    if account_ids:
        accounts = owned_accounts(db, user_id, account_ids)
        if not accounts or (want_unused and not statuses):
            # Not the caller's accounts, or "in no post" on an account: nothing matches.
            return query.filter(false())
        return query.filter(_live_use(_on_accounts(accounts), *status_rule))
    rules = []
    if statuses:
        rules.append(_live_use(*status_rule))
    if want_unused:
        rules.append(not_(_live_use()))
    if rules:
        query = query.filter(or_(*rules))
    return query


def order_by(sort: Sort, manual: Optional[tuple]):
    """The ORDER BY of ``sort``; newest inside a folder is the folder's manual order (``manual``)."""
    if sort == "oldest":
        return (MediaAsset.created_at.asc(), MediaAsset.id.asc())
    if sort == "recently_used":
        return (MediaAsset.last_used_at.desc().nulls_last(), MediaAsset.created_at.desc(), MediaAsset.id.desc())
    if sort == "largest":
        return (MediaAsset.file_size.desc(), MediaAsset.id.desc())
    if sort == "name":
        return (func.lower(MediaAsset.file_name).asc(), MediaAsset.id.asc())
    return manual or (MediaAsset.created_at.desc(), MediaAsset.id.desc())


def _excerpt(text: Optional[str]) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= EXCERPT_CHARS else flat[: EXCERPT_CHARS - 1].rstrip() + "…"


def posts_of(
    db: Session, user_id: UUID, asset_ids: list[UUID], per_file: Optional[int] = POSTS_PER_FILE,
) -> dict[UUID, list[dict]]:
    """Up to ``per_file`` posts each file is on (None: all — the preview), most recently
    changed first: ``{id, status, date, excerpt, accounts}``. Three queries for the whole page."""
    if not asset_ids:
        return {}
    rows = db.execute(
        select(PostMedia.asset_id, Post.id, Post.status, Post.content, Post.social_connection_id, Post.updated_at)
        .join(Post, Post.id == PostMedia.post_id)
        .where(
            PostMedia.asset_id.in_(asset_ids),
            PostMedia.status != "removed",
            Post.status != "session_shadow",
        )
        .distinct()
        .order_by(PostMedia.asset_id, Post.updated_at.desc(), Post.id)
    ).all()
    picked: dict[UUID, list] = {}
    for row in rows:
        listed = picked.setdefault(row.asset_id, [])
        if per_file is None or len(listed) < per_file:
            listed.append(row)
    post_ids = {row.id for listed in picked.values() for row in listed}
    schedules: dict[UUID, list] = {}
    if post_ids:
        for sp in db.execute(
            select(ScheduledPost.post_id, ScheduledPost.social_connection_id, ScheduledPost.scheduled_at,
                   ScheduledPost.published_at)
            .where(ScheduledPost.post_id.in_(post_ids))
        ):
            schedules.setdefault(sp.post_id, []).append(sp)
    connection_ids = {row.social_connection_id for listed in picked.values() for row in listed if row.social_connection_id}
    connection_ids |= {sp.social_connection_id for spl in schedules.values() for sp in spl}
    connections = {
        c.id: c for c in db.execute(
            select(SocialConnection.id, SocialConnection.platform, SocialConnection.platform_username,
                   SocialConnection.platform_display_name, SocialConnection.platform_avatar_url)
            .where(SocialConnection.id.in_(connection_ids), SocialConnection.user_id == user_id)
        )
    } if connection_ids else {}

    def account(cid: UUID) -> Optional[dict]:
        c = connections.get(cid)
        if c is None:
            return None
        return {"id": c.id, "platform": c.platform, "username": c.platform_username,
                "display_name": c.platform_display_name, "avatar_url": c.platform_avatar_url}

    def date_of(row, spl: list) -> Optional[datetime]:
        if row.status == "archived":
            return max((sp.published_at for sp in spl if sp.published_at), default=None) or row.updated_at
        if row.status == "scheduled":
            return min((sp.scheduled_at for sp in spl if sp.scheduled_at), default=None)
        return row.updated_at

    out: dict[UUID, list[dict]] = {}
    for asset_id, listed in picked.items():
        for row in listed:
            spl = schedules.get(row.id, [])
            ids = list(dict.fromkeys([*([row.social_connection_id] if row.social_connection_id else []),
                                      *(sp.social_connection_id for sp in spl)]))
            out.setdefault(asset_id, []).append({
                "id": row.id,
                "status": STATUS_OF.get(row.status, "other"),
                "date": date_of(row, spl),
                "excerpt": _excerpt(row.content),
                "accounts": [a for a in (account(cid) for cid in ids) if a is not None],
            })
    return out



def ai_of(db: Session, user_id: UUID, asset_ids: list[UUID]) -> dict[UUID, dict]:
    """The generation that made each AI file (``image_generations.asset_id``, then
    ``video_generations.asset_id``; the first,
    should a twin be linked twice): ``{model_id, model_name, prompt, created_at}``, the name
    from the image models (a retired model: its name kept in ``RETIRED_LABELS``, else its id). One query for the whole page."""
    if not asset_ids:
        return {}
    from app.services.images.models import model_label

    rows = db.execute(
        select(ImageGeneration.asset_id, ImageGeneration.model, ImageGeneration.prompt, ImageGeneration.created_at)
        .where(ImageGeneration.asset_id.in_(asset_ids), ImageGeneration.user_id == user_id)
        .distinct(ImageGeneration.asset_id)
        .order_by(ImageGeneration.asset_id, ImageGeneration.created_at, ImageGeneration.id)
    ).all()
    out: dict[UUID, dict] = {}
    for row in rows:
        out[row.asset_id] = {
            "model_id": row.model, "model_name": model_label(row.model),
            "prompt": row.prompt, "created_at": row.created_at,
        }
    rest = [a for a in asset_ids if a not in out]
    if rest:
        from app.models.video_generation import VideoGeneration
        from app.services.videos.models import model_label as video_model_label

        rows = db.execute(
            select(VideoGeneration.asset_id, VideoGeneration.model, VideoGeneration.prompt, VideoGeneration.created_at)
            .where(VideoGeneration.asset_id.in_(rest), VideoGeneration.user_id == user_id)
            .distinct(VideoGeneration.asset_id)
            .order_by(VideoGeneration.asset_id, VideoGeneration.created_at, VideoGeneration.id)
        ).all()
        for row in rows:
            out[row.asset_id] = {
                "model_id": row.model, "model_name": video_model_label(row.model) or row.model,
                "prompt": row.prompt, "created_at": row.created_at,
            }
    return out
