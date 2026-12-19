"""The manual "Add to post" of a chat photo (the viewer's menu, the card's "From this chat").

Changes its chat, so it runs under the chat's edit lease (a turn in flight answers
409 ``generation_in_progress``, like every chat edit) on a fresh read of the
session: the photo must be one of this chat's live photos, the post one of its
board posts. A generated image no turn numbered (made after its turn was stopped, or drawn on
a post outside one) has no chat number yet: it gets the next one here (``chat_turn.late``),
written with the attach. The copy is ``attach.attach_chat_photo`` onto the card's post; the
board post then gets ``db_post_id`` (a shadow made for it) and ``media_rev`` +1 in
one state write. A shadow made here whose link cannot be written is removed again.

The Edit Post window opened from the chat (:class:`Window`) names the post it edits and the part as
a library pick does: the copy goes on that very post, or nowhere.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.user import User
from app.services.chat_attachments import new_draft, registry
from app.services.chat_attachments.attach import (
    UNAVAILABLE,
    AttachRefused,
    attach_chat_photo,
    card_target,
    live_photos,
    photo_platform,
    went_out_refusal,
)
from app.services.coded_http_error import SAVE_UNAVAILABLE, CodedHTTPException
from app.services.loop_safe_locks import run_off_loop

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Window:
    """Where the Edit Post window puts the photo: the post it edits, and the part (``media_library_attach.placement``)."""

    draft_id: UUID
    segment_id: Optional[UUID] = None
    unplaced: bool = False


def _unavailable() -> AttachRefused:
    return AttachRefused(
        status.HTTP_404_NOT_FOUND, "This photo is no longer in this chat.", UNAVAILABLE,
    )


def _attach(db: Session, user: User, state: dict, session_id: str, post: dict, attachment_id: UUID, number: int,
            part: int = 1, window: Optional[Window] = None):
    """``(card post id, created shadow?, the new media | None, the new draft made | None, why)``; commits.
    A post that went out takes it on a new draft (``new_draft``: why it was closed) — never from the window."""
    row = live_photos(db, user.id, session_id, [str(attachment_id)]).get(str(attachment_id))
    if row is None:
        db.commit()
        raise _unavailable()
    if window is not None:
        target = _window_target(db, user, state, post, window)
        return (*_copy_onto(db, user, state, target, False, row, number, post, window=window), None, None)
    try:
        target, created = card_target(db, user, state, post)
        return (*_copy_onto(db, user, state, target, created, row, number, post, part), None, None)
    except AttachRefused as refused:
        why = new_draft.refused_why(state, post.get("id"), user.id, refused)
        if why is None:
            raise
    board, target, _swap = new_draft.copy_with_room(db, user, state, post, platform=photo_platform(state, post),
                                                    photos=[row])
    try:
        target_id, _created, media_id = _copy_onto(db, user, {**state, "posts": [*state.get("posts", []), board]},
                                                   target, False, row, number, board, part)
    except BaseException:
        new_draft.discard(db, user, board)
        raise
    return target_id, False, media_id, board, why


def _window_target(db: Session, user: User, state: dict, post: dict, window: Window) -> Post:
    """The post the window edits, while it is the board post's card post and still one that changes; else
    ``saved_draft_gone`` (deleted, archived, published, or the card moved to another post)."""
    card = post.get("saved_draft_id") or post.get("db_post_id")
    row = db.query(Post).filter(Post.id == window.draft_id, Post.user_id == user.id).first()
    if str(card) != str(window.draft_id) or row is None:
        db.commit()
        raise went_out_refusal()
    target, created = card_target(db, user, state, post)
    if target.id != window.draft_id:
        _drop_shadow(db, target.id if created else None)
        raise went_out_refusal()
    return target


def _copy_onto(db: Session, user: User, state: dict, target: Post, created: bool, row, number: int, post: dict,
               part: int = 1, window: Optional[Window] = None):
    """``(card post id, created shadow?, the new media's id | None)``: the photo copied onto ``target``."""
    from app.mcp.errors import McpFailure

    try:
        media = attach_chat_photo(db, user, target.id, row, number=number, platform=photo_platform(state, post),
                                  state=state, part=part,
                                  place=(window.segment_id, window.unplaced) if window is not None else None)
    except HTTPException as exc:
        db.rollback()
        _drop_shadow(db, target.id if created else None)
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "part_out_of_range":
            raise CodedHTTPException(exc.status_code, exc.detail.get("message") or "That part does not exist.",
                                     code="part_out_of_range") from exc
        raise
    except McpFailure as exc:
        db.rollback()
        _drop_shadow(db, target.id if created else None)
        code = "storage_unavailable" if exc.code == "storage_unavailable" else "chat_photo_not_allowed"
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE if code == "storage_unavailable" else status.HTTP_422_UNPROCESSABLE_CONTENT,
            exc.message, code=code,
        ) from exc
    except BaseException:
        db.rollback()
        _drop_shadow(db, target.id if created else None)
        raise
    return target.id, created, media.id if media is not None else None


def _late(db: Session, user: User, session_id: str, state: dict):
    """This chat's generated photos no turn numbered (``images.chat_turn.late``)."""
    from app.services.images.chat_turn import late

    return late(db, user.id, session_id, state)


def _drop_shadow(db: Session, shadow_id: Optional[UUID]) -> None:
    """A shadow made by this request and never linked to its board post: gone again."""
    if shadow_id is None:
        return
    from app.services.media import delete_post_media

    try:
        delete_post_media(db, shadow_id)
        db.query(Post).filter(Post.id == shadow_id, Post.status == "session_shadow").delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()
        logger.error("Unlinked chat-photo shadow %s not removed", shadow_id, exc_info=True)


def _media(db: Session, post_id: UUID) -> list:
    """The post's media as the API shows it, read off the event loop."""
    from app.schemas.post_media import PostMediaResponse
    from app.services.media import get_post_media

    shown = [PostMediaResponse.model_validate(m) for m in get_post_media(db, post_id) or []]
    db.commit()
    return shown


async def attach_to_board_post(db: Session, user: User, attachment_id: UUID, session_id: str, post_id: str,
                               part: int = 1, window: Optional[Window] = None) -> dict:
    """Copy the chat photo onto the board post's card (``part``: that thread part); the post's media after it. A post
    that went out (``closed``): onto a new draft, a copy of it added to the board (``new_post_id``). ``window``: onto
    the post the Edit Post window edits (:class:`Window`)."""
    from app.services.adk_session import get_session, session_exists, update_session_state
    from app.services.session_edit_lease import async_session_edit_lease

    # Ownership before the lease: the lease is keyed by the session id alone, so
    # taking it for a chat this user does not own would block its real owner.
    if not await session_exists(user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(user.id, session_id) as token:
        session = await get_session(user.id, session_id, with_events=False)
        if session is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        state = dict(session.state or {})
        late: dict = {}
        if str(attachment_id) not in registry.by_id(state):
            # A generated image no turn numbered: numbered here, as the next turn would
            # (``images.chat_turn.late``), and written with the attach.
            found = await run_off_loop(_late, db, user, session_id, state)
            late, state = found.delta(state), found.over(state)
        entry = registry.by_id(state).get(str(attachment_id))
        if entry is None or str(attachment_id) in registry.removed_ids(state) or not isinstance(entry.get("n"), int):
            raise _unavailable()
        posts = [dict(p) for p in state.get("posts") or [] if isinstance(p, dict)]
        post = next((p for p in posts if p.get("id") == post_id), None)
        if post is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session post not found")
        card_id, created, media_id, made, why = await run_off_loop(
            _attach, db, user, state, session_id, post, attachment_id, entry["n"], part, window,
        )
        added = media_id is not None
        if created or added or late or made:
            if created:
                post["db_post_id"] = str(card_id)
            if added and made is None:
                post["media_rev"] = int(post.get("media_rev") or 0) + 1
            delta: dict = {**late,
                           "posts": [post if p.get("id") == post_id else p for p in posts] + ([made] if made else [])}
            marked = registry.marked_put_on_post(state, [str(attachment_id)]) if added else None
            if marked is not None:
                delta[registry.REGISTRY_KEY] = marked
            try:
                saved = await update_session_state(
                    user.id, session_id, delta, with_events=False, edit_lease_token=token,
                )
            except Exception:
                saved = None
            if saved is None:
                if created:
                    await run_off_loop(_drop_shadow, db, card_id)
                if made:
                    await run_off_loop(new_draft.discard, db, user, made)
                raise CodedHTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE, "Couldn't save right now. Try again.", code=SAVE_UNAVAILABLE,
                )
        media = await run_off_loop(_media, db, card_id)
    return {
        "post_id": card_id, "db_post_id": card_id if created else None, "added": added, "media": media,
        "media_id": media_id, "photo_n": entry["n"], "new_post_id": made["id"] if made else None, "closed": why,
    }
