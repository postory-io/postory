"""One record written down for the other side.

``content`` is what a user made; ``rev`` is its fingerprint, so each side tells whether a record
changed since it last looked without any clock. A post's deliveries are beside its content: the
side whose account sends a delivery is the one that knows what became of it.

Ids are the ones of the side that wrote the document.
"""

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Iterable, Optional
from uuid import UUID

from sqlalchemy.orm import Session, lazyload

from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.post import Post
from app.models.post_label import PostLabel, PostLabelLink
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.skill import Skill
from app.services.post_variants import is_kept_entry

from .journal import FOLDER, LABEL, MEDIA, POST, SKILL

#: Settings of an account that name a library file.
FILE_SETTINGS = ("thumbnail_media_id", "photo_cover_media_id")


def rev(content: dict) -> str:
    raw = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:40]


def moment(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _id(value) -> Optional[str]:
    return str(value) if value is not None else None


def _document(kind: str, row_id, content: dict, **more: Any) -> dict:
    return {"kind": kind, "id": str(row_id), "rev": rev(content), "content": content, **more}


def label_document(label: PostLabel) -> dict:
    return _document(LABEL, label.id, {"name": label.name, "color": label.color})


def folder_document(folder: MediaFolder) -> dict:
    return _document(FOLDER, folder.id, {"name": folder.name, "parent": _id(folder.parent_id)})


def media_document(asset: MediaAsset) -> dict:
    return _document(
        MEDIA, asset.id,
        {
            "name": asset.file_name, "alt": asset.alt_text, "folder": _id(asset.folder_id),
            "keep": asset.keep_in_library, "source": asset.source,
        },
        file={
            "url": asset.public_url, "mime": asset.mime_type, "size": asset.file_size, "etag": asset.content_etag,
        },
    )


def skill_document(skill: Skill) -> dict:
    return _document(
        SKILL, skill.id,
        {
            "name": skill.name, "slug": skill.slug, "description": skill.description,
            "instructions": skill.instructions, "kind": skill.kind, "auto_apply": skill.auto_apply,
            "always": skill.always, "enabled": skill.enabled, "cover": _id(skill.cover_asset_id),
            "default": skill.is_default,
        },
    )


def _confirmed(row) -> Optional[dict]:
    """The copy an AI app's user approved for this delivery: it goes out as approved, whatever the post says later."""
    from app.services.publish.async_delivery import checkpoints_of
    from app.services.publish_credits import PRICE_KEYS

    if row.parts_confirmed_at is None:
        return None
    settings = row.confirmed_settings or {}
    # Its price and a network's upload checkpoints are the side's own that holds the delivery.
    drop = {*PRICE_KEYS, *checkpoints_of(settings)}
    return {"parts": row.resolved_parts, "settings": {k: v for k, v in settings.items() if k not in drop}}


def _delivery(row, *, direct: bool) -> dict:
    status = row.status
    if direct:
        status = "published" if status == "success" else status
    return {
        "id": str(row.id), "direct": direct, "account": _id(row.social_connection_id), "status": status,
        # A direct publish tried again keeps its row: its time is this attempt's.
        "at": moment((row.attempted_at or row.created_at) if direct else row.scheduled_at),
        "published_at": moment(
            (row.completed_at if status == "published" else None) if direct else row.published_at
        ),
        "error": row.last_error, "code": row.failure_code, "media_reason": row.media_reason,
        "url": row.platform_post_url, "platform_id": row.platform_post_id,
        "platform_ids": list(row.platform_post_ids or []), "parts_out": row.published_part_count or 0,
        "cancel_requested": row.cancel_requested_at is not None,
        "confirmed": None if direct else _confirmed(row),
    }


def syncable(post: Post) -> bool:
    """A chat's working copy of a card is no saved post, and an answer to somebody stays with the account
    data it was written from."""
    return post.status != "session_shadow" and post.reply_to_platform_post_id is None


def post_documents(db: Session, user_id, ids: Iterable) -> dict[UUID, dict]:
    """The user's posts of ``ids`` as documents, by id. One that may not travel is left out.

    ``whole`` is false for a post that lost a file or holds one of its own outside the library: its
    content is not for copying, only its deliveries are.
    """
    posts = [p for p in db.query(Post).filter(Post.id.in_(list(ids)), Post.user_id == user_id).all() if syncable(p)]
    found = [p.id for p in posts]
    if not found:
        return {}

    def by_post(query) -> dict:
        grouped: dict = {}
        for row in query.all():
            grouped.setdefault(row.post_id, []).append(row)
        return grouped

    segments = by_post(
        db.query(PostSegment).options(lazyload("*")).filter(PostSegment.post_id.in_(found))
        .order_by(PostSegment.position)
    )
    media = by_post(
        db.query(PostMedia).filter(PostMedia.post_id.in_(found), PostMedia.unplaced.is_(False))
        .order_by(PostMedia.position, PostMedia.created_at, PostMedia.id)
    )
    links = by_post(db.query(PostLabelLink).filter(PostLabelLink.post_id.in_(found)))
    scheduled = by_post(
        db.query(ScheduledPost).options(lazyload("*"))
        .filter(ScheduledPost.post_id.in_(found), ScheduledPost.mode == "auto").order_by(ScheduledPost.created_at)
    )
    direct = by_post(
        db.query(PublishTask)
        .filter(PublishTask.post_id.in_(found), PublishTask.user_id == user_id).order_by(PublishTask.created_at)
    )
    return {
        post.id: _post_document(
            post, segments.get(post.id, []), media.get(post.id, []), links.get(post.id, []),
            [_delivery(r, direct=False) for r in scheduled.get(post.id, [])]
            + [_delivery(r, direct=True) for r in direct.get(post.id, []) if r.social_connection_id],
        )
        for post in posts
    }


def _post_document(post: Post, segments: list, media: list, links: list, deliveries: list[dict]) -> dict:
    held: dict = {}
    for row in media:
        held.setdefault(row.segment_id, []).append(row)

    def files(segment_id) -> list[dict]:
        return [
            {"id": str(m.id), "asset": _id(m.asset_id), "alt": m.alt_text}
            for m in held.get(segment_id, []) if m.status == "uploaded"
        ]

    went_out = any(d["status"] == "published" or d["parts_out"] for d in deliveries)
    plug = None
    if post.plug_min_likes is not None:
        plug = {
            "likes": post.plug_min_likes, "window": post.plug_window_minutes, "reply": post.plug_reply,
            "repost": bool(post.plug_repost),
        }
    content = {
        "account": _id(post.social_connection_id),
        "parts": [{"id": None, "text": post.content or "", "delay": None, "files": files(None)}]
        + [
            {"id": str(s.id), "text": s.content or "", "delay": s.delay_seconds, "files": files(s.id)}
            for s in segments
        ],
        "settings": {
            str(key): dict(entry) for key, entry in (post.per_connection_settings or {}).items()
            if isinstance(entry, dict) and entry and not is_kept_entry(entry)
        },
        "topic_tag": post.topic_tag, "community_id": post.community_id,
        "share_with_followers": bool(post.share_with_followers), "is_ghost": bool(post.is_ghost),
        "day": moment(post.event_date), "comment": post.first_comment,
        "comment_delay": post.first_comment_delay_seconds, "plug": plug,
        "repeat": (
            {"interval": post.repeat_interval, "until": moment(post.repeat_until)} if post.repeat_interval else None
        ),
        "labels": sorted(str(link.label_id) for link in links),
        # Archived by hand. A post that went out is archived by its own delivery, on each side.
        "archived": post.status == "archived" and not went_out,
    }
    return _document(
        POST, post.id, content,
        whole=all(m.status == "uploaded" and m.asset_id is not None for m in media),
        deliveries=deliveries, status=post.status,
    )


def files_of(content: dict) -> set[str]:
    """Every library file a post's content names."""
    named = {f["asset"] for part in content["parts"] for f in part["files"] if f.get("asset")}
    for entry in content["settings"].values():
        named |= {entry[key] for key in FILE_SETTINGS if isinstance(entry.get(key), str) and entry[key]}
    return named


def named(kind: str, content: dict) -> list[tuple[str, str]]:
    """The other records a record's content names, as ``(kind, id)``."""
    one = {FOLDER: (FOLDER, "parent"), MEDIA: (FOLDER, "folder"), SKILL: (MEDIA, "cover")}.get(kind)
    if one:
        return [(one[0], content[one[1]])] if content.get(one[1]) else []
    if kind == POST:
        return [(LABEL, value) for value in content["labels"]] + [(MEDIA, value) for value in sorted(files_of(content))]
    return []


def translate(kind: str, content: dict, ids: dict[tuple[str, str], str]) -> dict:
    """``content`` with the records it names under the other side's ids. One ``ids`` does not know keeps its own."""
    def to(other: str, value):
        return ids.get((other, value), value) if value else value

    out = dict(content)
    if kind == FOLDER:
        out["parent"] = to(FOLDER, content.get("parent"))
    elif kind == MEDIA:
        out["folder"] = to(FOLDER, content.get("folder"))
    elif kind == SKILL:
        out["cover"] = to(MEDIA, content.get("cover"))
    elif kind == POST:
        out["labels"] = sorted(to(LABEL, value) for value in content["labels"])
        out["parts"] = [
            {**part, "files": [{**f, "asset": to(MEDIA, f.get("asset"))} for f in part["files"]]}
            for part in content["parts"]
        ]
        out["settings"] = {
            key: translate_settings(entry, lambda value: to(MEDIA, value)) for key, entry in content["settings"].items()
        }
    return out


def translate_settings(entry: dict, to) -> dict:
    return {key: to(value) if key in FILE_SETTINGS and isinstance(value, str) else value for key, value in entry.items()}


def accounts_of(doc: dict) -> set[str]:
    """Every account a post is for or went to."""
    content = doc["content"]
    found = set(content["settings"]) | {d["account"] for d in doc.get("deliveries", []) if d["account"]}
    return found | ({content["account"]} if content["account"] else set())


def load(db: Session, user_id, kind: str, ids: Iterable) -> dict[UUID, dict]:
    """The user's live records of one kind as documents, by id. A missing one is gone or may not travel."""
    ids = list(ids)
    if not ids:
        return {}
    if kind == POST:
        return post_documents(db, user_id, ids)
    model, write = {
        LABEL: (PostLabel, label_document), FOLDER: (MediaFolder, folder_document),
        MEDIA: (MediaAsset, media_document), SKILL: (Skill, skill_document),
    }[kind]
    query = db.query(model).filter(model.id.in_(ids), model.user_id == user_id)
    if kind == MEDIA:
        query = query.filter(MediaAsset.status == "uploaded", MediaAsset.deleted_at.is_(None))
    if kind == SKILL:
        # A default nobody edited is in both already and follows its own side's code.
        query = query.filter((Skill.is_default.is_(False)) | (Skill.customized.is_(True)))
    return {row.id: write(row) for row in query.all()}


__all__ = [
    "FILE_SETTINGS", "accounts_of", "files_of", "load", "media_document", "moment", "named", "rev", "syncable", "translate",
    "translate_settings",
]
