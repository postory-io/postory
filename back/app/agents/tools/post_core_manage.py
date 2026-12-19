"""Engine-agnostic core logic for management actions (archived-post deletion,
save-to-drafts).

Split out of ``post_core.py`` to keep that module under the 500-line cap. Like
the rest of ``post_core``, everything here operates on a session ``state``
mapping (ADK ``State`` or a plain dict) so the graph manage pipeline and the
legacy ADK tools share one implementation.
"""

import logging
import uuid as uuid_mod
from typing import Any, Optional, Sequence

from app.agents.shared.selection import set_selection
from app.agents.tools.post_core import POST_GONE, _state_lock
from app.services.post_restore_order import insert_restored_post, insert_restored_posts

logger = logging.getLogger(__name__)


def restore_last_archived_core(state: Any, ids: Optional[Sequence[str]] = None) -> dict[str, Any]:
    """Undo the most recent archive: put that batch of posts back on the board.

    A creation turn can archive the user's existing posts before writing
    replacements — including posts they had just hand-edited. Until now that was
    both silent and irreversible from chat, and it is the second most damaging
    pattern in the production corpus. finalize now says what it replaced and
    offers "restore"; this is what makes that offer real.

    "The most recent archive" is every post sharing the newest ``archived_at``
    value, because one turn archives a whole batch with a single timestamp.
    ``ids``: exactly these archived posts instead (undo, ``post_undo``).
    """
    with _state_lock:
        archived = list(state.get("archived_posts", []))
        stamps = [p.get("archived_at") for p in archived if p.get("archived_at")]
        if not stamps:
            return {"success": False, "code": "nothing_to_restore",
                    "error": "There's nothing to restore in this chat."}

        newest = max(stamps)
        wanted = {str(i) for i in ids} if ids is not None else None
        picked = (lambda p: str(p.get("id")) in wanted) if wanted is not None else (
            lambda p: p.get("archived_at") == newest)
        restored = [p for p in archived if picked(p)]
        remaining = [p for p in archived if not picked(p)]
        if not restored:
            return {"success": False, "code": "nothing_to_restore",
                    "error": "There's nothing to restore in this chat."}

        posts = hand_back_entries(list(state.get("posts", [])), restored)
        for post in restored:
            post["archived_at"] = None
        if len(restored) == 1:
            insert_restored_post(posts, restored[0])
        else:
            # Each before its own anchor, never all appended.
            insert_restored_posts(posts, restored)

        shadow_checks = list(state.get("_restored_shadow_check", []))
        shadow_checks.extend(p["id"] for p in restored if p.get("db_post_id") and p.get("id"))
        if shadow_checks:
            state["_restored_shadow_check"] = list(dict.fromkeys(shadow_checks))

        state["posts"] = posts
        state["archived_posts"] = remaining
        # The restored batch is what the user asked to look at again; leave the
        # selection empty rather than pointing at a post that may be gone.
        set_selection(state, [])

    logger.info(f"[TOOL:restore_last_archived] SUCCESS - restored={len(restored)}")
    return {"success": True, "restored_count": len(restored)}


def hand_back_entries(posts: list[dict], restored: list[dict]) -> list[dict]:
    """A restored card takes its calendar entry back from the replacement holding it.

    A replacement took over its card's draft (``regeneration.carry_entries``); the
    archived card kept the id. On restore that card is the draft again — marked
    behind it, so ``edit_drafts.write_saved_drafts`` puts its text back on the same
    draft — and the replacement stays on the board as an unsaved card: one entry,
    never two cards on one draft. Returns ``posts`` with the holders' marks dropped.
    """
    from app.agents.graph.pipeline.regeneration import ENTRY_KEYS

    wanted = {str(p.get("saved_draft_id")) for p in restored if p.get("saved_draft_id")}
    held = {str(p.get("saved_draft_id")) for p in posts if str(p.get("saved_draft_id")) in wanted}
    for post in restored:
        if str(post.get("saved_draft_id")) in held:
            post["saved_revision"] = None
            # The replacement wrote that draft since this card last saw it: not a move of its own (draft_pull).
            post.pop("draft_seen", None)
    return [
        {k: v for k, v in p.items() if k not in ENTRY_KEYS} if str(p.get("saved_draft_id")) in held else p
        for p in posts
    ]


def restore_turn_archive_core(
    state: Any, post_ids: list[str], selected: Optional[Sequence[str] | str],
) -> int:
    """Undo this turn's own replace-archive when nothing replaced it.

    A Recreate archives before its writers run; when every writer then fails,
    the board would be left without the user's post. ``post_ids`` are exactly the
    posts this turn took off the board, in board order — they were active when
    the turn started, so their archived entries are this turn's and no older
    archive is touched. The selection the turn started with (``selected``: its ids, or one id) comes back too.
    The agent's archive only moved session state (the shadow DB row keeps its
    ``db_post_id``), so state and the in-progress store are all there is to undo.
    Returns how many posts went back.
    """
    from app.agents.tools.in_progress import remove_in_progress_archived_ids

    wanted = [str(i) for i in post_ids if i]
    with _state_lock:
        archived = list(state.get("archived_posts", []))
        by_id = {str(p.get("id")): p for p in archived if str(p.get("id")) in wanted}
        restoring = [by_id[i] for i in wanted if i in by_id]
        if not restoring:
            return 0
        posts = list(state.get("posts", []))
        for post in restoring:
            post["archived_at"] = None
            if len(restoring) == 1:
                insert_restored_post(posts, post)
            else:
                # The whole board left at once, so board order is the order given.
                post.pop("restore_before_id", None)
                post.pop("restore_index", None)
                posts.append(post)
        state["posts"] = posts
        state["archived_posts"] = [p for p in archived if str(p.get("id")) not in by_id]
        live = {str(p.get("id")) for p in posts}
        chosen = [selected] if isinstance(selected, str) else list(selected or [])
        set_selection(state, [i for i in chosen if i and str(i) in live])
        state["_selection_replace_pending"] = False

    session_id = state.get("_session_id")
    if session_id:
        remove_in_progress_archived_ids(session_id, list(by_id))
    logger.info(f"[TOOL:restore_turn_archive] restored={len(restoring)} after a replace made nothing")
    return len(restoring)


#: A board post's save refused by ``studio_actions.save_draft`` (its code), in words.
_SAVE_FAILED = "Failed to save to drafts."
_SAVE_REFUSED = {
    "post_deleted": "Its saved draft was deleted, so I left it alone.",
    "post_archived": "Its saved draft is in the archive, so I left it alone.",
    "already_published": "It is already published, so I left it alone.",
}


def _record_saved(state: Any, post_id: str, draft_id: str) -> None:
    """The board post is that draft now, at this revision (as the SCHEDULE branch
    records it, ``schedule._record_saved``); re-assigned so the state delta carries it."""
    state["posts"] = [
        {**p, "saved_draft_id": draft_id, "saved_revision": p.get("updated_at")}
        if isinstance(p, dict) and p.get("id") == post_id else p
        for p in state.get("posts") or []
    ]


def _on_account(post: dict[str, Any], connection_id: str, also: Sequence[str] = ()) -> dict[str, Any]:
    """``post`` on that account, its primary — and on ``also``, its targets; every
    other account's mark off."""
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY, ACCOUNTS_SET_KEY

    settings = {k: kept for k, v in (post.get("per_connection_settings") or {}).items()
                if (kept := {kk: vv for kk, vv in (v or {}).items() if kk != "target"})}
    settings.update({str(cid): {**settings.get(str(cid), {}), "target": True} for cid in also})
    # The accounts the user named are the card's own: an edit never adds the chat's back.
    out = {**post, "social_connection_id": str(connection_id), "per_connection_settings": settings,
           ACCOUNTS_SET_KEY: True}
    out.pop(ACCOUNTS_CLEARED_KEY, None)
    return out


async def save_to_drafts_core(
    state: Any,
    post_id: Optional[str] = None,
    content: Optional[str] = None,
    connection_id: Optional[str] = None,
    connection_ids: Sequence[str] = (),
) -> dict[str, Any]:
    """Save a session post or arbitrary text to the user's drafts (DB write).

    The write is ``services.studio_drafts.save_session_post`` — the one Studio
    save path, shared with the board's "Save to drafts". ``connection_id``: the
    account the user named for it — the draft goes there alone, and the
    board card shows it. ``connection_ids``: several named — one draft on
    all, the first its main account.
    """
    logger.info(
        f"[TOOL:save_to_drafts] CALLED - post_id={post_id}, "
        f"content_len={len(content) if content else 0}"
    )

    if not post_id and not content:
        return {"success": False, "error": "Provide either post_id or content."}

    user_id = state.get("_user_id")
    if not user_id:
        return {"success": False, "error": "Unable to determine user."}

    # The session post when a post_id is given; else the text alone, on the
    # session's account.
    session_post: dict[str, Any] = {"post": content}
    if post_id:
        posts = state.get("posts", [])
        post_data = next((p for p in posts if p.get("id") == post_id), None)
        if not post_data:
            return {"success": False, "error": POST_GONE}
        session_post = post_data
        content = post_data.get("post", "")

    if not content or not content.strip():
        return {"success": False, "error": "Cannot save empty content to drafts."}
    ids = list(dict.fromkeys(str(c) for c in [connection_id, *connection_ids] if c))
    if ids:
        session_post = _on_account(session_post, ids[0], ids[1:])
        if post_id:
            state["posts"] = [_on_account(p, ids[0], ids[1:]) if isinstance(p, dict) and p.get("id") == post_id
                              else p for p in state.get("posts") or []]

    from app.services.loop_safe_locks import run_off_loop

    try:
        # The write in a thread: the turn loop is shared.
        result, draft_id = await run_off_loop(_save_draft_blocking, state, user_id, post_id, session_post, ids)
    except Exception:
        logger.exception("[TOOL:save_to_drafts] Failed")
        return {"success": False, "error": "I couldn't save that post to drafts — try again."}
    if draft_id is not None and post_id:
        _record_saved(state, post_id, str(draft_id))
    return result


def _save_draft_blocking(state: Any, user_id: Any, post_id: Optional[str], session_post: dict[str, Any],
                         ids: list[str]) -> tuple[dict[str, Any], Any]:
    """:func:`save_to_drafts_core`'s database half, off the loop: the reply and the saved
    draft's id (None when nothing was saved)."""
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.models.user import User
    from app.services import studio_drafts
    from app.services.post_variants import draft_target_ids

    db = SessionLocal()
    try:
        user = db.get(User, uuid_mod.UUID(str(user_id)))
        if user is None:
            return {"success": False, "error": "Unable to determine user."}, None
        if post_id and session_post.get("saved_draft_id"):
            # A board post is saved once: the card Save's and SCHEDULE's own path
            # reuses (and updates) the draft it already is — never a second copy a
            # later Queue or chat edit would not know.
            from app.services import studio_actions

            if ids:  # re-pointed to the named account(s): the saved draft takes them too (f)
                session_post = {**session_post, "saved_revision": f"account:{','.join(ids)}"}
            result, draft = studio_actions.save_draft(db, user, state, session_post)
            if draft is None:
                return {"success": False, "error": _SAVE_REFUSED.get(result.code, _SAVE_FAILED)}, None
        else:
            from app.services import generation_scope
            from app.services.studio_actions import save_key
            from app.services.studio_placement import provenance

            key = {"idempotency_key": save_key(session_post)} if generation_scope.current() is not None else {}
            draft = studio_drafts.save_session_post(db, user, state, session_post, **provenance(state), **key).post
        logger.info(f"[TOOL:save_to_drafts] SUCCESS - draft_id={draft.id}")
        # The accounts the draft is on, read from it: the reply names them, or says it is on
        # none, never from the request's words.
        return {"success": True, "message": "Saved to drafts!", "connection_ids": draft_target_ids(draft)}, draft.id
    except HTTPException as e:
        # create_post's refusals (a thread on an account that cannot thread).
        # Our own fixed refusal prose (a str detail) says why; anything else a fixed line.
        why = f": {e.detail}" if isinstance(e.detail, str) and e.detail else " for this account."
        return {"success": False, "error": f"I couldn't save that post to drafts{why}"}, None
    finally:
        db.close()
