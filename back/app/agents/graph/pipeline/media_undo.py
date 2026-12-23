"""The turn's media undo record: what a chat media change did to a board post, to undo.

A photo put on a post, a library file added, media taken off or alt text written changes no post text and
no setup field, so neither History (``post_undo.turn_change``) nor ``setup_undo`` saw it: "undo" right after
"attach photo 3 to post 2" took back the change before it (the post's arrival: an archive offer). Each chat
media step (``post_photos.edit_attach_photos`` / ``edit_remove_media``, :func:`recorded`) reads the board
posts' media on every part before and after it and records each post it changed::

    state["_turn_media_undo"] = [
        {"post_id": <board post id>, "card": <the DB post the media live on>,
         "before": [{"id", "asset_id", "alt", "file_name", "part"}, ...], "after": [...]},   # part by part, sent order
    ]

(``part``: the thread part, 1-based; a record without it is part 1's.)

One entry per post, its ``before`` the earliest of the turn. The runner folds it into ``_last_change`` as
its ``media`` half (``post_undo.change_delta``) and clears it; ``manage_undo`` restores it
(:func:`restore_media`): only what the change did — the media it added come off, the media it took off
come back from the library copy, one whose picture it changed shows its own again, an alt it wrote goes back — so a hand edit since on the post stays. The
restore records its own change the same way, so a second "undo" redoes it.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import uuid
from typing import Any, Awaitable, Callable, Mapping, Optional

logger = logging.getLogger(__name__)

TURN_MEDIA_UNDO_KEY = "_turn_media_undo"


def _rows(db, user_id, card: str) -> list[dict]:
    from app.models.post_media import PostMedia
    from app.models.post_segment import PostSegment

    post_id = uuid.UUID(card)
    parts = dict(db.query(PostSegment.id, PostSegment.position)
                 .filter(PostSegment.post_id == post_id, PostSegment.user_id == user_id).all())
    rows = (
        db.query(PostMedia)
        .filter(PostMedia.post_id == post_id, PostMedia.user_id == user_id,
                PostMedia.status == "uploaded", PostMedia.unplaced.is_(False))
        .order_by(PostMedia.position)
        .all()
    )
    part_of = {r.id: 1 if r.segment_id is None else int(parts[r.segment_id]) + 1
               for r in rows if r.segment_id is None or r.segment_id in parts}
    return [{"id": str(r.id), "asset_id": str(r.asset_id) if r.asset_id else None, "alt": r.alt_text,
             "file_name": r.file_name, "part": part_of[r.id]}
            for r in sorted((r for r in rows if r.id in part_of), key=lambda r: (part_of[r.id], r.position))]


def read(user_id: str, state: Mapping) -> dict[str, dict]:
    """``{board post id: {"card", "media"}}`` for the board's posts (blocking; its own DB session)."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.sessions.posts import card_post_id

    posts = [p for p in state.get("posts") or [] if isinstance(p, dict) and p.get("id")]
    if not posts:
        return {}
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return {}
        out: dict[str, dict] = {}
        for post in posts:
            card = card_post_id(db, user, post)
            try:
                out[str(post["id"])] = {"card": str(uuid.UUID(str(card))), "media": _rows(db, user.id, str(card))}
            except (TypeError, ValueError):
                out[str(post["id"])] = {"card": None, "media": []}
        return out
    finally:
        db.close()


async def snapshot(state: Any) -> Optional[dict[str, dict]]:
    """The board's media now, None when it cannot be read (no record then: never a wrong undo)."""
    user_id = state.get("_user_id")
    if not user_id:
        return None
    plain = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    try:
        return await asyncio.to_thread(read, str(user_id), plain)
    except Exception:
        logger.warning("[GRAPH] media undo: board media not read", exc_info=True)
        return None


def record(state: Any, before: Mapping[str, dict], after: Mapping[str, dict], thread: bool = False) -> None:
    """Record each board post whose media ``before`` -> ``after`` changed (a post with no card before
    takes its card from after: a shadow the step made). A post new to the board is not recorded: its
    undo is its archive offer. ``thread``: a thread edit removed, merged or moved parts and their media with them:
    its undo lays the card's media out by part again once the text is back (:func:`_relayout`)."""
    rows = [dict(r) for r in state.get(TURN_MEDIA_UNDO_KEY) or [] if isinstance(r, Mapping)]
    for post_id, now in after.items():
        was = before.get(post_id)
        if was is None or not now.get("card") or was.get("media") == now.get("media"):
            continue
        entry = next((r for r in rows if r.get("post_id") == post_id), None)
        if entry is None:
            entry = {"post_id": post_id, "card": now["card"], "before": list(was.get("media") or []),
                     "after": list(now["media"])}
            rows.append(entry)
        else:
            entry.update(card=now["card"], after=list(now["media"]))
        if thread:
            entry["thread"] = True
    state[TURN_MEDIA_UNDO_KEY] = rows


def recorded(func: Callable[..., Awaitable[list[str]]]) -> Callable[..., Awaitable[list[str]]]:
    """A chat media step whose change is recorded for undo (module docstring)."""

    @functools.wraps(func)
    async def step(state: Any, plan: Any) -> list[str]:
        before = await snapshot(state)
        try:
            return await func(state, plan)
        finally:
            after = await snapshot(state) if before is not None else None
            if after is not None:
                record(state, before, after)

    return step


def turn_half(start_state: Mapping, entries: Any, live: list[str]) -> list[dict]:
    """The record as the undo reads it: entries of live posts, none left from a turn that never folded
    (an entry the turn started with is not this turn's)."""
    stale = [r for r in start_state.get(TURN_MEDIA_UNDO_KEY) or [] if isinstance(r, Mapping)]
    alive = set(live)
    return [dict(r) for r in entries or [] if isinstance(r, Mapping) and r not in stale
            and str(r.get("post_id")) in alive and r.get("card")]


# --- the undo -------------------------------------------------------------------------------- #
GONE_OUT = "has gone out, so its media stay as they are"
NOT_KEPT = "a media file it had is no longer in your library"


def _relayout(db, user, post, entry: Mapping) -> None:
    """A thread edit's undo (``entry["thread"]``): the card's parts set to the text the undo put back
    (``entry["parts"]``) and each media it held before on its part again — a row the edit took off (unplaced,
    ``posts.parts_by_origin``) placed back, one merged onto another part moved home; media put on since keep their
    part number (the last part past the end). A media row the sweep already dropped comes back from the library
    after this (:func:`_restore_one`)."""
    from app.models.post_media import PostMedia
    from app.schemas.post import PartInput
    from app.services.posts.parts import apply_thread_parts

    texts = [str(t) for t in entry.get("parts") or [] if str(t).strip()]
    if not texts:
        return
    rows = {str(r.id): r for r in db.query(PostMedia).filter(PostMedia.post_id == post.id,
                                                             PostMedia.user_id == user.id).all()}
    by_part: dict[int, list] = {}
    before_ids = set()
    for item in entry.get("before") or []:
        before_ids.add(item["id"])
        if item["id"] in rows:
            by_part.setdefault(min(int(item.get("part") or 1), len(texts)), []).append(rows[item["id"]].id)
    for item in _rows(db, user.id, str(post.id)):
        if item["id"] not in before_ids:
            by_part.setdefault(min(int(item.get("part") or 1), len(texts)), []).append(uuid.UUID(item["id"]))
    segments = sorted(post.segments or [], key=lambda s: s.position)
    parts = [PartInput(content=texts[0], media_ids=by_part.get(1, []))]
    parts += [PartInput(id=segments[i - 2].id if i - 2 < len(segments) else None, content=text,
                        media_ids=by_part.get(i, [])) for i, text in enumerate(texts[1:], 2)]
    apply_thread_parts(db, post, parts, user.id)
    db.flush()


def _restore_one(db, user, entry: Mapping) -> Optional[str]:
    """Put one post's media back (module docstring); a refusal's reason, else None."""
    from app.models.post import Post
    from app.models.post_media import PostMedia
    from app.services.chat_attachments.attach import went_out
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.media import delete_media
    from app.services.coded_http_error import CodedHTTPException
    from app.services.media_library_attach import attach_from_library
    from app.services.posts import refuse_if_mid_publish
    from app.services.posts.media_swap import swap_media
    from app.services.posts.locking import lock_post

    card = uuid.UUID(str(entry["card"]))
    if not lock_post(db, user.id, card):
        return GONE_OUT
    post = db.query(Post).filter(Post.id == card, Post.user_id == user.id).one()
    if went_out(db, user.id, post):
        return GONE_OUT
    refuse_if_mid_publish(db, [card], user.id)
    if entry.get("thread"):
        _relayout(db, user, post, entry)
    before = list(entry.get("before") or [])
    after_ids = {m["id"] for m in entry.get("after") or []}
    after_alt = {m["id"]: m.get("alt") for m in entry.get("after") or []}
    after_file = {m["id"]: m.get("asset_id") for m in entry.get("after") or []}
    before_ids = {m["id"] for m in before}
    current = {m["id"]: m for m in _rows(db, user.id, str(card))}
    release_for_owner_edit(db, user_id=user.id, post_id=card)
    for media_id in [i for i in current if i in after_ids and i not in before_ids]:
        delete_media(db, user.id, uuid.UUID(media_id))  # the media the change put on
    note = None
    for item in before:  # the same media with another picture (put on a background): its own picture back
        was, now = item.get("asset_id"), current.get(item["id"])
        if now is None or was == after_file.get(item["id"], was) or now["asset_id"] != after_file[item["id"]]:
            continue
        try:
            swap_media(db, user, card, uuid.UUID(item["id"]), uuid.UUID(str(was)), file_name=item.get("file_name"))
        except (CodedHTTPException, ValueError):
            note = NOT_KEPT
    new_ids: dict[str, str] = {}
    for item in [m for m in before if m["id"] not in after_ids and m["id"] not in current]:
        if not item.get("asset_id"):
            note = NOT_KEPT
            continue
        try:
            # Its own name back: a chat photo stays one ("replace with photo 1" and a second attach see it).
            made = attach_from_library(db, user, card, uuid.UUID(item["asset_id"]), file_name=item.get("file_name"),
                                       part=int(item.get("part") or 1))
        except Exception as exc:  # the file left the library, the post is full
            db.rollback()
            logger.info("[GRAPH] media undo: %s not put back on %s: %s", item["id"], card, exc)
            note = NOT_KEPT
            continue
        new_ids[item["id"]] = str(made.id)
    rows = {str(r.id): r for r in db.query(PostMedia).filter(PostMedia.post_id == card,
                                                             PostMedia.user_id == user.id).all()}
    for item in before:
        row = rows.get(new_ids.get(item["id"], item["id"]))
        if row is None:
            continue
        if item["id"] in new_ids or (item["id"] in after_alt and row.alt_text == after_alt[item["id"]]):
            row.alt_text = item.get("alt")  # an alt the change wrote (a hand edit since stays)
    order = [new_ids.get(m["id"], m["id"]) for m in before]
    by_part: dict = {}
    for row in rows.values():
        if not row.unplaced and row.status == "uploaded":
            by_part.setdefault(row.segment_id, []).append(row)
    for held in by_part.values():  # each part back in its order before
        placed = sorted(held, key=lambda r: (order.index(str(r.id)) if str(r.id) in order else len(order), r.position))
        for position, row in enumerate(placed):
            row.position = position
    db.commit()
    return note


def _restore(user_id: str, entries: list[dict]) -> dict[str, Optional[str]]:
    from app.database import SessionLocal
    from app.models.user import User

    out: dict[str, Optional[str]] = {}
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        for entry in entries:
            if user is None:
                out[str(entry["post_id"])] = GONE_OUT
                continue
            try:
                out[str(entry["post_id"])] = _restore_one(db, user, entry)
            except Exception as exc:  # mid-publish (409), the post gone
                db.rollback()
                logger.info("[GRAPH] media undo refused on %s: %s", entry.get("post_id"), exc)
                out[str(entry["post_id"])] = GONE_OUT
        return out
    finally:
        db.close()


def _staged_texts(state: Any, post_id: Any) -> list[str]:
    """The part texts an undo staged back (a post that was single: its one text), or none."""
    update = state.get(f"_pending_update:{post_id}") or {}
    if "parts" not in update:
        return []
    return list(update["parts"] or [update.get("content") or ""])


async def restore_media(state: Any, entries: list[dict]) -> tuple[list[str], list[str]]:
    """The media half of an undo: ``(done board post ids, notes)``; recorded as this turn's change."""
    from app.agents.graph.pipeline.turn_headline import board_number

    user_id = state.get("_user_id")
    if not user_id or not entries:
        return [], []
    # A thread edit's entry lays the card out by the text the undo staged back (``post_undo.stage_revert``).
    entries = [{**e, "parts": _staged_texts(state, e.get("post_id"))} if e.get("thread") else e for e in entries]
    before = await snapshot(state)
    outcomes = await asyncio.to_thread(_restore, str(user_id), entries)
    after = await snapshot(state) if before is not None else None
    if after is not None:
        record(state, before, after)
    board = [p for p in state.get("posts") or [] if isinstance(p, dict)]
    changed = {pid for pid, now in (after or {}).items() if (before or {}).get(pid, {}).get("media") != now.get("media")}
    state["posts"] = [{**p, "media_rev": int(p.get("media_rev") or 0) + 1} if str(p.get("id")) in changed else p
                      for p in board]
    done = [pid for pid, why in outcomes.items() if why is None or pid in changed]
    notes = [f"{'Post ' + str(board_number(board, pid)) if board_number(board, pid) else 'The post'} {why}."
             for pid, why in outcomes.items() if why]
    return done, notes


__all__ = ["TURN_MEDIA_UNDO_KEY", "record", "recorded", "restore_media", "snapshot", "turn_half"]
