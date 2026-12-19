"""Archive, restore, hard delete and purge of chat-session shadow posts."""

import logging
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from app.agents.tools.post_undo import change_delta
from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.user import User
from app.services.adk_session import update_session_state
from app.services.loop_safe_locks import run_off_loop
from app.services.post_status import was_ever_delivered
from app.services.post_restore_order import insert_restored_post, remember_restore_position
from app.services.posts.locking import lock_post
from app.services.session_shadow import owned_post
from app.services.sessions.errors import ArchivedPostNotFound, SessionPostNotFound, ShadowDeliveryPending

logger = logging.getLogger("app.api.routes.sessions")


def _find(posts: list, post_id: str):
    return next((p for p in posts if p.get("id") == post_id), None)


def _delete_shadow(db, shadow) -> None:
    from app.services.media import delete_post_media

    delete_post_media(db, shadow.id)
    db.delete(shadow)
    db.commit()


def _locked_deletable_shadow(db, user_id, raw_post_id, *, refuse_active_publish: bool):
    """Recheck ownership, status and direct-publish progress under the Post lock."""
    try:
        post_id = UUID(str(raw_post_id))
    except (TypeError, ValueError):
        return None
    if not lock_post(db, user_id, post_id):
        return None
    shadow = (
        db.query(Post)
        .filter(Post.id == post_id, Post.user_id == user_id)
        .populate_existing()
        .first()
    )
    tasks = (
        db.query(PublishTask.status, PublishTask.published_part_count,
                 PublishTask.platform_post_id, PublishTask.platform_post_ids)
        .filter(PublishTask.post_id == post_id, PublishTask.user_id == user_id)
        .all()
    )
    if any(status in {"pending", "publishing"} for status, *_ in tasks):
        if refuse_active_publish:
            raise ShadowDeliveryPending()
        return None
    if shadow is None or shadow.status != "session_shadow":
        return None
    if was_ever_delivered(db, post_id, user_id) or any(
        platform_id or platform_ids for _, _, platform_id, platform_ids in tasks
    ):
        return None
    return shadow


def _check_archived_shadow_delete(db, user_id, db_post_id) -> None:
    """Do the publish guard and its row-lock wait off the request loop."""
    try:
        _locked_deletable_shadow(db, user_id, db_post_id, refuse_active_publish=True)
    except ShadowDeliveryPending:
        db.rollback()
        raise
    db.commit()


def _purge_deletable_shadow(db, user_id, db_post_id) -> None:
    """Lock, recheck, then remove a draft shadow in one blocking worker call."""
    shadow = _locked_deletable_shadow(db, user_id, db_post_id, refuse_active_publish=False)
    if shadow:
        _delete_shadow(db, shadow)
    else:
        db.commit()


def _unschedule_card(db, user: User, card: dict) -> None:
    """A card whose post has a publish queued — its saved draft (``saved_draft_id``) or its shadow
    (``db_post_id``), either: that post is archived too, its deliveries cancelled — the card's Remove
    post left them to go out — and the card keeps which
    (``cancelled_delivery_ids``, on ``cancelled_delivery_post_ids``) so its restore re-arms them.
    Mid-publish (a row the scheduler claimed, a Publish now in flight): refused, the card stays."""
    from app.services.studio_archive import archive_card

    result = archive_card(db, user, card)
    if result is not None and not result.ok:
        raise ShadowDeliveryPending(result.code)
    params = (result.params or {}) if result is not None else {}
    cancelled = params.get("cancelled") or []
    if cancelled:  # the time it had rides along: a restore after it says the time passed (front)
        card["cancelled_delivery_ids"] = [q["scheduled_post_id"] for q in cancelled]
        card["cancelled_delivery_post_ids"] = params.get("cancelled_post_ids") or [result.post_id]
        card["placement"] = {"state": "scheduled", "at": cancelled[0]["at"], "post_id": str(result.post_id),
                             "connection_ids": list(dict.fromkeys(q["connection_id"] for q in cancelled)),
                             "times": [{"connection_id": q["connection_id"], "at": q["at"]} for q in cancelled]}


async def _undo_unschedule(db, user: User, card: dict) -> None:
    """The card's write failed after :func:`_unschedule_card` archived its posts: they come back with
    the publishes it cancelled (``studio_archive.restore_card``) — the card stayed on the board while
    its delivery was gone, and a second Remove found nothing queued to name."""
    if "cancelled_delivery_ids" not in card:
        return
    from app.services.studio_archive import restore_card

    try:
        await run_off_loop(restore_card, db, user, card)
    except Exception:  # noqa: BLE001 - the write's own failure is what the user is told
        db.rollback()
        logger.exception("Undo of a card's calendar archive failed", extra={"post_id": str(card.get("id"))})


def refuse_session_delete_during_publish(db, state: dict, user_id) -> None:
    """Check every card before deleting any; a refused delete keeps the project whole."""
    posts = list(state.get("posts", [])) + list(state.get("archived_posts", []))
    try:
        for post in posts:
            if post.get("db_post_id"):
                _locked_deletable_shadow(
                    db, user_id, post["db_post_id"], refuse_active_publish=True,
                )
    except Exception:
        db.rollback()
        raise
    db.commit()


def purge_session_shadow_posts(db, state: dict, user_id) -> None:
    """Delete the shadow DB posts + media behind every post and archived post of a
    session that is being deleted. Best-effort and user-scoped per post."""
    all_posts = list(state.get("posts", [])) + list(state.get("archived_posts", []))
    for p in all_posts:
        db_post_id_str = p.get("db_post_id")
        if db_post_id_str:
            try:
                shadow = _locked_deletable_shadow(
                    db, user_id, db_post_id_str, refuse_active_publish=False,
                )
                if shadow:
                    _delete_shadow(db, shadow)
                else:
                    db.commit()
            except Exception:
                db.rollback()
                logger.exception(
                    "Failed to purge session shadow post",
                    extra={"user_id": str(user_id), "post_id": str(db_post_id_str)},
                )


async def archive_session_post(db, current_user: User, session_id: str, session, post_id: str, *, hard: bool, edit_lease_token: str | None = None):
    """Archive a post (soft delete), or remove it outright when ``hard`` (after publish).

    Returns the session from the posts write — the shadow cleanup's follow-up
    write is not reflected in it, exactly as before the move.
    """
    current_posts = list(session.state.get("posts", []))
    post_to_archive = _find(current_posts, post_id)
    if not post_to_archive:
        raise SessionPostNotFound()

    if not hard:
        await run_off_loop(_unschedule_card, db, current_user, post_to_archive)

    # Remove from posts
    current_posts = [p for p in current_posts if p.get("id") != post_id]

    # If post was selected, it leaves the selection (don't auto-select another).
    from app.agents.shared.selection import without_delta

    selection = without_delta(session.state, [post_id]) or {}

    if hard:
        # Hard delete: just remove from active posts, don't archive
        updated_session = await update_session_state(
            user_id=current_user.id,
            session_id=session_id,
            state_delta={"posts": current_posts, **selection},
            edit_lease_token=edit_lease_token,
        )
    else:
        # Soft delete: move to archived_posts
        now = datetime.now(timezone.utc)
        remember_restore_position(list(session.state.get("posts", [])), post_to_archive)
        post_to_archive["archived_at"] = now.isoformat()
        # Set parent_id to itself if not already set (it's the original post)
        if not post_to_archive.get("parent_id"):
            post_to_archive["parent_id"] = post_to_archive.get("id")

        archived_posts_list = list(session.state.get("archived_posts", []))
        archived_posts_list.append(post_to_archive)

        try:
            updated_session = await update_session_state(
                user_id=current_user.id,
                session_id=session_id,
                state_delta={"posts": current_posts, "archived_posts": archived_posts_list, **selection,
                             # "undo" in the chat brings this card back (post_undo).
                             **change_delta(session.state, current_posts, archived_posts_list)},
                edit_lease_token=edit_lease_token,
            )
        except Exception:
            await _undo_unschedule(db, current_user, post_to_archive)
            raise
        if not updated_session:
            await _undo_unschedule(db, current_user, post_to_archive)

    if not updated_session:
        return None

    return updated_session


def _hand_back_entry(db, user: User, state, posts: list, restored: dict) -> list:
    """``posts`` with the calendar entry a replacement took over from ``restored``
    given back (``post_core_manage.hand_back_entries``): the restored
    card's text goes onto that draft, same time and status; a draft that will not
    take it (mid-publish) keeps its text and the card stays ahead of it."""
    from fastapi import HTTPException

    from app.agents.tools.post_core_manage import hand_back_entries
    from app.services.studio_actions import saved_draft
    from app.services.studio_drafts import update_session_draft

    posts = hand_back_entries(posts, [restored])
    if not restored.get("saved_draft_id") or restored.get("saved_revision") is not None:
        return posts
    draft, _gone = saved_draft(db, user, restored)
    if draft is None:
        return posts
    try:
        update_session_draft(db, user, state, restored, draft)
    except HTTPException:
        db.rollback()
        return posts
    restored["saved_revision"] = restored.get("updated_at")
    return posts


def _restored_placement(card: dict, result) -> Optional[dict]:
    """``{rearmed, passed, refused}`` (connection ids) of a restore that touched the card's calendar half,
    its ``placement`` set from what was actually re-armed — Scheduled at those times, else a draft (a refused
    or passed restore must not keep the archived card's "scheduled" while the row is cancelled). None, the placement untouched, when it had no calendar half."""
    if result is None or not result.ok:
        return None
    params = result.params or {}
    rearmed = sorted(params.get("rearmed") or [], key=lambda q: q["at"] or "")
    if rearmed:
        card["placement"] = {"state": "scheduled", "at": rearmed[0]["at"], "post_id": str(result.post_id),
                             "connection_ids": list(dict.fromkeys(q["connection_id"] for q in rearmed)),
                             "times": [{"connection_id": q["connection_id"], "at": q["at"]} for q in rearmed]}
    else:
        card["placement"] = {"state": "draft_saved", "at": None, "connection_ids": [], "post_id": str(result.post_id)}
    return {key: list(dict.fromkeys(q["connection_id"] for q in params.get(key) or []))
            for key in ("rearmed", "passed", "refused")}


def restore_card_to_board(db, user: User, state, post_id: str):
    """The History panel's Restore of one archived card, on ``state`` without writing it (worker thread): the
    board with the card back in its place, the archive without it, what the restore did to the publishes its
    Remove cancelled (:func:`_restored_placement`), the card and ``restore_card``'s result. The route's and the chat's restore by words
    alike (``schedule_more_ops.MoreOps.op_restore``). Raises ``ArchivedPostNotFound``."""
    archived_posts_list = list(state.get("archived_posts", []))
    archived_post = _find(archived_posts_list, post_id)
    if not archived_post:
        raise ArchivedPostNotFound()

    now = datetime.now(timezone.utc)
    archived_posts_list = [p for p in archived_posts_list if p.get("id") != post_id]
    archived_post["archived_at"] = None
    archived_post["updated_at"] = now.isoformat()
    if archived_post.get("db_post_id") and not owned_post(db, user.id, archived_post["db_post_id"]):
        archived_post["db_post_id"] = None

    # Its calendar half too: a draft again, its publishes re-armed on the post they were on.
    from app.services.studio_archive import restore_card

    restored = restore_card(db, user, archived_post, draft_too=True)
    outcome = _restored_placement(archived_post, restored)
    current_posts = _hand_back_entry(db, user, state, list(state.get("posts", [])), archived_post)
    insert_restored_post(current_posts, archived_post)
    return current_posts, archived_posts_list, outcome, archived_post, restored


async def restore_session_post(db, current_user: User, session_id: str, session, post_id: str, *, edit_lease_token: str | None = None):
    """Restore an archived post by moving it from archived_posts to posts. It is not selected (a
    selection is the user's tick only), and a one-post board's hidden selection goes once the board holds
    several (``selection.growth_reset_delta``). Returns the session and what the restore did to the publishes
    its Remove cancelled (:func:`_restored_placement`)."""
    from app.agents.shared.selection import growth_reset_delta

    current_posts, archived_posts_list, outcome, *_ = await run_off_loop(
        restore_card_to_board, db, current_user, session.state, post_id)
    selection = growth_reset_delta(session.state, session.state.get("posts"), current_posts)
    updated = await update_session_state(
        user_id=current_user.id,
        session_id=session_id,
        state_delta={"posts": current_posts, "archived_posts": archived_posts_list, **selection,
                     **change_delta(session.state, current_posts, archived_posts_list)},
        edit_lease_token=edit_lease_token,
    )
    return updated, outcome


async def delete_archived_session_post(db, current_user: User, session_id: str, session, post_id: str, *, edit_lease_token: str | None = None):
    """Permanently delete an archived post from history."""
    archived_posts_list = list(session.state.get("archived_posts", []))
    archived_post = _find(archived_posts_list, post_id)
    if not archived_post:
        raise ArchivedPostNotFound()

    db_post_id = archived_post.get("db_post_id")
    await run_off_loop(_check_archived_shadow_delete, db, current_user.id, db_post_id)

    # Remove the archived post permanently
    archived_posts_list = [p for p in archived_posts_list if p.get("id") != post_id]
    updated_session = await update_session_state(
        user_id=current_user.id,
        session_id=session_id,
        state_delta={"archived_posts": archived_posts_list},
        edit_lease_token=edit_lease_token,
    )
    if updated_session:
        await run_off_loop(_purge_deletable_shadow, db, current_user.id, db_post_id)
    return updated_session
