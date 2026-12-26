"""Finish a new Studio media shadow without deleting an already-linked row."""

import logging

import anyio

from app.services.coded_http_error import CodedHTTPException, SAVE_UNAVAILABLE

from datetime import datetime
from uuid import UUID, uuid4
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from app.agents.slug_compat import normalize_model_slug
from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.adk_session import (
    get_session as get_adk_session,
    update_session_state,
)
from app.services.session_edit_lease import require_edit_lease
from app.services.loop_safe_locks import run_off_loop
from app.services.posts import apply_thread_parts, strings_to_parts
from app.services.studio_drafts import card_connection_id

from app.schemas.session_post import CreateSessionShadowRequest

logger = logging.getLogger("app.api.routes.posts_session")


async def save_shadow_link(
    db, user_id, session_id: str, session_post_id: str, shadow_post,
    updated_posts: list, edit_lease_token: str, state_writer, session_reader,
) -> str:
    shadow_id = str(shadow_post.id)
    try:
        saved = await state_writer(
            user_id=user_id, session_id=session_id,
            state_delta={"posts": updated_posts}, with_events=False,
            edit_lease_token=edit_lease_token,
        )
        if saved is None:
            raise CodedHTTPException(status_code=503, detail="Couldn't save right now. Try again.", code=SAVE_UNAVAILABLE)
    except BaseException as write_error:
        # append_event may have committed and lost its reply. Keep the row if
        # the latest persisted state already points at it.
        try:
            with anyio.fail_after(10, shield=True):
                observed = await session_reader(user_id, session_id, with_events=False)
        except BaseException as observation_error:
            logger.critical(
                "Studio shadow state write uncertain session=%s shadow=%s",
                session_id, shadow_id, exc_info=True,
            )
            raise write_error from observation_error
        linked = bool(observed and any(
            p.get("id") == session_post_id and p.get("db_post_id") == shadow_id
            for p in observed.state.get("posts", [])
        ))
        if linked:
            logger.warning(
                "Studio shadow state reply failed but link landed session=%s shadow=%s",
                session_id, shadow_id,
            )
            if not isinstance(write_error, Exception):
                raise
            return shadow_id
        try:
            db.rollback()
            db.delete(shadow_post)
            db.commit()
        except BaseException as cleanup_error:
            logger.critical(
                "Studio unlinked shadow cleanup failed session=%s shadow=%s",
                session_id, shadow_id, exc_info=True,
            )
            try:
                db.rollback()
            except Exception:
                logger.critical(
                    "Studio unlinked shadow rollback failed session=%s shadow=%s",
                    session_id, shadow_id, exc_info=True,
                )
            raise write_error from cleanup_error
        raise
    return shadow_id


def new_shadow_post(db: Session, user_id, state: dict, post_data: dict) -> Post:
    """A board post's media shadow, added (not committed): the caller commits it and
    writes its id back as the post's ``db_post_id``. Shared by the card's first upload
    (:func:`create_session_shadow`) and a chat photo attached to a post with none
    (``chat_attachments/attach``)."""
    # The card's main account as every reader has it: none for a card on no account, never the chat's.
    post_connection_id = card_connection_id(state or {}, post_data)
    if post_connection_id and not db.query(SocialConnection.id).filter(
        SocialConnection.id == post_connection_id,
        SocialConnection.user_id == user_id,
    ).first():
        post_connection_id = None

    shadow_post = Post(
        id=uuid4(),
        user_id=user_id,
        content=post_data.get("post", ""),
        status="session_shadow",
        model=normalize_model_slug(post_data.get("model")),
        social_connection_id=post_connection_id,
        topic_tag=post_data.get("topic_tag"),
        community_id=post_data.get("community_id"),
        share_with_followers=bool(post_data.get("share_with_followers", True)),
        is_ghost=bool(post_data.get("is_ghost") or False),
        per_connection_settings=dict(post_data.get("per_connection_settings") or {}),
        created_via="session",
    )
    raw_event_date = post_data.get("event_date")
    if raw_event_date:
        try:
            shadow_post.event_date = datetime.fromisoformat(raw_event_date)
        except (TypeError, ValueError):
            pass  # Legacy malformed state: keep the database default.
    db.add(shadow_post)
    # Mirror thread parts into the shadow's segments so each part has a home for
    # media even before the first save (media uploads target this post_id).
    shadow_parts = strings_to_parts(post_data.get("parts"), post_data.get("post", ""), post_data.get("part_delays"))
    apply_thread_parts(db, shadow_post, shadow_parts, user_id)
    return shadow_post


async def create_session_shadow(
    data: CreateSessionShadowRequest,
    current_user: User,
    db: Session,
    edit_lease_token: str,
) -> dict:
    """Create a shadow DB post for a session post to enable media uploads."""
    session = await get_adk_session(current_user.id, data.session_id, with_events=False)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    # Find the session post
    posts = list(session.state.get("posts", []))
    post_data = None
    for p in posts:
        if p.get("id") == data.session_post_id:
            post_data = p
            break

    if not post_data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session post not found")

    # Check if already has a shadow post
    if post_data.get("db_post_id"):
        try:
            existing_id = UUID(post_data["db_post_id"])
        except (TypeError, ValueError):
            existing_id = None
        if existing_id and db.query(Post.id).filter(
            Post.id == existing_id, Post.user_id == current_user.id,
        ).first():
            return {"db_post_id": post_data["db_post_id"]}

    shadow_post = new_shadow_post(db, current_user.id, session.state, post_data)
    await run_off_loop(require_edit_lease, data.session_id, edit_lease_token)
    db.commit()

    # Store db_post_id back in session state
    updated_posts = []
    for p in posts:
        if p.get("id") == data.session_post_id:
            p["db_post_id"] = str(shadow_post.id)
        updated_posts.append(p)

    saved_id = await save_shadow_link(
        db, current_user.id, data.session_id, data.session_post_id, shadow_post,
        updated_posts, edit_lease_token, update_session_state, get_adk_session,
    )
    return {"db_post_id": saved_id}
