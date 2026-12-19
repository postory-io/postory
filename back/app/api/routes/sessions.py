"""Session API routes for AI chat sessions — the session itself (create, list, read, delete).

The agent-turn routes (send message, task status / cancel, select post, quick
action) are ``routes/sessions_chat.py``; the post routes are
``routes/sessions_posts.py``. Both are prefix-less routers included at the END of
this one (bottom of the file), so ``router`` here still carries all fourteen
``/sessions`` routes in their old order — ``GET /sessions/active-task`` before
``GET /sessions/{session_id}`` — and ``app/main.py`` mounts only this router.
Business logic lives in ``app.services.sessions``.
"""

import logging
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session as SASession

from app.agents.shared.browser_capture import unsent_capture
from app.agents.shared.constants import UNSENT_MESSAGE_KEY, UNSENT_PLAN_LIMIT, UNSENT_REASON_KEY
from app.api.deps import get_current_active_user
# Shared with the billing + assistant throttles: the unit being bounded is an
# account, not an address, so an office NAT is not one bucket while an attacker
# with a proxy pool gets one per address.
from app.middleware.rate_limit import user_rate_key
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.session import (
    ActiveTaskItem, ActiveTasksResponse, CreateSessionRequest, CreateSessionResponse,
    PaginatedSessionsResponse, SessionDetailResponse, SessionResponse,
)
from app.services.adk_session import (
    APP_NAME,
    count_user_sessions,
    delete_session,
    get_session,
    get_session_service,
    session_exists,
    list_sessions_paginated,
)
# State readers and event parsing live in app.services.sessions; re-exported here
# because tests and older callers import them from this module. `_messages_cache`
# is the service's own dict object, not a copy. Patch a moved function in its
# service module (state / messages), where it is read — a patch here binds nothing.
from app.services.sessions import (  # noqa: F401
    _MESSAGES_CACHE_MAX,
    _STATE_KEY_ALIASES,
    _as_datetime,
    _messages_cache,
    _parse_events_to_messages,
    _parse_post,
    events_to_messages,
    get_dropdown_from_state,
    get_dropdown_list_from_state,
    get_model_option_from_state,
    get_posts_from_state,
    invalidate_messages_cache,
    parse_post,
)
from app.services.foreign_access import others_chat
from app.services.coded_http_error import CHAT_COUNT_LIMIT, PROJECT_PUBLISHING, CodedHTTPException
from app.services.loop_safe_locks import run_off_loop
from app.services.sessions.create import create_chat_session, require_active_accounts
from app.services.sessions.board_view import read_board
from app.services.images.chat_turn import shown
from app.services.sessions.image_offers import read_image_offers
from app.services.sessions.publish_outcomes import read_publish_outcomes
from app.services.sessions.board_media import (
    board_connection_ids, read_board_connections, read_board_covers, read_board_media,
)
from app.services.sessions.detail import _attach_kb_sources, build_session_detail
from app.services.sessions.errors import ModeNotAllowed, ShadowDeliveryPending
from app.services.chat_attachments.removal import purge_session_photos
from app.services.sessions.posts import purge_session_shadow_posts, refuse_session_delete_during_publish
from app.services.session_edit_lease import async_session_edit_lease
from app.services.task_redis import CHAT_MAX_CONCURRENT, get_session_task, get_user_active_sessions

# ─── moved-name aliases ──────────────────────────────────────────────────────
# These now live in ``app.services.sessions`` and the two sibling routers. The
# names stay importable HERE because tests and older callers import them from this
# module. A monkeypatch on this module binds nothing for a moved name: patch it
# where it is read — ``app.services.sessions.chat`` for ``check_credit_limit`` /
# ``try_acquire_user_task`` / ``update_session_state`` / ``analytics_capture`` on a
# chat turn, ``app.services.sessions.posts`` for the thread helpers.
from app.services.sessions.modes import (  # noqa: F401
    _enabled_model_slugs,
    _resolve_mode_state,
    _resolve_model_state,
    _resolve_surface_and_mode,
)
from app.services.sessions.detail import (  # noqa: F401
    _build_session_detail,
    _kb_source_sets,
    _kb_sources_from_state,
    _to_kb_refs,
)
from app.services.sessions.chat import (  # noqa: F401
    analytics_capture,
    check_credit_limit,
    try_acquire_user_task,
    update_session_state,
)
from app.api.routes import sessions_chat, sessions_plan, sessions_posts, sessions_tool_sources
from app.api.routes.sessions_chat import (  # noqa: F401
    cancel_task,
    get_task_status,
    select_post_route,
    send_message_route,
)
from app.api.routes.sessions_posts import (  # noqa: F401
    delete_archived_post_route,
    delete_post_route,
    restore_post_route,
    update_post_route,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sessions", tags=["Sessions"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[SASession, Depends(get_db)]

# Session creation caps. Creating a chat used to be entirely free:
# no plan check, no quota, no rate limit and nothing that ever prunes the row, so
# one account could grow the ADK `sessions` table without bound.
#
# Two controls, because they stop different things. The rate limit stops a burst
# (the nginx allowance alone is ~30 r/s); the hard cap stops a slow drip that
# stays under it forever. Deliberately NOT plan-tiered: this is an abuse ceiling,
# not a product limit — no real user, on any plan, reaches it by chatting, and a
# paying account hitting a *paywall* on "new chat" would be a worse bug than the
# growth it prevents. Empty sessions age out (app/tasks/retention.py), so the
# only way to sit at the cap is to actually own that many real conversations.
MAX_SESSIONS_PER_USER = 1000
SESSION_CREATE_RATE_LIMIT = "30/minute"


@router.post("", response_model=CreateSessionResponse, status_code=status.HTTP_201_CREATED)
# Must stay BELOW @router.post — above it, slowapi never sees the route and the
# limit is a silent no-op (this repo has shipped that bug before).
@limiter.limit(SESSION_CREATE_RATE_LIMIT, key_func=user_rate_key)
async def create_session_route(request: Request, data: CreateSessionRequest, current_user: CurrentUser, db: DbSession) -> CreateSessionResponse:
    # Hard ceiling on how many sessions one account may own. Counted before any
    # work so a refused creation writes nothing at all.
    owned = count_user_sessions(db, current_user.id)
    if owned >= MAX_SESSIONS_PER_USER:
        raise CodedHTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code=CHAT_COUNT_LIMIT,
            detail=(
                f"You have reached the maximum of {MAX_SESSIONS_PER_USER} chats. "
                "Delete some old chats to start a new one."
            ),
        )

    require_active_accounts(db, data, current_user)
    try:
        session_id = await create_chat_session(db, current_user, data)
    except ModeNotAllowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This mode is not available for your account.",
        )
    return CreateSessionResponse(id=UUID(session_id))


@router.get("", response_model=PaginatedSessionsResponse)
async def list_sessions_route(
    current_user: CurrentUser,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: Optional[str] = Query(default=None),
) -> PaginatedSessionsResponse:
    """List sessions with pagination (20 per page by default)."""
    sessions, next_cursor, has_more = await list_sessions_paginated(
        current_user.id, limit=limit, cursor=cursor
    )
    result = []
    for row in sessions:
        state = {"mode": row["mode"], "models": row["models"]}
        result.append(SessionResponse(
            id=UUID(row["id"]),
            created_at=row["create_time"],
            last_message=row["last_message"],
            name=row["name"] or "No name",
            mode=get_dropdown_from_state(state, "mode"),
            model=get_model_option_from_state(state),
            social_connection_id=row.get("social_connection_id"),
            social_connection_platform=row.get("social_connection_platform"),
            social_connection_username=row.get("social_connection_username"),
            social_connection_avatar_url=row.get("social_connection_avatar_url"),
            studio_source=row.get("studio_source"),
            surface=row.get("surface") or "posts",
        ))

    return PaginatedSessionsResponse(
        sessions=result,
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.get("/active-task", response_model=ActiveTasksResponse)
# Sync on purpose — same reason as GET /api/v1/notifications/unread-count and
# GET /api/v1/calendar/timer/active, and this is the worst of the three: every
# open tab polls it every 2s and the body is 1+N *blocking* Redis round-trips
# (SMEMBERS, then a GET per live session) with nothing to await. As `async def`
# all of them ran on the event loop, and loop latency is exactly what uvicorn's
# supervisor measures — a worker that misses the health ping is SIGKILLed and
# every connection it holds drops, which a proxy retries for a GET but reports as
# a 502 for a POST — taking unrelated POSTs on that worker down with it.
# `def` puts the Redis calls on the threadpool instead.
def get_user_active_task(current_user: CurrentUser) -> ActiveTasksResponse:
    """Return all chat tasks currently running for the user and the cap."""
    session_ids = get_user_active_sessions(str(current_user.id))
    items: list[ActiveTaskItem] = []
    for sid in session_ids:
        tid = get_session_task(sid)
        if tid:
            items.append(ActiveTaskItem(session_id=sid, task_id=tid))
    return ActiveTasksResponse(sessions=items, limit=CHAT_MAX_CONCURRENT)


@router.get("/{session_id}", response_model=SessionDetailResponse)
async def get_session_route(session_id: str, current_user: CurrentUser) -> SessionDetailResponse:
    from app.services.sessions.turn_connectors import read_approvals_now

    is_owner = True
    owner_name = None
    owner_avatar_url = None
    owner_id = None
    session = await get_session(current_user.id, session_id)
    # Another user's chat, read-only, for a viewer who may open one (``foreign_access``).
    if not session:
        row = await others_chat(current_user, session_id)
        if row:
            service = get_session_service()
            session = await service.get_session(
                app_name=APP_NAME,
                user_id=row["user_id"],
                session_id=session_id,
            )
            is_owner = False
            owner_id = row["user_id"]
            owner_name = row.get("user_name")
            owner_avatar_url = row.get("user_avatar_url")
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    messages, latest_post = events_to_messages(session.events, session_id=session_id)
    # With the images no turn numbered or showed yet (made after a Stop, drawn on a post outside a turn).
    state = await run_off_loop(shown, session_id, session.state)
    messages = _attach_kb_sources(messages, state)
    turns = [m for m in messages if m.id is None]
    # A message that never ran: a chat's first, or a later one the credit gate refused.
    limited = state.get(UNSENT_REASON_KEY) == UNSENT_PLAN_LIMIT
    # The text whole, as typed with its `/slug`s (`last_message` is cut to 160 characters and
    # its slugs): a refused later message, or a chat's first that never ran.
    kept = state.get(UNSENT_MESSAGE_KEY) or None
    refused = kept if limited else None
    unsent = (kept or state.get("last_message") or None) if not turns else refused
    # `posts_session_id` lets get_posts_from_state apply its mid-run overlays —
    # only this read passes it, as before.
    detail = build_session_detail(
        session.id, state, messages, latest_post,
        posts_session_id=session_id,
        # Where the Studio board's drafts and receipts stand now (one read, off the loop).
        board=await run_off_loop(read_board, state),
        # What each image card's click made: a done or running one never offers Generate again.
        image_offers=await run_off_loop(read_image_offers, state),
        # Each connector approval card's call as it stands now.
        connector_approvals=await run_off_loop(read_approvals_now, state.get("_user_id"), state),
        is_owner=is_owner,
        owner_name=owner_name,
        owner_avatar_url=owner_avatar_url,
        unsent_message=unsent,
        # A page or selection shared from Chrome no turn has read: the first send carries it.
        unsent_capture=unsent_capture(state) if unsent and not turns else None,
        # The structured fact the page words "out of credits" on; never the text.
        unsent_reason=UNSENT_PLAN_LIMIT if unsent and limited else None,
    )
    if not is_owner:
        # The owner's delivery outcomes, read here under the owner: their status reads stay
        # owner-only, so the read-only receipt lines never poll.
        detail.publish_outcomes = await run_off_loop(read_publish_outcomes, owner_id, detail.messages, detail.posts)
        # The owner's media on the board's posts: its media and post reads stay owner-only.
        detail.board_media = await run_off_loop(read_board_media, owner_id, detail.posts)
        # The owner's accounts this chat names: its cards' account names stay the owner's.
        detail.board_connections = await run_off_loop(
            read_board_connections, owner_id, board_connection_ids(detail, detail.board_media))
        # The owner's YouTube covers the board names: the card's library read stays owner-only.
        detail.board_covers = await run_off_loop(read_board_covers, owner_id, detail.posts)
    return detail


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session_route(session_id: str, current_user: CurrentUser, db: DbSession) -> None:
    """Delete a session by ID."""
    if not await session_exists(current_user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    # Fresh read inside the lease catches a shadow attached immediately before
    # deletion. A live run or rescue is refused before either DB/media purge.
    async with async_session_edit_lease(current_user.id, session_id):
        session = await get_session(current_user.id, session_id, with_events=False)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        try:
            await run_off_loop(refuse_session_delete_during_publish, db, session.state, current_user.id)
        except ShadowDeliveryPending:
            raise CodedHTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A post in this project is still being published. Delete the project once that finishes.",
                code=PROJECT_PUBLISHING,
            )
        await delete_session(current_user.id, session_id)
        # The ADK delete and tombstone commit first. If it fails, the surviving
        # session still owns its draft shadows and media.
        await run_off_loop(purge_session_shadow_posts, db, session.state, current_user.id)
        # Remove chat attachments. Saved and scheduled posts retain their gallery references.
        await run_off_loop(purge_session_photos, db, current_user.id, session_id)

    invalidate_messages_cache(session_id)


# Last, after every route above: `include_router` copies the sub-routers' routes
# onto the end of this table with this router's prefix and tag, so the order is
# the one the single module had — session CRUD, agent turns, then posts.
router.include_router(sessions_chat.router)
router.include_router(sessions_posts.router)
router.include_router(sessions_plan.router)
router.include_router(sessions_tool_sources.router)
