"""The user's saved posts a chat message brings: ``draft_ids`` and links to them typed in its text.

:func:`attach` runs in ``dispatch_turn`` once the turn's slot is held. A draft or scheduled post of the user's
becomes a board card linked to it (``saved_draft_id``), the one the chat already has when it has one, and the
selection; its edits are then written back onto the post itself (``edit_drafts.write_saved_drafts``). Its media
become chat files with numbers of their own, so the agent names, looks at and replaces them like any other
(``graph/pipeline/post_media``). What the message brought is kept on its user event (``_turn_meta.posts``), the
bubble's tile and the agent's facts; a link that opens nothing (a post already out or archived, or no post of
theirs) is a fact too (``_turn_meta.post_links``).

:func:`linked_card` marks the accounts whose own text the user wrote (``post_updates.OWN_VERSIONS_KEY``), so an
edit of the shared text never rewrites them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User

logger = logging.getLogger(__name__)

#: The most posts one message brings.
MAX_POSTS = 5
#: The most of their files one message numbers (an image's first copy is read and re-encoded in the send); the
#: rest stay on the post, unnumbered.
MAX_FILES = 10
#: On the user event's ``_turn_meta``: ``[{id, board_id, text, media_url, media_type}]``.
META_KEY = "posts"
#: On the same: ``[{url, post_id, status, text}]`` for a post the chat cannot edit, ``{url}`` for none of theirs.
LINKS_META_KEY = "post_links"
TEXT_CHARS = 200
OPEN_STATUSES = ("draft", "scheduled")


@dataclass
class Attached:
    """``delta``: the board and the selection. ``files``: the chat photos of the posts' media, each with the post
    media it is (``binding.turn_photos_delta`` ``bases``, once bound). ``meta``: what the user event keeps."""

    delta: dict[str, Any] = field(default_factory=dict)
    files: list[tuple[ChatAttachment, str]] = field(default_factory=list)
    meta: dict[str, list[dict]] = field(default_factory=dict)


def preview(db: Session, post: Post) -> dict[str, Any]:
    """A post as its tile shows it: the start of its text and its first file, its library copy's address first."""
    from app.models.media_asset import MediaAsset

    media = (
        db.query(PostMedia)
        .filter(PostMedia.post_id == post.id, PostMedia.status == "uploaded", PostMedia.unplaced.is_(False),
                PostMedia.segment_id.is_(None))
        .order_by(PostMedia.position)
        .first()
    )
    url = kind = None
    if media is not None:
        kind = "gif" if (media.mime_type or "").lower() == "image/gif" else media.media_type
        url = media.public_url
        if media.asset_id is not None:
            url = db.query(MediaAsset.public_url).filter(
                MediaAsset.id == media.asset_id, MediaAsset.user_id == post.user_id, MediaAsset.deleted_at.is_(None),
            ).scalar() or url
    return {"text": " ".join((post.content or "").split())[:TEXT_CHARS], "media_url": url, "media_type": kind}


def status_of(db: Session, post: Post) -> str:
    """``published`` for a post that went out, else its own status."""
    from app.services.post_status import was_ever_delivered

    if post.status in OPEN_STATUSES:
        return post.status
    return "published" if was_ever_delivered(db, post.id, post.user_id) else post.status


def _users_own(db: Session, user_id: Any, post: Post, card: Mapping[str, Any]) -> list[str]:
    """The accounts of ``post`` whose own text is the user's: every one, but for a text the AI wrote — each chat
    that holds this post has it unmarked and word for word as it is now."""
    from app.services.images.post_chat import chats_of_post
    from app.services.post_variants import has_own_version
    from app.services.sessions.post_updates import own_text, own_version_ids

    versions = {str(k): e for k, e in (card.get("per_connection_settings") or {}).items() if has_own_version(e)}
    if not versions:
        return []
    cards = [chat.card for chat in chats_of_post(db, user_id, post.id)]

    def written_by_ai(account: str, entry: Any) -> bool:
        return bool(cards) and all(
            account not in own_version_ids(c)
            and own_text((c.get("per_connection_settings") or {}).get(account)) == own_text(entry)
            for c in cards
        )

    return [account for account, entry in versions.items() if not written_by_ai(account, entry)]


def linked_card(db: Session, user_id: Any, post: Post) -> dict[str, Any]:
    """``post`` as a new board card linked to it, the user's own versions marked."""
    from app.services.sessions.post_updates import OWN_VERSIONS_KEY, marked_own
    from app.services.studio_post_ops import board_post

    card = board_post(post)
    marks = marked_own(card, add=_users_own(db, user_id, post, card))
    return {**card, OWN_VERSIONS_KEY: marks} if marks else card


def _on_board(db: Session, user: User, state: Mapping, posts: list, archived: list, post: Post) -> str:
    """The board id of ``post``'s card, put on the board when it has none (``posts`` and ``archived`` change). The
    card this chat archived comes back under its own id, so its History stays its."""
    from app.agents.tools.post_undo import OPENED_TO_CHANGE
    from app.services.post_restore_order import insert_restored_post

    key = str(post.id)
    known = next((p for p in posts if isinstance(p, dict) and str(p.get("saved_draft_id") or "") == key), None)
    if known is not None:
        return str(known["id"])
    card = {**linked_card(db, user.id, post), OPENED_TO_CHANGE: True}
    old = next((c for c in archived if isinstance(c, dict) and not c.get("original_post_id")
                and str(c.get("saved_draft_id") or "") == key), None)
    if old is not None:
        archived.remove(old)
        card["id"] = old.get("id") or card["id"]
    insert_restored_post(posts, card)
    return str(card["id"])


def _number_files(db: Session, user: User, state: Mapping, posts: list, board_ids: Sequence[str]) -> list:
    """The attached cards' media no live chat file is yet, as unsent chat files. One that cannot be one (a GIF, a
    file too big, a failed read) stays on its post, unnumbered: it never fails the send."""
    from fastapi import HTTPException

    from app.agents.graph.pipeline import post_media
    from app.services.chat_attachments import library

    cards = [p for p in posts if isinstance(p, dict) and str(p.get("id")) in set(board_ids)]
    try:
        media = post_media.read(str(user.id), {**state, "posts": cards})
    except Exception:
        logger.error("[CHAT] attached posts' media not read", exc_info=True,
                     extra={"failure_kind": "attached_post_media"})
        return []
    wanted = [item["id"] for board_id in board_ids for item in media.get(board_id) or [] if not item["chat_ids"]]
    made: list[tuple[ChatAttachment, str]] = []
    for media_id in wanted:
        if len(made) == MAX_FILES:
            break
        try:
            row = db.query(PostMedia).filter(PostMedia.id == UUID(media_id), PostMedia.user_id == user.id).first()
            if row is None:
                continue
            photo = (library.from_library(db, user, row.asset_id, audio=True) if row.asset_id is not None
                     else library.from_post_media(db, user, row))
            made.append((photo, media_id))
        except HTTPException as exc:
            db.rollback()
            logger.info("[CHAT] media %s of an attached post stays unnumbered: %s", media_id, exc.detail)
        except Exception:
            db.rollback()
            logger.error("[CHAT] media %s of an attached post not numbered", media_id, exc_info=True,
                         extra={"failure_kind": "attached_post_media"})
    return made


def attach(db: Session, user: User, state: Mapping, draft_ids: Sequence[UUID], typed: Optional[str]) -> Attached:
    """What ``draft_ids`` and the links in ``typed`` (None: text not the user's own) bring to the chat ``state``.
    The state itself is not written."""
    from app.agents.shared.selection import selection_delta
    from app.services.posts import post_link

    found: list[Post] = []
    facts: list[dict] = []

    def take(post: Optional[Post], url: Optional[str]) -> None:
        if post is not None and post.status in OPEN_STATUSES:
            if post not in found and len(found) < MAX_POSTS:
                found.append(post)
        elif len(facts) < MAX_POSTS:
            facts.append({"url": url} if post is None else {
                "url": url, "post_id": str(post.id), "status": status_of(db, post),
                "text": preview(db, post)["text"],
            })

    for draft_id in dict.fromkeys(draft_ids):
        take(db.query(Post).filter(Post.id == draft_id, Post.user_id == user.id,
                                   Post.status != "session_shadow").first(), None)
    for link in post_link.links_in(typed) if typed else []:
        take(post_link.resolve(db, user.id, link), link.url)
    out = Attached(meta={LINKS_META_KEY: facts} if facts else {})
    if not found:
        return out
    posts = list(state.get("posts") or [])
    archived = list(state.get("archived_posts") or [])
    before = (list(posts), list(archived))
    board_ids: list[str] = []
    for post in found:
        board_id = _on_board(db, user, state, posts, archived, post)
        board_ids.append(board_id)
        out.meta.setdefault(META_KEY, []).append({"id": str(post.id), "board_id": board_id, **preview(db, post)})
    out.delta = selection_delta(board_ids)
    if posts != before[0]:
        out.delta["posts"] = posts
    if archived != before[1]:
        out.delta["archived_posts"] = archived
    out.files = _number_files(db, user, state, posts, board_ids)
    return out


def of_turn(state: Any) -> list[dict]:
    """The posts this turn's message brought (``META_KEY``)."""
    from app.services.chat_attachments.registry import turn_meta

    raw = turn_meta(state).get(META_KEY)
    return [p for p in raw if isinstance(p, dict) and p.get("board_id")] if isinstance(raw, list) else []


def links_of_turn(state: Any) -> list[dict]:
    """The links of this turn's message that opened nothing (``LINKS_META_KEY``)."""
    from app.services.chat_attachments.registry import turn_meta

    raw = turn_meta(state).get(LINKS_META_KEY)
    return [f for f in raw if isinstance(f, dict)] if isinstance(raw, list) else []


__all__ = ["Attached", "LINKS_META_KEY", "MAX_POSTS", "META_KEY", "attach", "linked_card", "links_of_turn", "of_turn",
           "preview", "status_of"]
