"""A thread edit that removes, adds or moves parts keeps each part's media on its part.

The thread core changes a board post's parts in session state (plain strings); its card post — the media
shadow, or the saved draft — was then synced BY ORDER (``posts.sync_shadow_thread_text`` after the run,
``studio_drafts.update_session_draft`` in the turn): "delete part 2" of a three-part thread put part 2's photo
under part 3's text and dropped part 3's photo with its segment. ``thread_apply`` now records where each new part
came from (:data:`PART_ORIGIN_KEY`, the apply's own tags) and, before anything else reads the card post, re-homes
the parts by it (``posts.parts_by_origin``): the shadow here, the saved draft through ``write_saved_drafts``. A
part the edit removed loses its media, as the composer's delete does. The run's later by-order sync then finds
the shadow already in the new layout.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

logger = logging.getLogger(__name__)

#: ``{board post id: [the 1-based part as it stood, or None for a new part, per part now]}``: set by
#: ``thread_edits._apply_plan`` for each post whose parts it removed, added or moved; read by
#: :func:`rehome_shadows` and ``edit_drafts._write``; cleared by ``thread_apply_node``.
PART_ORIGIN_KEY = "_thread_part_origin"
#: ``{board post id: {surviving original part (str): [original parts merged into it]}}``: a chat v2 ``merge`` op's
#: (``edit_adapters.run_thread``, around the apply), so both parts' media stay on the merged part.
PART_MERGES_KEY = "_thread_part_merges"


def origin_of(state: Any, post_id: Any) -> list | None:
    origins = state.get(PART_ORIGIN_KEY) if state is not None else None
    found = origins.get(str(post_id)) if isinstance(origins, dict) else None
    return list(found) if isinstance(found, list) else None


def merges_of(state: Any, post_id: Any) -> dict | None:
    merges = state.get(PART_MERGES_KEY) if state is not None else None
    found = merges.get(str(post_id)) if isinstance(merges, dict) else None
    return dict(found) if isinstance(found, dict) else None


def _rehome(user_id: str, posts: list[dict], origins: dict[str, list], merges: dict | None = None) -> list[str]:
    """Each post's shadow re-homed by its origin (one worker thread, its own session): the posts done."""
    from app.database import SessionLocal
    from app.models.post import Post
    from app.services.posts import sync_shadow_thread_text

    done: list[str] = []
    owner = uuid.UUID(str(user_id))
    db = SessionLocal()
    try:
        for post in posts:
            try:
                shadow_id = uuid.UUID(str(post.get("db_post_id")))
            except (TypeError, ValueError):
                continue
            shadow = db.query(Post).filter(Post.id == shadow_id, Post.user_id == owner).first()
            if shadow is None:
                continue
            try:
                texts = [str(p) for p in (post.get("parts") or [post.get("post", "")])]
                sync_shadow_thread_text(db, shadow, texts, owner, origins[str(post["id"])],
                                        (merges or {}).get(str(post["id"])), post.get("part_delays"))
                db.commit()
                done.append(str(post["id"]))
            except Exception:
                db.rollback()
                logger.error("[GRAPH:thread] part media not re-homed on shadow %s", shadow_id, exc_info=True)
    finally:
        db.close()
    return done


async def rehome_shadows(state: Any) -> None:
    """The shadows of the posts this apply re-laid out, each part's media with its part (module docstring); the
    card re-reads its media (``media_rev``)."""
    origins = state.get(PART_ORIGIN_KEY)
    user_id = state.get("_user_id")
    if not isinstance(origins, dict) or not origins or not user_id:
        return
    posts = [p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) in origins
             and p.get("db_post_id")]
    merges = state.get(PART_MERGES_KEY) if isinstance(state.get(PART_MERGES_KEY), dict) else None
    done = await asyncio.to_thread(_rehome, str(user_id), posts, origins, merges) if posts else []
    moved = set(done) | {str(p.get("id")) for p in state.get("posts") or []
                         if isinstance(p, dict) and str(p.get("id")) in origins and p.get("saved_draft_id")}
    if moved:
        state["posts"] = [{**p, "media_rev": int(p.get("media_rev") or 0) + 1}
                          if isinstance(p, dict) and str(p.get("id")) in moved else p for p in state.get("posts") or []]
    logger.info("[GRAPH:thread] part media re-homed: shadows %s", done)


def _kept_in_library(user_id: str, media_ids: list[str]) -> tuple[dict[str, str], set[str]]:
    """``({media id: "photo" | "video" | "file"}, {media ids whose library file is kept})`` (blocking)."""
    from app.database import SessionLocal
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia

    ids = [uuid.UUID(str(i)) for i in media_ids]
    db = SessionLocal()
    try:
        rows = db.query(PostMedia).filter(PostMedia.id.in_(ids), PostMedia.user_id == uuid.UUID(str(user_id))).all()
        assets = {r.asset_id for r in rows if r.asset_id}
        # Shown in the library: not deleted, and kept there (a chat photo's file may be held for its post alone).
        live = {a for (a,) in db.query(MediaAsset.id).filter(
            MediaAsset.id.in_(assets), MediaAsset.deleted_at.is_(None),
            MediaAsset.keep_in_library.is_(True)).all()} if assets else set()
        kinds = {str(r.id): ("video" if str(r.media_type or "").startswith("video") else
                             "audio file" if r.media_type == "audio" else
                             "photo" if str(r.media_type or "").startswith(("image", "gif")) else "file") for r in rows}
        return kinds, {str(r.id) for r in rows if r.asset_id in live}
    finally:
        db.close()


async def removed_media_lines(state: Any, before: dict[str, dict]) -> list[str]:
    """One line per part a thread edit removed with its media on it: "Part 3's photo came off with it;
    it's still in your media library." — the library clause only when its library file is kept. ``before``: the
    board's media before the apply (``media_undo.snapshot``); a merged part's media went with the merged part."""
    user_id = state.get("_user_id")
    origins = state.get(PART_ORIGIN_KEY)
    if not user_id or not isinstance(origins, dict) or not before:
        return []
    gone: list[tuple[int, list[str]]] = []
    for post_id, origin in origins.items():
        absorbed = {int(j) for v in (merges_of(state, post_id) or {}).values() for j in v}
        media = (before.get(str(post_id)) or {}).get("media") or []
        for part in sorted({int(m.get("part") or 1) for m in media}):
            if part not in origin and part not in absorbed:
                gone.append((part, [m["id"] for m in media if int(m.get("part") or 1) == part]))
    if not gone:
        return []
    kinds, kept = await asyncio.to_thread(_kept_in_library, str(user_id), [i for _p, ids in gone for i in ids])
    lines = []
    for part, ids in gone:
        names = {kinds.get(i, "file") for i in ids}
        noun = names.pop() if len(names) == 1 else "file"
        what = f"Part {part}'s {noun}" if len(ids) == 1 else f"Part {part}'s {len(ids)} {noun}s"
        line = f"{what} came off with it"
        if all(i in kept for i in ids):
            line += f"; {'it' if len(ids) == 1 else 'they'}'{'s' if len(ids) == 1 else 're'} still in your media library"
        lines.append(line + ".")
    return lines


__all__ = ["PART_MERGES_KEY", "PART_ORIGIN_KEY", "merges_of", "origin_of", "rehome_shadows", "removed_media_lines"]
