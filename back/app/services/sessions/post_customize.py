"""Studio post customization use case."""

import logging
from datetime import datetime
from uuid import UUID, uuid4
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.post import CustomizePostRequest
from app.schemas.session import CreateSessionResponse
from app.services.adk_session import (
    create_session as create_adk_session,
    update_session_state,
)
from app.services.analytics import capture as analytics_capture
from app.services.loop_safe_locks import run_off_loop
from app.services.media import get_post_media
from app.services.posts import apply_thread_parts, strings_to_parts
from app.services.sessions.naming import session_title
from app.services.sessions.post_customize_slot import reserve_customize_slot
from app.services.sessions.post_updates import thread_parts

logger = logging.getLogger("app.api.routes.posts_session")


async def customize_post(
    data: CustomizePostRequest,
    current_user: User,
    db: Session,
) -> CreateSessionResponse:
    """Create a new session from a post with the content pre-loaded."""
    user_id = current_user.id
    post = db.query(Post).filter(
        Post.id == data.post_id,
        Post.user_id == user_id,
    ).first()
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    # Customizing a post runs a chat request, so it must respect the credit
    # cap AND be metered — exactly like chat send_message. Checked
    # up front (before creating the session/shadow media) so a capped user gets
    # the structured 429 and we don't leave an orphan session behind. On exceed,
    # LimitExceeded propagates to the global handler -> FE LimitReachedDialog.
    from app.services.plan_limits import LimitExceeded, check_chat_credits

    try:
        check_chat_credits(db, current_user)
    except LimitExceeded:
        analytics_capture(
            distinct_id=user_id,
            event="agent_request_limit_exceeded",
            properties={"source": "customize_post", "post_id": str(data.post_id)},
        )
        raise

    # Create a new session with the post content pre-loaded
    session_id = str(uuid4())
    now = datetime.utcnow()
    session_post_id = str(uuid4())

    state: dict = {
        "_session_id": session_id,
        "_user_id": str(user_id),
        "mode": {"slug": "auto", "name": "Auto"},
        "post_type": None,
        "models": None,
        "char_limit": None,
        "language": None,
        "selected_post_id": session_post_id,
        "archived_posts": [],
        "posts": [
            {
                "id": session_post_id,
                "post": post.content,
                "parts": thread_parts([post.content, *[s.content for s in sorted(post.segments, key=lambda s: s.position)]]) if post.is_thread else None,
                "part_delays": [None, *[s.delay_seconds for s in sorted(post.segments, key=lambda s: s.position)]],
                "is_thread": post.is_thread,
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "model": post.model,
                "topic_tag": post.topic_tag,
                "community_id": post.community_id,
                "share_with_followers": post.share_with_followers,
                "is_ghost": post.is_ghost,
            }
        ],
        # Trimmed at a word boundary like every other chat title.
        "session_name": session_title(post.content),
        "last_activity": datetime.now().timestamp(),
    }

    # Transfer social connection info from the original post
    from app.services.studio_drafts import MAIN_GONE_KEY

    if post.main_account_gone and not post.social_connection_id:
        state["posts"][0][MAIN_GONE_KEY] = True
    if post.social_connection_id:
        connection = db.query(SocialConnection).filter(
            SocialConnection.id == post.social_connection_id,
            SocialConnection.user_id == user_id,
        ).first()
        if connection:
            state["social_connection_id"] = str(connection.id)
            state["social_connection_platform"] = connection.platform
            state["social_connection_username"] = connection.platform_username
            state["social_connection_avatar_url"] = connection.platform_avatar_url
            # The same per-account block a new chat gets (bio, voice, X tier): this
            # turn runs right here, before any send-message refresh.
            from app.services.session_connection_state import build_social_connection_state

            state["_social_connection_data"] = build_social_connection_state(
                db, connection, current_user
            )

    # Snapshot the source before ending the read transaction. A commit expires
    # ORM rows, so no post/user/segment attribute is read during ADK/model awaits.
    source_post_id = post.id
    source = {
        "content": post.content,
        "model": post.model,
        "social_connection_id": post.social_connection_id,
        "topic_tag": post.topic_tag,
        "community_id": post.community_id,
        "share_with_followers": post.share_with_followers,
        "is_ghost": post.is_ghost,
        "per_connection_settings": dict(post.per_connection_settings or {}),
        "is_thread": post.is_thread,
    }
    source_segments = (
        [(segment.id, segment.content) for segment in sorted(post.segments, key=lambda s: s.position)]
        if source["is_thread"] else []
    )

    # Reserve the global slot before creating a session or copying media: held as a
    # ``sync:`` token while this request prepares the chat, then passed to the turn.
    from app.services.agent_task_liveness import start_agent_task_heartbeat
    from app.services.task_redis import clear_task_keys

    run_token = await run_off_loop(reserve_customize_slot, user_id, session_id)
    stop_heartbeat = start_agent_task_heartbeat(run_token, session_id, str(user_id))
    release = run_token  # the slot this request frees when it ends
    try:
        has_media = bool(get_post_media(db, source_post_id))
        db.commit()  # read-only preparation ends before the ADK operation
        await create_adk_session(user_id, state=state, session_id=session_id)

        # Copy media from original post to shadow post in the new session.
        if has_media:
            from app.services.media import copy_post_media
            shadow_id = uuid4()
            shadow_post = Post(
                id=shadow_id,
                user_id=user_id,
                content=source["content"],
                status="session_shadow",
                model=source["model"],
                social_connection_id=source["social_connection_id"],
                topic_tag=source["topic_tag"],
                community_id=source["community_id"],
                share_with_followers=source["share_with_followers"],
                is_ghost=source["is_ghost"],
                per_connection_settings=source["per_connection_settings"],
                created_via="session",
            )
            db.add(shadow_post)
            db.commit()

            # For threads, recreate the segments on the shadow so each part's media
            # maps onto the right part (mirror create_post_from_session).
            segment_id_map: dict[UUID, UUID] = {}
            if source["is_thread"]:
                seg_texts = [
                    source["content"],
                    *[content for _, content in source_segments],
                ]
                apply_thread_parts(
                    db, shadow_post, strings_to_parts(seg_texts, source["content"], state["posts"][0].get("part_delays")), user_id
                )
                db.commit()
                db.refresh(shadow_post)
                dst_segs = sorted(shadow_post.segments, key=lambda s: s.position)
                for (source_segment_id, _), dst in zip(source_segments, dst_segs):
                    segment_id_map[source_segment_id] = dst.id

            copy_post_media(db, source_post_id, shadow_id, user_id, segment_id_map)

            # Update session state with db_post_id
            await update_session_state(
                user_id=user_id,
                session_id=session_id,
                with_events=False,
                state_delta={
                    "posts": [{
                        **state["posts"][0],
                        "db_post_id": str(shadow_id),
                    }]
                },
            )

        # The turn runs on the turn worker, only after the prepared session is durable;
        # it bills itself. This request answers once the turn has ended.
        task_id = str(uuid4())
        from app.services import turn_queue

        try:
            turn_queue.enqueue(turn_queue.make_payload(
                task_id, session_id, str(user_id), CUSTOMIZE_MESSAGE, None,
            ), swap_slot_from=run_token)
        except turn_queue.TurnQueueFull as exc:
            from app.services.sessions.post_customize_slot import chat_limit_error

            raise chat_limit_error() from exc
        release = None  # the turn's now: its worker frees it
        stop_heartbeat()
        turn = await wait_for_turn(task_id)
        if turn.state in turn_queue.TERMINAL:
            release = task_id  # a failed turn's slot waits for a status read; this is it
        if turn.state != turn_queue.DONE:
            from app.services.agent_error import AgentError

            error = turn.error or "The request timed out. Please try again."
            raise AgentError(f"customize turn {turn.state}", error)
    finally:
        stop_heartbeat()
        if release:
            clear_task_keys(str(user_id), session_id, release)

    return CreateSessionResponse(id=UUID(session_id))


CUSTOMIZE_MESSAGE = "I have a post I'd like to customize. Here it is."
#: The turn's own limit (540 s) and the 60 s it may take to stop, then a margin.
CUSTOMIZE_WAIT_S = 620.0


async def wait_for_turn(task_id: str, timeout: float = CUSTOMIZE_WAIT_S, poll: float = 0.5):
    """The turn's state once it is terminal (or still running past ``timeout``)."""
    import asyncio
    import time

    from app.services import turn_queue

    deadline = time.monotonic() + timeout
    while True:
        turn = await run_off_loop(turn_queue.status, task_id)
        if turn.state in turn_queue.TERMINAL or time.monotonic() >= deadline:
            return turn
        await asyncio.sleep(poll)
