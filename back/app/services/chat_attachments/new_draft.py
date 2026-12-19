"""A chat photo for a post that went out: a new draft.

A board post that is published — or published and then deleted from its network —
can take no new media as it is (its draft is archived, ``studio_actions.saved_draft``
→ ``already_published``; a shadow its card sent is no longer editable). Every path
that puts a chat photo on a post — the card's button (``post_attach``), an image
turn's placement (``images.chat_turn``) and "add photo 2 to post 1"
(``agents/graph/pipeline/post_photos``) — then makes a new board post instead: a
copy of the post (its saved draft duplicated as a new draft — text, parts, media,
labels, account: ``studio_actions.duplicate`` — else the card with its shadow's
media copied) that takes the photo. A copy at its image limit carries the photo:
the copy of the image a redraw replaces comes off, else the last media that leave
no room. Why the post was closed is read off the board as the session shows it
(``board_view.read_board``: ``published``, ``deleted`` from its network), never
the placement stored in state, which is stale until the board is read.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional, Sequence
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.user import User

logger = logging.getLogger(__name__)

PUBLISHED = "published"
DELETED = "deleted"


def closed_why(state: Optional[dict], post_id: Any, user_id: Any) -> Optional[str]:
    """Why the board post takes no new media as it is: :data:`PUBLISHED`, :data:`DELETED`
    (from its network after it went out), else None. Blocking (its own DB session)."""
    from app.services.sessions.board_view import read_board

    view = {**(state or {}), "_user_id": str(user_id)}
    placement = (read_board(view).get("placements") or {}).get(str(post_id))
    if not isinstance(placement, dict) or placement.get("state") != "published":
        return None
    return DELETED if placement.get("deleted") else PUBLISHED


def refused_why(state: Optional[dict], post_id: Any, user_id: Any, refused: Any) -> Optional[str]:
    """Why the board post an attach refusal (``attach.AttachRefused``) names takes no new media:
    :func:`closed_why`'s read of the board, else :data:`PUBLISHED` when the refusal itself saw the post
    went out (``attach.went_out`` — a card linked by its shadow alone, which the board reads only for
    a Publish now). None for any other refusal: it stands."""
    from app.services.coded_http_error import SAVED_DRAFT_GONE

    if getattr(refused, "code", None) != SAVED_DRAFT_GONE:
        return None
    return closed_why(state, post_id, user_id) or (
        PUBLISHED if (getattr(refused, "fields", None) or {}).get("went_out") else None)


def _copy(db: Session, user: User, post: dict) -> dict:
    """A new board post copying ``post``: its saved draft duplicated as a new draft — with
    the media its card shows, its shadow's once the draft went out (``sessions/posts.
    card_post_id``) — else the card itself with its shadow's media copied to a shadow of its own."""
    from app.services import studio_actions

    if post.get("saved_draft_id"):
        _result, copy = studio_actions.duplicate(db, user, post["saved_draft_id"])
        if copy is not None:
            _shown_media(db, user, post.get("db_post_id"), copy)
            board = studio_actions.board_post(copy)
            board["content_platform"] = post.get("content_platform")
            return board
    now = datetime.now(timezone.utc).isoformat()
    board = {k: v for k, v in post.items()
             if k not in ("id", "saved_draft_id", "saved_revision", "placement", "db_post_id", "media_rev")}
    board.update(id=str(uuid4()), created_at=now, updated_at=now)
    if post.get("db_post_id"):
        _result, shadow = studio_actions.duplicate(db, user, post["db_post_id"], shadow=True)
        if shadow is not None:
            board["db_post_id"] = str(shadow.id)
    return board


def _shown_media(db: Session, user: User, shadow_id: Any, copy: Post) -> None:
    """The copy takes the media of the card's shadow (``shadow_id``), when it has one, in
    place of the published draft's — the media the card showed (its parts by position)."""
    from app.services.chat_attachments.attach import remove_media
    from app.services.media import copy_post_media
    from app.services.studio_actions import _owned_post

    shadow = _owned_post(db, user, shadow_id) if shadow_id else None
    if shadow is None:
        return
    from app.models.post_media import PostMedia

    if not db.query(PostMedia.id).filter(PostMedia.post_id == shadow.id, PostMedia.status == "uploaded").first():
        return
    remove_media(db, user, copy.id, [m.id for m in db.query(PostMedia.id).filter(PostMedia.post_id == copy.id)])
    parts = dict(zip((s.id for s in sorted(shadow.segments, key=lambda s: s.position)),
                     (s.id for s in sorted(copy.segments, key=lambda s: s.position))))
    copy_post_media(db, shadow.id, copy.id, user.id, parts)


def _counterpart(source: Optional[UUID], held: list) -> Optional[UUID]:
    """The copy of ``source`` (a media on the closed post) among the new draft's media."""
    same = [m for m in held if source is not None and m.copied_from_id == source]
    return same[0].id if same else None


def copy_with_room(
    db: Session, user: User, state: Optional[dict], post: dict, *, platform: str, adding: int = 1,
    replacing: Optional[UUID] = None, replace_chat: Optional[set] = None, photos: Sequence = (),
) -> tuple[dict, Post, Optional[UUID]]:
    """``(the new board post, the post its media lives on, the copy of the media a redraw
    replaces)``: a copy of the closed ``post`` with room for ``adding`` images — the
    replaced image's copy left for the caller to replace, else its last media taken off
    until they fit (the network's limit and media rule, ``attach.room_refusal``).
    ``replace_chat``: a chat "use this photo instead" — the copy's earlier chat photos come
    off first but these photo keys (``attach.remove_chat_photos``, the
    copy kept the old photo beside the new one). ``photos``: the chat photos about to go on
    one the copy already holds needs no room (an image came
    off for a photo the attach then found there). A redraw of a later thread part's image takes that
    image's place, so nothing comes off part 1 for it. Commits; a failure part-way
    leaves no copy behind; :func:`discard` undoes it."""
    from app.services.sessions.account_set import stamp

    # The copy goes where the card went, as its own accounts: a later "Write for" never moves it.
    board = stamp(state or {}, _copy(db, user, post))
    try:
        target, swap = _make_room(db, user, state, board, platform=platform, adding=adding, replacing=replacing,
                                  replace_chat=replace_chat, photos=photos)
    except BaseException:
        discard(db, user, board)
        raise
    board["media_rev"] = 1
    return board, target, swap


def _make_room(db: Session, user: User, state: Optional[dict], board: dict, *, platform: str, adding: int,
               replacing: Optional[UUID], replace_chat: Optional[set], photos: Sequence):
    """:func:`copy_with_room`'s second half on the copy ``board``: ``(the post its media lives on, the
    copy of the media a redraw replaces)``."""
    from app.services.chat_attachments.attach import (
        card_target, is_photo, post_media_limit, remove_chat_photos, remove_media, room_refusal,
    )
    from app.services.posts.media_from_url import _existing_part_media
    from app.services.posts.media_url_rules import _Candidate
    from app.services.publish_media_preflight import uploaded_post_media

    view = {**(state or {}), "posts": [*((state or {}).get("posts") or []), board]}
    target, created = card_target(db, user, view, board)
    if created:
        board["db_post_id"] = str(target.id)
    if replace_chat is not None:
        remove_chat_photos(db, user, target.id, replace_chat)
    held = list(_existing_part_media(db, target, 1))
    swap = _counterpart(replacing, held)
    if swap is None and replacing is not None and (swap := _counterpart(replacing, list(uploaded_post_media(db, target)))):
        adding -= 1  # it goes in a later part's image's place: part 1 needs no room for it
    adding -= sum(any(is_photo(m, photo) for m in held) for photo in photos)
    kept = [m for m in held if m.id != swap]
    dropped, others = [], [_Candidate("image", "image/png") for _ in range(adding - 1)]
    max_items = post_media_limit(db, target, platform)
    while adding > 0 and kept and room_refusal(platform, [*kept, *others], max_items=max_items) is not None:
        dropped.append(kept.pop())
    if dropped:
        remove_media(db, user, target.id, [m.id for m in dropped])
    db.commit()
    return target, swap


def discard(db: Session, user: User, board: dict) -> None:
    """A copy whose photo did not go on: gone again (best effort, logged)."""
    from app.services.posts.crud import delete_post

    db.rollback()
    for key in ("saved_draft_id", "db_post_id"):
        try:
            if board.get(key):
                delete_post(db, user, UUID(str(board[key])))
        except Exception:  # noqa: BLE001 - an orphan draft only costs a row
            db.rollback()
            logger.error("Unused copy %s of a closed post not removed", board.get(key), exc_info=True)


def made_line(source_n: Optional[int], new_n: Optional[int], why: str, network: str, what: str) -> str:
    """The reply's line: "Post 1 is already published, so I made post 2 — a draft with this image."."""
    src = f"Post {source_n}" if source_n else "That post"
    state = f"was deleted from {network}" if why == DELETED else "is already published"
    new = f"post {new_n}" if new_n else "a new post"
    return f"{src} {state}, so I made {new} — a draft with {what}."


__all__ = ["DELETED", "PUBLISHED", "closed_why", "copy_with_room", "discard", "made_line"]
