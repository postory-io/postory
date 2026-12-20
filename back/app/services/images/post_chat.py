"""The chat a post belongs to, and an image drawn on it outside a chat turn.

An image drawn onto a post — the Edit Post window, a thread part's button on its card, the Calendar, MCP, the
API — is also a photo of the chat whose board holds that post: one file, one charge. The post decides, never the
way it was drawn. :func:`link` runs in ``jobs.run_generation``'s success write: a chat photo row
of the generation's own library file, pointed to by ``chat_attachment_id``; the chat's state is never written
here. Its number and its message come with the chat's next read or write (``chat_turn.late``). The generation
keeps its post (``post_id``, ``media_id``) and no ``session_id``: that stays the mark of an image a chat turn
drew, and a photo made with none (:func:`is_outside`) is one drawn outside a turn — also once its post is gone.

:func:`replaced_photo` names the chat photo an image on the post is, for a draw that takes its place.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia

logger = logging.getLogger(__name__)


def is_outside(row: ImageGeneration) -> bool:
    """A chat's photo that no turn of the chat drew."""
    return row.chat_attachment_id is not None and not row.session_id


@dataclass(frozen=True)
class PostChat:
    """A chat whose board holds a post: ``card`` its board post there."""

    id: str
    name: str
    updated_at: Any
    state: dict
    card: dict


def chats_of_post(db: Session, user_id: Any, post_id: Any, *, limit: Optional[int] = None) -> list[PostChat]:
    """The user's chats whose board holds this post (``image_offers.board_posts``: the post its card's media lives
    on; an archived card is none), the last used first.

    The ADK owns the ``sessions`` table (no migration makes it): a database that never served a chat has none."""
    from app.services.adk_session import APP_NAME
    from app.services.sessions.image_offers import board_posts

    if post_id is None or not db.execute(text("SELECT to_regclass('public.sessions')")).scalar():
        return []
    rows = db.execute(
        text(
            "SELECT id, state, update_time FROM sessions WHERE app_name = :app AND user_id = :uid "
            "AND (state -> 'posts')::text LIKE :held ORDER BY update_time DESC"
        ),
        {"app": APP_NAME, "uid": str(user_id), "held": f"%{post_id}%"},
    ).all()
    out: list[PostChat] = []
    for session_id, state, updated_at in rows:
        held = board_posts(state).get(post_id) if isinstance(state, dict) else None
        if held is None:
            continue
        if updated_at.tzinfo is None:  # ADK's column holds UTC with no zone
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        out.append(PostChat(str(session_id), str(state.get("session_name") or ""), updated_at, state, held[2]))
        if limit is not None and len(out) == limit:
            break
    return out


def chat_of_post(db: Session, user_id: Any, post_id: Any) -> Optional[tuple[str, dict]]:
    """``(session id, state)`` of the last used of :func:`chats_of_post`; None with none."""
    found = chats_of_post(db, user_id, post_id, limit=1)
    return (found[0].id, found[0].state) if found else None


def link(db: Session, row: ImageGeneration) -> Optional[uuid.UUID]:
    """The chat photo this generation's image becomes: its id, flushed in a savepoint of the caller's transaction;
    None when its post is on no chat's board or it has no library file. Best effort: the image is on its post and
    charged whatever happens here."""
    from app.services.chat_attachments.binding import SENT_PHOTO_DAYS

    generation_id = row.id
    try:
        with db.begin_nested():
            found = chat_of_post(db, row.user_id, row.post_id)
            asset_id = db.query(ImageGeneration.asset_id).filter(ImageGeneration.id == generation_id).scalar()
            asset = db.get(MediaAsset, asset_id) if found is not None and asset_id is not None else None
            if asset is None:
                return None
            now = datetime.now(timezone.utc)
            # The library file itself, like a photo picked from it (``chat_attachments/library``): no second object.
            photo = ChatAttachment(
                id=uuid.uuid4(), user_id=row.user_id, session_id=found[0], source_asset_id=asset.id,
                r2_key=asset.r2_key, incoming_key="", public_url=asset.public_url, mime_type=asset.mime_type,
                file_size=asset.file_size, width=asset.width, height=asset.height, status="uploaded",
                sent_at=now, expires_at=now + timedelta(days=SENT_PHOTO_DAYS),
            )
            db.add(photo)
            db.flush()
            return photo.id
    except Exception:  # noqa: BLE001 - the image stays on its post, charged once
        logger.error("AI image: generation %s not linked to its post's chat", generation_id, exc_info=True,
                     extra={"failure_kind": "ai_image_post_chat"})
        return None


def replaced_photo(db: Session, user_id: Any, media: Any) -> Optional[str]:
    """The key (``attach.photo_key``) of the chat photo an image on a post is, read before another takes its
    place: the one its file name names, else its chat's photo made of it (registry ``source_media_id``) or of the
    same library file (an image drawn outside a turn), the newest. ``media``: its ``id``, ``post_id``,
    ``file_name`` and ``asset_id``. Best effort; None when it is no chat photo."""
    from app.services.chat_attachments import registry
    from app.services.chat_attachments.attach import file_photo_key, photo_key

    if media is None:
        return None
    if key := file_photo_key(media.file_name):
        return key
    try:
        with db.begin_nested():
            found = chat_of_post(db, user_id, media.post_id)
            if found is None:
                return None
            session_id, state = found
            made = next((e for e in reversed(registry.registry(state))
                         if registry.same_media(e, media.id, media.asset_id)), None)
            if made is not None:
                return photo_key(uuid.UUID(str(made["id"])))
            photo_id = db.query(ChatAttachment.id).filter(
                ChatAttachment.user_id == user_id, ChatAttachment.session_id == session_id,
                ChatAttachment.source_asset_id == media.asset_id, ChatAttachment.status == "uploaded",
            ).order_by(ChatAttachment.sent_at.desc().nulls_last()).limit(1).scalar() if media.asset_id else None
            return photo_key(photo_id) if photo_id is not None else None
    except Exception:  # noqa: BLE001 - the replace goes on; the older card only loses its "replaced" line
        logger.error("AI image: could not read the chat photo media %s is", media.id, exc_info=True,
                     extra={"failure_kind": "ai_image_post_chat"})
        return None


def of_media(db: Session, user_id: Any, media_id: Any) -> Any:
    """The columns :func:`replaced_photo` reads, before the image comes off; None when it is gone."""
    return db.query(PostMedia.id, PostMedia.post_id, PostMedia.file_name, PostMedia.asset_id).filter(
        PostMedia.id == media_id, PostMedia.user_id == user_id,
    ).first()


__all__ = ["PostChat", "chat_of_post", "chats_of_post", "is_outside", "link", "of_media", "replaced_photo"]
