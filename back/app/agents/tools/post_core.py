"""Engine-agnostic core logic for post management.

Everything here operates on a session ``state`` mapping (ADK ``State`` or a
plain dict) instead of a ToolContext, so both the classic tools in
``post_tools.py`` and the graph engine (``app.agents.graph``) share one
implementation: same state keys, same in-progress stores, same wording.
"""

import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.agents.tools.in_progress import (
    add_in_progress_archived_ids,
    add_in_progress_post,
    add_in_progress_update,
)
from app.agents.tools.post_language import language_stamp, post_text
from app.agents.shared.selection import drop_from_selection, stored_ids
from app.services.post_restore_order import remember_restore_position

logger = logging.getLogger(__name__)

# Lock to prevent race conditions when multiple creators modify state concurrently
_state_lock = threading.Lock()

# A target id that is not on the board. Shown to the user (finalize's
# "Failed: …"), who never sees ids — so none is in it.
POST_GONE = "That post isn't in this chat anymore."


from app.agents.tools.post_limits import (
    check_char_violation as check_char_violation,
    counting_note as counting_note,
    format_char_final_rejection as format_char_final_rejection,
    format_char_rejection as format_char_rejection,
    resolve_char_limit as resolve_char_limit,
)
from app.agents.tools.thread_limits import (
    thread_part_cap as thread_part_cap,
    thread_part_length as thread_part_length,
    thread_part_limit as thread_part_limit,
)


# ─── Post lookup / persistence ───────────────────────────────────────────────


def get_post_by_id(posts: list[dict[str, Any]], post_id: str) -> Optional[dict[str, Any]]:
    """Find a post by ID in the posts list."""
    for post in posts:
        if post.get("id") == post_id:
            return post
    return None


def persist_new_post(
    state: Any,
    content: str,
    thread_parts: Optional[list[str]],
    model_slug: Optional[str],
    *,
    translated_from: Optional[str] = None,
    translation_language: Optional[str] = None,
    requested_char_limit: Optional[int] = None,
    planned_ordinal: Optional[int] = None,
    content_platform: Optional[str] = None,
    language: Optional[str] = None,
    slot: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Create a post dict and stage it for the post-run merge.

    Writes ``_pending_post:<id>`` (unique key so parallel creators don't
    overwrite each other), bumps ``_pending_post_count``, and feeds the
    in-progress store for live FE polling. Returns the new post dict.
    ``language``: the language it is written in (a translation copy's target
    when not given). ``slot``: the replaced post's place on the board
    (``post_order.replace_slot``), which the merge puts this post into.
    """
    from app.services.sessions.post_updates import thread_parts as stored_parts

    thread_parts = stored_parts(thread_parts)
    now = datetime.now(timezone.utc).isoformat()
    post_id = str(uuid.uuid4())
    new_post = {
        "id": post_id,
        "post": content,
        "parts": thread_parts,
        "is_thread": thread_parts is not None,
        "created_at": now,
        "updated_at": now,
        "archived_at": None,
        "model": model_slug,
    }
    if translated_from and translation_language:
        new_post["translated_from"] = translated_from
        new_post["translation_language"] = translation_language
        # A copy of a post with closed facts keeps the limit.
        from app.agents.graph.pipeline.closed_facts import copy_of

        new_post.update(copy_of(get_post_by_id(list(state.get("posts") or []), translated_from),
                                post_text(content, thread_parts)))
    if requested_char_limit is not None:
        new_post["requested_char_limit"] = requested_char_limit
    if planned_ordinal is not None:
        new_post["planned_ordinal"] = planned_ordinal
    if content_platform:
        new_post["content_platform"] = content_platform
    new_post.update(language_stamp(content, language or translation_language, thread_parts))
    if slot:
        new_post.update(slot)
    selection = _source_selection(state, translated_from)
    if selection:
        new_post.update(selection)
    elif written_for := _written_for(state, translated_from):
        new_post["social_connection_id"] = written_for

    state[f"_pending_post:{post_id}"] = new_post
    state["_pending_post_count"] = state.get("_pending_post_count", 0) + 1

    session_id = state.get("_session_id")
    if session_id:
        add_in_progress_post(session_id, new_post)

    return new_post


def _source_selection(state: Any, translated_from: Optional[str]) -> dict[str, Any]:
    """A translation copy goes where its source card goes (the finding): the
    source's own main account, its ``target`` marks (not its versions or settings: the copy is
    another language), ``accounts_set`` and ``accounts_cleared``. Empty when there is no source
    or it holds none of them (the chat's accounts then, :func:`_written_for`)."""
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY, ACCOUNTS_SET_KEY

    source = get_post_by_id(list(state.get("posts") or []), translated_from) if translated_from else None
    if not source:
        return {}
    selection: dict[str, Any] = {}
    if source.get("social_connection_id"):
        selection["social_connection_id"] = str(source["social_connection_id"])
    marks = {str(cid): {"target": True} for cid, entry in (source.get("per_connection_settings") or {}).items()
             if isinstance(entry, dict) and entry.get("target") is True}
    if marks:
        selection["per_connection_settings"] = marks
    for key in (ACCOUNTS_SET_KEY, ACCOUNTS_CLEARED_KEY):
        if source.get(key):
            selection[key] = True
    return selection


def _written_for(state: Any, translated_from: Optional[str]) -> Optional[str]:
    """The one account a new post is written for, pinned on it so a later "Write for"
    change moves only new posts: in a chat holding one account, a
    translation copy's source's own account, else that account. A chat of several
    accounts pins none (the post's versions carry them, versions.py); a network the
    user named sets its account after (``destination_account.apply_destination_account``)."""
    from app.services.sessions.accounts import chat_account_ids

    ids = chat_account_ids(state)
    if len(ids) != 1:
        return None
    source = get_post_by_id(list(state.get("posts") or []), translated_from) if translated_from else None
    return str((source or {}).get("social_connection_id") or ids[0])


def persist_post_update(
    state: Any,
    post_id: str,
    content: str,
    existing_parts: Optional[list[str]] = None,
    *,
    requested_char_limit: Optional[int] = None,
    clear_char_limit: bool = False,
    content_platform: Optional[str] = None,
    model_slug: Optional[str] = None,
) -> dict[str, Any]:
    """Stage a post content update for the post-run merge. ``model_slug``: the model
    that wrote the new text, which the post is stamped with.
    ``clear_char_limit``: the post keeps no stored length cap — a length to reach
    replaced it, so a later edit with no number is capped by the network alone.

    Writes ``_pending_update:<post_id>`` and ``_has_pending_update``, and feeds
    the in-progress store. For threads, a content update applies to part 1 only —
    pass ``existing_parts`` to keep the parts list consistent (content must equal
    parts[0]). Returns the update payload.
    """
    now = datetime.now(timezone.utc).isoformat()
    update_data: dict[str, Any] = {
        "post_id": post_id,
        "content": content,
        "updated_at": now,
    }
    if existing_parts is not None:
        update_data["parts"] = [content, *existing_parts[1:]]
    if requested_char_limit is not None:
        update_data["requested_char_limit"] = requested_char_limit
    elif clear_char_limit:
        update_data["requested_char_limit"] = None
    if content_platform:
        update_data["content_platform"] = content_platform
    if model_slug:
        update_data["model"] = model_slug
    state[f"_pending_update:{post_id}"] = update_data
    state["_has_pending_update"] = True

    session_id = state.get("_session_id")
    if session_id:
        add_in_progress_update(session_id, update_data)

    return update_data


# ─── Archiving ───────────────────────────────────────────────────────────────


def archive_post_core(state: Any, post_id: str) -> dict[str, Any]:
    """Archive a post (soft delete). Moves it from posts to archived_posts."""
    logger.info(f"[TOOL:archive_post] CALLED - post_id={post_id}")
    logger.info(f"[TOOL:archive_post] session_id={state.get('_session_id')}")

    with _state_lock:
        posts = list(state.get("posts", []))
        logger.info(f"[TOOL:archive_post] Current posts count={len(posts)}, ids={[p.get('id') for p in posts]}")
        post = get_post_by_id(posts, post_id)

        if not post:
            logger.warning(f"[TOOL:archive_post] Post {post_id} NOT FOUND")
            return {
                "success": False,
                "error": POST_GONE,
            }

        logger.info(f"[TOOL:archive_post] Archiving post: model={post.get('model')}, content={post.get('post', '')[:200]}...")

        # Remove from posts and move to archived_posts
        remember_restore_position(posts, post)
        post["archived_at"] = datetime.now(timezone.utc).isoformat()
        posts = [p for p in posts if p.get("id") != post_id]
        archived_posts = list(state.get("archived_posts", []))
        archived_posts.append(post)

        state["posts"] = posts
        state["archived_posts"] = archived_posts

        # The archived post leaves the selection. Don't fall back to a sibling: the one selected post
        # gone, the post-run merge promotes its single replacement (if any) via
        # _selection_replace_pending (``selection.drop_from_selection``).
        if drop_from_selection(state, [post_id]):
            logger.info("[TOOL:archive_post] Archived post was selected, taken out of the selection")

    # Track in in-memory store so GET endpoint hides this post during the run.
    session_id = state.get("_session_id")
    if session_id:
        add_in_progress_archived_ids(session_id, [post_id])

    logger.info(f"[TOOL:archive_post] SUCCESS - remaining_posts={len(posts)}")

    return {
        "success": True,
        "message": f"Post {post_id} has been archived.",
        "remaining_posts": len(posts),
    }


def archive_posts_core(state: Any, post_ids: list[str]) -> dict[str, Any]:
    """Archive exactly these active posts as one batch (one ``archived_at``).

    The archive-offer button's action: the ids it carries, never "whatever is on
    the board now". One timestamp makes them one batch for ``restore_last``.
    """
    wanted = {str(i) for i in post_ids}
    with _state_lock:
        posts = list(state.get("posts", []))
        archived_posts = list(state.get("archived_posts", []))
        now = datetime.now(timezone.utc).isoformat()
        moving = [p for p in posts if str(p.get("id")) in wanted]
        for post in moving:
            remember_restore_position(posts, post)
            post["archived_at"] = now
        archived_posts.extend(moving)
        moved_ids = [p.get("id") for p in moving if p.get("id")]
        state["posts"] = [p for p in posts if str(p.get("id")) not in wanted]
        state["archived_posts"] = archived_posts
        drop_from_selection(state, moved_ids, replace=False)  # a batch archive replaces nothing

    session_id = state.get("_session_id")
    if session_id and moved_ids:
        add_in_progress_archived_ids(session_id, moved_ids)
    logger.info(f"[TOOL:archive_posts] archived {len(moved_ids)} of {len(wanted)} requested")
    return {"success": bool(moved_ids), "archived_count": len(moved_ids)}


def archive_all_posts_core(state: Any) -> dict[str, Any]:
    """Archive all active posts. Call before generating replacements."""
    logger.info("[TOOL:archive_all_posts] CALLED")
    logger.info(f"[TOOL:archive_all_posts] session_id={state.get('_session_id')}")

    with _state_lock:
        posts = list(state.get("posts", []))
        archived_posts = list(state.get("archived_posts", []))
        now = datetime.now(timezone.utc).isoformat()

        logger.info(f"[TOOL:archive_all_posts] Archiving {len(posts)} posts, existing archived={len(archived_posts)}")
        for p in posts:
            logger.info(f"[TOOL:archive_all_posts] Archiving: id={p.get('id')}, model={p.get('model')}, content={p.get('post', '')[:100]}...")

        # Move all active posts to archived_posts
        for post in posts:
            post["archived_at"] = now
        archived_posts.extend(posts)
        archived_count = len(posts)

        # Clear the selection. The one selected post gone, signal the post-run merge to promote a
        # single fresh replacement into the selected slot (several selected: none, ``selection``).
        state["posts"] = []
        state["archived_posts"] = archived_posts
        drop_from_selection(state, stored_ids(state))

        archived_ids = [p.get("id") for p in posts if p.get("id")]

    # Track in in-memory store so GET endpoint hides these posts during the run.
    session_id = state.get("_session_id")
    if session_id and archived_ids:
        add_in_progress_archived_ids(session_id, archived_ids)

    logger.info(f"[TOOL:archive_all_posts] SUCCESS - archived_count={archived_count}")

    return {
        "success": True,
        "archived_count": archived_count,
        "message": f"Archived {archived_count} posts. Ready to create new posts.",
    }


# ─── Thread (multi-part post) edits ──────────────────────────────────────────


def current_parts(post: dict[str, Any]) -> list[str]:
    """Current ordered parts of a post (single posts have one part)."""
    parts = post.get("parts")
    if parts:
        return list(parts)
    return [post.get("post", "")]



def current_part_delays(post: dict) -> list[Optional[int]]:
    """Validated waits aligned to every part, including legacy boards with no or partial metadata."""
    from app.schemas.post import normalize_delay_seconds

    raw = post.get("part_delays") or []
    return [None, *[normalize_delay_seconds(raw[i]) if i < len(raw) else None
                    for i in range(1, len(current_parts(post)))]]

def apply_thread_edit_core(
    state: Any,
    post_id: str,
    new_parts: list[str],
    op: str,
    validate_texts: Optional[list[str]] = None,
    turn_stamp: Optional[str] = None,
    part_delays: Optional[list[Optional[int]]] = None,
) -> dict[str, Any]:
    """Validate and write a new parts list onto an existing post.

    Mutates session state directly (these structural edits run single-threaded)
    and emits an in-progress update for live display.

    ``validate_texts`` is the subset of part texts this operation introduces or
    changes — only those are checked against the per-part character limit. Pass
    an empty list for operations that don't change any text (remove/reorder) so
    a pre-existing long part can't block an unrelated edit. When None, the whole
    list is validated (legacy behavior). A platform named this turn is checked
    against the WHOLE thread once all of the turn's operations ran
    (``thread_apply_node``), never per operation: "adapt this for Bluesky" edits
    one part at a time, so every step still sees the other old parts.

    ``turn_stamp`` makes the history snapshot idempotent WITHIN one turn. A
    "rewrite the whole thread" plan emits one operation per part, and every call
    used to archive the thread as it stood at that moment — so a three-part
    rewrite left three intermediate snapshots and "undo" rewound to the thread
    with parts 1 and 2 already changed, never to what the user actually had.
    Passing the same stamp for every operation in a turn archives ONCE (the true
    pre-turn state) and stamps it so `restore_last_archived_core`, which restores
    everything sharing the newest ``archived_at``, takes the whole turn back.
    """
    # Blank parts keep their place (delayed comments), but a thread of only blanks is no post:
    # dropped that guard with the blank filter, so an all-blank edit wiped the thread.
    cleaned = [p.rstrip() for p in new_parts if p is not None]
    if not any(cleaned):
        return {"success": False, "error": "A post must have at least one non-empty part."}

    limit = thread_part_limit(state, post_id)
    if limit is not None:
        to_check = cleaned if validate_texts is None else validate_texts
        over = [t for t in to_check if thread_part_length(state, post_id, t) > limit]
        if over:
            return {
                "success": False,
                "error": (
                    f"The text exceeds the {limit}-character per-part limit for this platform. "
                    f"Shorten it and try again."
                ),
            }

    now = datetime.now(timezone.utc).isoformat()
    is_thread = len(cleaned) > 1

    with _state_lock:
        posts = list(state.get("posts", []))
        post = get_post_by_id(posts, post_id)
        if not post:
            return {
                "success": False,
                "error": POST_GONE,
            }

        # Snapshot the whole thread's prior state into history BEFORE mutating, so
        # the user can restore it after a structural edit. Mirrors the archived
        # copy that update_post creates in the runner merge.
        archived_posts = list(state.get("archived_posts", []))
        stamp = turn_stamp or now
        # Already snapshotted this post in this turn? Then the copy on file is
        # the pre-turn original, and a second one would only record a halfway
        # state that undo would rewind to instead.
        already_snapshotted = turn_stamp is not None and any(
            p.get("original_post_id") == post_id and p.get("archived_at") == turn_stamp
            for p in archived_posts
        )
        if not already_snapshotted:
            prev_parts = post.get("parts")
            archived_posts.append({
                "id": str(uuid.uuid4()),
                "post": post.get("post", ""),
                "parts": list(prev_parts) if prev_parts else None,
                "part_delays": post.get("part_delays"),
                "is_thread": bool(post.get("is_thread")),
                "created_at": post.get("created_at", now),
                "updated_at": post.get("updated_at", now),
                "archived_at": stamp,
                "model": post.get("model"),
                "original_post_id": post_id,
                "requested_char_limit": post.get("requested_char_limit"),  # undo restores it
                # The network versions as they stood: undo puts them back with the parts, as a version a thread
                # edit carried or re-adapted follows those parts.
                "per_connection_settings": dict(post.get("per_connection_settings") or {}),
            })
            state["archived_posts"] = archived_posts

        if part_delays is not None:
            post["part_delays"] = [None, *part_delays[1:len(cleaned)]]
        post["post"] = cleaned[0]
        post["parts"] = cleaned if is_thread else None
        post["is_thread"] = is_thread
        post["updated_at"] = now
        state["posts"] = posts

        # Flag the shadow DB post for a post-run text sync. The shadow (read by
        # the schedule/publish/preview paths) only updates here in session state;
        # the runner re-homes these texts onto the shadow once the run completes.
        if post.get("db_post_id"):
            pending_sync = list(state.get("_thread_shadow_sync", []))
            if post_id not in pending_sync:
                pending_sync.append(post_id)
            state["_thread_shadow_sync"] = pending_sync

    # Live display during the run (state isn't persisted to DB until run ends).
    session_id = state.get("_session_id")
    if session_id:
        add_in_progress_update(session_id, {
            "post_id": post_id,
            "content": cleaned[0],
            "parts": cleaned if is_thread else None,
            "part_delays": post.get("part_delays"),
            "updated_at": now,
        })

    logger.info(f"[TOOL:{op}] SUCCESS - post_id={post_id}, parts={len(cleaned)}")
    return {
        "success": True,
        "post": {"id": post_id, "post": cleaned[0], "parts": cleaned if is_thread else None,
                  "is_thread": is_thread, "updated_at": now},
        "total_parts": len(cleaned),
    }


def thread_add_part_core(
    state: Any, post_id: str, content: str, position: int = 0,
    turn_stamp: Optional[str] = None, delay_seconds: Optional[int] = None,
) -> dict[str, Any]:
    """Add a new connected part to a post (1-based position, 0 appends)."""
    logger.info(f"[TOOL:add_thread_part] CALLED - post_id={post_id}, position={position}")
    posts = list(state.get("posts", []))
    post = get_post_by_id(posts, post_id)
    if not post:
        return {"success": False, "error": POST_GONE}
    if not (content or "").strip():
        return {"success": False, "error": "A new part needs text."}
    parts = current_parts(post)
    delays = current_part_delays(post)
    slot = position - 1 if position and 1 <= position <= len(parts) + 1 else len(parts)
    from app.schemas.post import normalize_delay_seconds

    delay = normalize_delay_seconds(delay_seconds)
    if slot == 0 and delay is not None:
        return {"success": False, "error": "Part 1 cannot have a delay."}
    delays.insert(slot, delay)
    if position and 1 <= position <= len(parts) + 1:
        parts.insert(position - 1, content)
    else:
        parts.append(content)
    return apply_thread_edit_core(state, post_id, parts, "add_thread_part",
                                  validate_texts=[content], turn_stamp=turn_stamp, part_delays=delays)


def thread_remove_part_core(
    state: Any, post_id: str, index: int, turn_stamp: Optional[str] = None
) -> dict[str, Any]:
    """Remove one part from a thread by its 1-based index."""
    logger.info(f"[TOOL:remove_thread_part] CALLED - post_id={post_id}, index={index}")
    posts = list(state.get("posts", []))
    post = get_post_by_id(posts, post_id)
    if not post:
        return {"success": False, "error": POST_GONE}
    parts = current_parts(post)
    if len(parts) <= 1:
        return {"success": False, "error": "Cannot remove the only part. Use archive_post to delete the post."}
    if not (1 <= index <= len(parts)):
        return {"success": False, "error": f"Part index {index} is out of range (1..{len(parts)})."}
    delays = current_part_delays(post)
    delays.pop(index - 1)
    parts.pop(index - 1)
    return apply_thread_edit_core(state, post_id, parts, "remove_thread_part",
                                  validate_texts=[], turn_stamp=turn_stamp, part_delays=delays)


def thread_edit_part_core(
    state: Any, post_id: str, index: int, content: str,
    turn_stamp: Optional[str] = None,
) -> dict[str, Any]:
    """Rewrite the text of a single thread part (1-based index)."""
    logger.info(f"[TOOL:edit_thread_part] CALLED - post_id={post_id}, index={index}")
    posts = list(state.get("posts", []))
    post = get_post_by_id(posts, post_id)
    if not post:
        return {"success": False, "error": POST_GONE}
    parts = current_parts(post)
    if not (1 <= index <= len(parts)):
        return {"success": False, "error": f"Part index {index} is out of range (1..{len(parts)})."}
    if not (content or "").strip():
        # An empty edit used to drop the part silently (the empty-part filter below);
        # deleting a part is remove_thread_part's, never an edit's.
        return {"success": False, "error": f"Part {index} was left unchanged: the edit had no text."}
    parts[index - 1] = content
    return apply_thread_edit_core(state, post_id, parts, "edit_thread_part",
                                  validate_texts=[content], turn_stamp=turn_stamp)


def thread_reorder_parts_core(
    state: Any, post_id: str, order: list[int], turn_stamp: Optional[str] = None
) -> dict[str, Any]:
    """Reorder a thread's parts. ``order`` is the new sequence of 1-based indices."""
    logger.info(f"[TOOL:reorder_thread_parts] CALLED - post_id={post_id}, order={order}")
    posts = list(state.get("posts", []))
    post = get_post_by_id(posts, post_id)
    if not post:
        return {"success": False, "error": POST_GONE}
    parts = current_parts(post)
    if sorted(order) != list(range(1, len(parts) + 1)):
        return {
            "success": False,
            "error": f"order must be a permutation of 1..{len(parts)} (got {order}).",
        }
    delays = current_part_delays(post)
    delays = [delays[i - 1] for i in order]
    reordered = [parts[i - 1] for i in order]
    return apply_thread_edit_core(state, post_id, reordered, "reorder_thread_parts",
                                  validate_texts=[], turn_stamp=turn_stamp, part_delays=delays)


def thread_delay_part_core(state: Any, post_id: str, index: int, delay_seconds: Optional[int],
                           turn_stamp: Optional[str] = None) -> dict[str, Any]:
    """Set a follow-up part's wait using the composer's validation; text stays byte for byte."""
    from app.schemas.post import normalize_delay_seconds

    post = get_post_by_id(list(state.get("posts") or []), post_id)
    if post is None:
        return {"success": False, "error": POST_GONE}
    parts = current_parts(post)
    if not 2 <= index <= len(parts):
        return {"success": False, "error": "Only an existing follow-up part can have a delay."}
    delays = current_part_delays(post)
    delays[index - 1] = normalize_delay_seconds(delay_seconds)
    return apply_thread_edit_core(state, post_id, parts, "delay_thread_part", validate_texts=[],
                                  turn_stamp=turn_stamp, part_delays=delays)
