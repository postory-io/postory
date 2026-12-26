"""Studio draft materialization use case."""

import logging
from datetime import datetime
from uuid import UUID
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from app.models.user import User
from app.schemas.post import CreatePostFromSessionRequest
from app.services.adk_session import (
    get_session as get_adk_session,
)
from app.services.posts import post_to_response
from app.services.studio_drafts import save_session_post

logger = logging.getLogger("app.api.routes.posts_session")


async def _save_board_post(db: Session, user: User, state, raw: dict, session_id: str, edit_lease_token):
    """``(draft, its connection)`` for a board post through ``studio_actions.save_draft``,
    its ``saved_draft_id`` / ``saved_revision`` recorded on the board. Raises 409
    ``saved_draft_gone`` (or the save's refusal) instead of making a copy."""
    from app.models.social_connection import SocialConnection
    from app.services import studio_actions
    from app.services.adk_session import update_session_state
    from app.services.coded_http_error import SAVED_DRAFT_GONE, CodedHTTPException
    from app.services.loop_safe_locks import run_off_loop
    from app.services.session_edit_lease import require_edit_lease

    # It locks the draft's row: never waited for on the loop.
    result, post = await run_off_loop(
        studio_actions.save_draft, db, user, {**state, "_session_id": session_id}, raw)
    if post is None:
        if result.code in ("post_deleted", "post_archived", "already_published"):
            raise CodedHTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This post's draft was deleted or already published.",
                code=SAVED_DRAFT_GONE, fields={"reason": result.code},
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Couldn't save this post as a draft.")
    if raw.get("saved_draft_id") != str(post.id) or raw.get("saved_revision") != raw.get("updated_at"):
        posts = [
            {**p, "saved_draft_id": str(post.id), "saved_revision": p.get("updated_at")}
            if isinstance(p, dict) and p.get("id") == raw.get("id") else p
            for p in state.get("posts") or []
        ]
        if edit_lease_token:
            await run_off_loop(require_edit_lease, session_id, edit_lease_token)
        await update_session_state(
            user.id, session_id, {"posts": posts}, with_events=False, edit_lease_token=edit_lease_token,
        )
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == post.social_connection_id, SocialConnection.user_id == user.id)
        .first()
        if post.social_connection_id else None
    )
    return post, connection


async def create_post_from_session(
    data: CreatePostFromSessionRequest,
    current_user: User,
    db: Session,
    edit_lease_token: str | None = None,
) -> dict:
    """Save a board post as its draft (once; later saves update it); the session
    post stays on the board."""
    # Get session and find the post
    session = await get_adk_session(current_user.id, data.session_id, with_events=False)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    # Find post in session state (use get_posts_from_state to also check
    # pending posts and in-progress posts that aren't merged yet)
    from app.services.sessions import get_posts_from_state

    active_posts_parsed, _, _ = get_posts_from_state(session.state, session_id=data.session_id)
    post_data = None
    for p in active_posts_parsed:
        if p.id == data.post_id:
            post_data = {"id": p.id, "post": p.post, "parts": getattr(p, 'parts', None), "model": p.model, "db_post_id": getattr(p, 'db_post_id', None), "topic_tag": getattr(p, 'topic_tag', None), "community_id": getattr(p, 'community_id', None), "share_with_followers": getattr(p, 'share_with_followers', True), "is_ghost": getattr(p, 'is_ghost', False), "social_connection_id": getattr(p, 'social_connection_id', None), "per_connection_settings": getattr(p, 'per_connection_settings', None) or {}}
            break

    if not post_data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found in session")

    # A board post is saved once: the card's Save, Queue and this button all act on
    # the one draft it became (``studio_actions.save_draft``: saved new, or that
    # draft updated in place with the edit; a draft gone since is refused).
    raw = next(
        (p for p in session.state.get("posts") or [] if isinstance(p, dict) and p.get("id") == data.post_id),
        None,
    )
    if raw is not None:
        post, post_connection = await _save_board_post(
            db, current_user, session.state, raw, data.session_id, edit_lease_token,
        )
    else:
        # A post still pending its merge (no board entry yet): a new draft through
        # the one Studio save path. Media follows from the caller's own shadow only.
        saved = save_session_post(
            db, current_user, session.state, post_data, session_id=data.session_id,
        )
        post, post_connection = saved.post, saved.connection

    # Fetch updated session to return
    from app.services.sessions import (
        events_to_messages,
        get_dropdown_from_state,
        get_model_option_from_state,
    )
    from app.schemas.session import SessionDetailResponse

    updated_session = await get_adk_session(current_user.id, data.session_id)
    if not updated_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found after update")

    messages, latest_post = events_to_messages(updated_session.events)
    active_posts, archived_posts, sel_post_id = get_posts_from_state(updated_session.state)
    from app.agents.shared.selection import selected_ids

    session_response = SessionDetailResponse(
        id=UUID(data.session_id),
        created_at=datetime.utcnow(),
        title=updated_session.state.get("session_name") or None,
        messages=messages,
        latest_post=latest_post,
        posts=active_posts,
        archived_posts=archived_posts,
        selected_post_id=sel_post_id,
        selected_post_ids=selected_ids(updated_session.state),
        mode=get_dropdown_from_state(updated_session.state, "mode"),
        post_type=get_dropdown_from_state(updated_session.state, "post_type"),
        model=get_model_option_from_state(updated_session.state),
        social_connection_id=updated_session.state.get("social_connection_id"),
        social_connection_username=updated_session.state.get("social_connection_username"),
        social_connection_avatar_url=updated_session.state.get("social_connection_avatar_url"),
    )

    return {
        "post": post_to_response(post, post_connection).model_dump(mode="json"),
        "session": session_response.model_dump(mode="json"),
    }
