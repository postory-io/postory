"""A chat photo put in place of another version of its image on the board's posts.

One swap, three callers: the card's "Replace on posts …" (``POST /api/chat-attachments/{id}/replace``), chat v2's
``use_version`` and an image turn's replace (``images.chat_turn``, through :func:`put_in_place`). The photo takes
the line and part of the newest other version (``images.versions.to_replace``) on each part of a post that holds
one; the version that comes off stays in the chat and the library. The server picks the media, the client names
only the photo and, when it wants fewer, the posts.

Each post is its own outcome with a code: ``already_on_post``, ``no_version`` (it holds none),
``post_closed`` (it went out: never changed), ``post_gone``, or the attach's own. One failing never stops the rest.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.user import User
from app.services.chat_attachments import registry
from app.services.chat_attachments.attach import (
    AttachRefused,
    attach_chat_photo,
    card_target,
    file_photo_key,
    live_photos,
    photo_platform,
)
from app.services.coded_http_error import SAVE_UNAVAILABLE, SAVED_DRAFT_GONE, CodedHTTPException

logger = logging.getLogger(__name__)

ALREADY = "already_on_post"
NO_VERSION = "no_version"
POST_CLOSED = "post_closed"
POST_GONE = "post_gone"
POST_UNAVAILABLE = "post_unavailable"


@dataclass
class Swapped:
    """What became of one board post."""

    post_id: str
    number: Optional[int] = None
    db_post_id: Optional[UUID] = None
    #: ``{media_id, replaced_media_id, part, photo_id}`` per image swapped (``photo_id``: the version that came off).
    swaps: list[dict] = field(default_factory=list)
    code: Optional[str] = None
    message: Optional[str] = None


def put_in_place(db: Session, user: User, post_id: UUID, photo, *, number: int, platform: str, old_id: UUID, part: int,
                 state: Optional[dict]):
    """``(media, replaced)``: the chat photo copied onto the post's ``part`` in the place of ``old_id``, its position
    and all; ``media`` None when that part holds it already. Raises the attach's refusals."""
    from app.services.images.store import take_place

    media = attach_chat_photo(db, user, post_id, photo, number=number, platform=platform, replacing=old_id,
                              state=state, part=part)
    return media, media is not None and take_place(db, user, media, old_id)


def swap_on_post(db: Session, user: User, state: dict, post: dict, photo, number: int, *,
                 entries: Iterable[dict], assets: dict[str, str], of: frozenset[str]) -> Swapped:
    """The photo in place of the newest other version of its family ``of`` on each part of the board post."""
    from app.mcp.errors import McpFailure
    from app.services.chat_attachments.post_attach import _drop_shadow
    from app.services.images import versions

    out = Swapped(str(post.get("id")))
    if not (post.get("saved_draft_id") or post.get("db_post_id")):
        out.code = NO_VERSION
        return out
    try:
        target, created = card_target(db, user, state, post)
        if created:  # its shadow is gone, so it holds no image: none is made for a swap
            _drop_shadow(db, target.id)
            out.code = NO_VERSION
            return out
        out.db_post_id = target.id
        items = versions.copies(db, user.id, [target.id], entries, assets).get(target.id) or []
        if versions.stands(items, photo.id):
            out.code = ALREADY
            return out
        old = versions.to_replace(items, of, versions.numbers(entries), photo_id=photo.id)
        if not old:
            out.code = NO_VERSION
            return out
        for item in old:
            media, replaced = put_in_place(
                db, user, target.id, photo, number=number, platform=photo_platform(state, post),
                old_id=UUID(item["id"]), part=item["part"], state=state)
            if media is not None and replaced:
                key = file_photo_key(item["file_name"])
                out.swaps.append({
                    "media_id": str(media.id), "replaced_media_id": item["id"], "part": item["part"],
                    "photo_id": next((i for i in item["chat_ids"] if key and i.replace("-", "").startswith(key)),
                                     item["chat_ids"][0]),
                })
    except AttachRefused as refused:
        db.rollback()
        closed = bool((getattr(refused, "fields", None) or {}).get("went_out")) or _went_out(state, post, user, refused)
        out.code = (POST_CLOSED if closed else POST_GONE) if refused.code == SAVED_DRAFT_GONE else refused.code
        out.message = refused.message
    except McpFailure as exc:
        db.rollback()
        out.code, out.message = exc.code, exc.message
    except HTTPException as exc:  # mid-publish, the upload quota
        db.rollback()
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": exc.detail}
        out.code = getattr(exc, "code", None) or detail.get("code") or POST_UNAVAILABLE
        out.message = detail.get("message")
    except Exception:  # noqa: BLE001 - this post keeps its image; the others go on
        db.rollback()
        logger.error("chat photo %s not swapped on post %s", photo.id, post.get("id"), exc_info=True,
                     extra={"failure_kind": "chat_photo_replace"})
        out.code = POST_UNAVAILABLE
    if out.swaps:
        out.code = out.message = None  # it went on: a later part's refusal leaves that part as it was
    return out


def changeable(db: Session, user_id, board: dict) -> set[UUID]:
    """The DB post ids of ``board`` (``image_offers.board_posts``) a swap may change now: a draft or scheduled post,
    a card's shadow; never one that went out, was archived or is mid-publish. One read for the session GET; the swap
    itself checks each under its lock."""
    from app.models.post import Post
    from app.models.scheduled_post import ScheduledPost
    from app.services.chat_attachments.attach import went_out

    if not board:
        return set()
    out = set()
    for row in db.query(Post).filter(Post.id.in_(list(board)), Post.user_id == user_id).all():
        saved = bool(board[row.id][2].get("saved_draft_id"))
        if row.status not in (("draft", "scheduled") if saved else ("draft", "scheduled", "session_shadow", "archived")):
            continue
        if not went_out(db, user_id, row):
            out.add(row.id)
    if out:
        out -= {i for (i,) in db.query(ScheduledPost.post_id).filter(
            ScheduledPost.post_id.in_(list(out)), ScheduledPost.user_id == user_id, ScheduledPost.status == "publishing")}
    return out


def _went_out(state: dict, post: dict, user: User, refused: AttachRefused) -> bool:
    from app.services.chat_attachments import new_draft

    return new_draft.refused_why(state, post.get("id"), user.id, refused) is not None


def swap(db: Session, user: User, session_id: str, state: dict, photo_id: str,
         post_ids: Optional[list[str]]) -> tuple[int, list[Swapped]]:
    """``(the photo's chat number, what became of each post)``: on ``post_ids``, else on every board post holding
    another version and not this one (a post that went out is then skipped, unsaid). Blocking; commits. Raises
    ``chat_photo_unavailable``."""
    from app.services.chat_attachments.post_attach import _unavailable
    from app.services.images import versions

    entries = registry.registry(state)
    entry = next((e for e in entries if str(e["id"]) == str(photo_id)), None)
    photo = live_photos(db, user.id, session_id, [str(photo_id)]).get(str(photo_id))
    if entry is None or photo is None or str(photo_id) in registry.removed_ids(state) or not isinstance(entry.get("n"), int):
        db.commit()
        raise _unavailable()
    assets = versions.photo_assets(db, user.id, entries)
    of = versions.family(versions.families(state, entries=entries, assets=assets), photo_id)
    board = [p for p in state.get("posts") or [] if isinstance(p, dict) and p.get("id")]
    number_of = {str(p["id"]): i for i, p in enumerate(board, 1)}
    out: list[Swapped] = []
    for post in board:
        if post_ids is not None and str(post["id"]) not in {str(i) for i in post_ids}:
            continue
        done = swap_on_post(db, user, state, post, photo, int(entry["n"]), entries=entries, assets=assets, of=of)
        done.number = number_of[str(post["id"])]
        if post_ids is None and done.code in (NO_VERSION, ALREADY, POST_CLOSED):
            continue
        out.append(done)
    out += [Swapped(str(i), code=POST_GONE) for i in dict.fromkeys(post_ids or []) if str(i) not in number_of]
    db.commit()
    return int(entry["n"]), out


def swapped_delta(state: Any, photo_id: str, done: list[Swapped]) -> dict:
    """The chat state after the swaps: each changed post's media re-read (``media_rev``), the photo and the versions
    that came off marked (``registry.PUT_ON_POST``); ``{}`` when nothing changed."""
    changed = {d.post_id for d in done if d.swaps}
    delta: dict = {}
    if changed:
        delta["posts"] = [
            {**p, "media_rev": int(p.get("media_rev") or 0) + 1}
            if isinstance(p, dict) and str(p.get("id")) in changed else p for p in state.get("posts") or []
        ]
    marked = registry.marked_put_on_post(state, [photo_id, *(s["photo_id"] for d in done for s in d.swaps)]) \
        if changed else None
    if marked is not None:
        delta[registry.REGISTRY_KEY] = marked
    return delta


async def replace_on_board(db: Session, user: User, attachment_id: UUID, session_id: str,
                           post_ids: Optional[list[str]]) -> dict:
    """The card's Replace: :func:`swap` under the chat's edit lease, one state write (``post_attach``'s rules)."""
    from app.services.adk_session import get_session, session_exists, update_session_state
    from app.services.chat_attachments.post_attach import _late, _media
    from app.services.loop_safe_locks import run_off_loop
    from app.services.session_edit_lease import async_session_edit_lease

    photo_id = str(attachment_id)
    # Ownership before the lease (``attach_to_board_post``'s reason).
    if not await session_exists(user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(user.id, session_id) as token:
        session = await get_session(user.id, session_id, with_events=False)
        if session is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        state = dict(session.state or {})
        late: dict = {}
        if photo_id not in registry.by_id(state):
            found = await run_off_loop(_late, db, user, session_id, state)
            late, state = found.delta(state), found.over(state)
        number, done = await run_off_loop(swap, db, user, session_id, state, photo_id, post_ids)
        delta = {**late, **swapped_delta(state, photo_id, done)}
        if delta:
            try:
                saved = await update_session_state(user.id, session_id, delta, with_events=False, edit_lease_token=token)
            except Exception:
                saved = None
            if saved is None:
                raise CodedHTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE, "Couldn't save right now. Try again.", code=SAVE_UNAVAILABLE,
                )
        failed = [d for d in done if d.code and d.code != ALREADY]
        if failed and len(failed) == len(done):
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT, failed[0].message or "The image couldn't be put on that post.",
                code=failed[0].code,
            )
        posts = []
        for d in done:
            media = await run_off_loop(_media, db, d.db_post_id) if d.swaps else []
            posts.append({"post_id": d.post_id, "number": d.number, "replaced": len(d.swaps), "code": d.code,
                          "media": media})
    return {"photo_n": number, "posts": posts}


__all__ = ["ALREADY", "NO_VERSION", "POST_CLOSED", "POST_GONE", "Swapped", "changeable", "put_in_place", "replace_on_board", "swap",
           "swap_on_post", "swapped_delta"]
