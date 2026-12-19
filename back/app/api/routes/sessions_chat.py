"""Session agent turns: send a message, poll / cancel its task, select a post.

Split out of ``routes/sessions.py``. This router has no prefix and no tags of its
own: ``routes/sessions.py`` includes it at the END of its router, which adds the
``/sessions`` prefix and the ``Sessions`` tag and keeps the old route order
(``GET /sessions/active-task`` still matches before any ``/{session_id}`` route).
Do not mount it in ``app/main.py``. Handlers parse, check ownership, call
``app.services.sessions`` and map its domain errors to HTTP. Every ``detail``
literal stays on its ``HTTPException`` here — ``test_server_strings`` registers
prose only there.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session as SASession

from app.agents.shared.state_helpers import is_assistant_surface
from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.session import (
    CancelTaskResponse,
    SelectSessionPostRequest,
    SendMessageRequest,
    SendMessageTaskResponse,
    SessionDetailResponse,
    TaskStatusResponse,
)
from app.services.adk_session import get_session, session_exists
from app.services.loop_safe_locks import run_off_loop
from app.services.coded_http_error import (
    CHAT_GENERATING,
    CHAT_LIMIT_REACHED,
    POST_NOT_SELECTABLE,
    RECREATE_SEVERAL_SELECTED,
    SAVE_IN_PROGRESS,
    CodedHTTPException,
)
from app.services.sessions import events_to_messages
from app.services.sessions.chat import dispatch_turn
from app.services.sessions.select_post import select_post
from app.services.sessions.detail import _build_session_detail, session_detail_for
from app.services.sessions.errors import (
    ChatAlreadyGenerating,
    ChatLimitReached,
    EditSaveInProgress,
    ModeNotAllowed,
    PostNotSelectable,
    RecreateNeedsOnePost,
)
from app.services.sessions.errors import generic_turn_error
from app.services.sessions.tasks import cancel_turn, wait_task_status
from app.services.session_edit_lease import async_session_edit_lease
from app.services.task_redis import CHAT_MAX_CONCURRENT

# Pinned: these handlers logged as `app.api.routes.sessions` before the split.
logger = logging.getLogger("app.api.routes.sessions")

# Prefix and tag come from `routes/sessions.py`'s router, which includes this one.
router = APIRouter()

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[SASession, Depends(get_db)]


@router.post("/{session_id}/messages", response_model=SendMessageTaskResponse)
async def send_message_route(session_id: str, data: SendMessageRequest, current_user: CurrentUser, db: DbSession) -> SendMessageTaskResponse:
    logger.info(f"[ROUTE] send_message_route called - session={session_id}, message={data.message[:100]}...")
    session = await get_session(current_user.id, session_id)
    # A legacy Account Assistant chat (that product left Postory) takes no
    # new turn: no graph domain serves it any more.
    if not session or is_assistant_surface(session.state or {}):
        logger.warning(f"[ROUTE] Session not found: {session_id}")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    try:
        task_id = await dispatch_turn(db, current_user, session_id, session, data)
    except ModeNotAllowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This mode is not available for your account.",
        )
    # Each refusal names its case by `code` (the page words it from that, never
    # from `detail`); `chat_generating` is also what a send right
    # after a Stop meets while the stopped run still closes its turn.
    except ChatLimitReached:
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Limit of {CHAT_MAX_CONCURRENT} concurrent chats reached. Please wait for one to finish.",
            code=CHAT_LIMIT_REACHED,
            fields={"limit": CHAT_MAX_CONCURRENT},
        )
    except ChatAlreadyGenerating:
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This chat is already generating. Please wait for it to finish.",
            code=CHAT_GENERATING,
        )
    except EditSaveInProgress:
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Saving your last change. Try again in a moment.",
            code=SAVE_IN_PROGRESS,
        )
    except RecreateNeedsOnePost:
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Several posts are selected. Name the posts to recreate in your message.",
            code=RECREATE_SEVERAL_SELECTED,
        )

    # Fetch session with user message included (state was persisted above)
    updated_session = await get_session(current_user.id, session_id)
    if not updated_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found after update")

    messages, latest_post = events_to_messages(updated_session.events, session_id=session_id)
    # The cards' clicks as the GET reads them: a made image or video never shows its Generate again here.
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.image_offers import read_image_offers

    offers = await run_off_loop(read_image_offers, updated_session.state)
    return SendMessageTaskResponse(task_id=task_id, session=_build_session_detail(
        session_id, updated_session, messages, latest_post, image_offers=offers))


@router.get("/{session_id}/task", response_model=TaskStatusResponse)
async def get_task_status(
    session_id: str,
    current_user: CurrentUser,
    db: DbSession,
    wait_ms: int = Query(default=0, ge=0),
) -> TaskStatusResponse:
    """Check the status of an active agent task for a session.

    ``wait_ms`` (capped at 2.5 s): while the turn runs, or a stopped run's rescue
    still writes its closing line, wait up to that long for it to end and answer
    the moment it does, so the chat shows a finished or stopped turn at once
    instead of on its next poll.
    """
    # Ownership first: this route reads the owner's error text and clears their
    # task key, so it must never answer for a session the caller doesn't own.
    #
    # An existence probe, not a session load. The frontend polls this on a timer
    # for the whole length of a run, and `get_session` defaults to loading the
    # entire event history — so the old check paid for the full conversation on
    # every poll, growing with chat length exactly when polling is busiest, to
    # then throw all of it away.
    user_id = current_user.id
    # The caller is resolved; hand the request's pooled connection back before the
    # awaits below (the probe, then up to 2.5 s of Redis re-reads). Every Studio
    # turn is polled for its whole length, and the auth read's open transaction
    # held one connection idle all that time. Read only id from the row from here.
    await run_off_loop(db.commit)
    if not await session_exists(user_id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    result = await wait_task_status(user_id, session_id, wait_ms)
    if result.status == "failed" and not result.error:
        # A failure with no exception to show — rare, and once per run.
        result.error = generic_turn_error()
    return result


@router.post("/{session_id}/task/cancel", response_model=CancelTaskResponse)
async def cancel_task(session_id: str, current_user: CurrentUser, db: DbSession) -> CancelTaskResponse:
    """Cancel an active agent task for a session."""
    # Ownership first: revoking a task, clearing its Redis keys and writing a
    # "cancelled" row are all owner-only actions. Existence probe — the result was
    # never read, so there is no reason to load the transcript.
    if not await session_exists(current_user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return await cancel_turn(db, current_user.id, session_id)


def _post_not_selectable() -> CodedHTTPException:
    """Archived or unknown: a selection off the board numbered as "Post 0"."""
    return CodedHTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="This post is no longer in this chat.",
        code=POST_NOT_SELECTABLE,
    )


@router.post("/{session_id}/select-post", response_model=SessionDetailResponse)
async def select_post_route(session_id: str, data: SelectSessionPostRequest, current_user: CurrentUser) -> SessionDetailResponse:
    """Set the posts selected in a session (``post_ids``; ``post_id`` from an older tab) so the agent knows which
    posts to focus on."""
    session = await get_session(current_user.id, session_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    try:
        async with async_session_edit_lease(current_user.id, session_id) as token:
            wanted = data.post_ids if data.post_ids is not None else data.post_id
            updated_session = await select_post(current_user.id, session_id, wanted, edit_lease_token=token)
    except PostNotSelectable:
        raise _post_not_selectable()
    if not updated_session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Failed to update session")
    return await session_detail_for(session_id, updated_session)


@router.post("/{session_id}/settings-changes/{offer_id}/undo", response_model=SessionDetailResponse)
async def undo_settings_change_route(session_id: str, offer_id: str, current_user: CurrentUser, db: DbSession) -> SessionDetailResponse:
    """A ``settings_change`` card's Undo: the setting a typed ask changed is
    restored exactly as it was (``services/settings_changes.undo``, no model) and the card
    reads undone. 409 with a code when it cannot (``undone``, ``changed`` since in
    Settings, ``gone``, …). The owner's own session and a card it holds, else 404."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services import settings_changes
    from app.services.sessions import chat as _chat

    if not await session_exists(current_user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(current_user.id, session_id) as token:
        session = await get_session(current_user.id, session_id, with_events=False)
        if not session or is_assistant_surface(session.state or {}):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        try:
            log = await run_off_loop(
                settings_changes.undo_in_log, db, current_user, (session.state or {}).get(ACTION_CARDS_LOG_KEY), offer_id,
            )
        except settings_changes.SettingRefused as exc:
            raise CodedHTTPException(409, exc.message, code=exc.code)
        if log is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Change not found")
        updated = await _chat.update_session_state(
            current_user.id, session_id, {ACTION_CARDS_LOG_KEY: log}, edit_lease_token=token,
        )
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return await session_detail_for(session_id, updated)


@router.post("/{session_id}/setup-changes/{offer_id}/undo", response_model=SessionDetailResponse)
async def undo_setup_change_route(session_id: str, offer_id: str, current_user: CurrentUser) -> SessionDetailResponse:
    """A ``setup_change`` card's Undo: exactly the change that card shows comes back
    (``services/sessions/setup_card_undo``, no model), never the chat's last change, and the card reads
    undone. 409 with a code when it cannot (``undone``, ``changed`` since, ``gone``, an account it went
    out on, …). The owner's own session and a card it holds, else 404."""
    from app.services.sessions import chat as _chat
    from app.services.sessions.setup_card_undo import SetupUndoRefused, undo_setup_card

    if not await session_exists(current_user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(current_user.id, session_id) as token:
        session = await get_session(current_user.id, session_id, with_events=False)
        if not session or is_assistant_surface(session.state or {}):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        try:
            delta = await undo_setup_card(session.state or {}, str(current_user.id), offer_id)
        except SetupUndoRefused as exc:
            raise CodedHTTPException(409, exc.message, code=exc.code)
        if delta is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Change not found")
        updated = await _chat.update_session_state(current_user.id, session_id, delta, edit_lease_token=token)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return await session_detail_for(session_id, updated)


@router.post("/{session_id}/archive-offers/{offer_id}/dismiss", response_model=SessionDetailResponse)
async def dismiss_archive_offer_route(session_id: str, offer_id: str, current_user: CurrentUser) -> SessionDetailResponse:
    """An archive offer's Cancel: mark the latest reply's offer ``dismissed`` — nothing
    is archived, its card says it was cancelled, and a later click on it archives nothing
    (``agents/graph/pipeline/archive_offer``). The owner's own session and its current offer, else 404."""
    from app.agents.shared.constants import ARCHIVE_OFFER_KEY
    from app.services.sessions import chat as _chat

    if not await session_exists(current_user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(current_user.id, session_id) as token:
        session = await get_session(current_user.id, session_id, with_events=False)
        if not session or is_assistant_surface(session.state or {}):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        offer = (session.state or {}).get(ARCHIVE_OFFER_KEY)
        if not isinstance(offer, dict) or offer.get("offer_id") != offer_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Archive offer not found")
        updated = await _chat.update_session_state(
            current_user.id, session_id, {ARCHIVE_OFFER_KEY: {**offer, "dismissed": True}}, edit_lease_token=token,
        )
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return await session_detail_for(session_id, updated)


@router.post("/{session_id}/reply-offers/{offer_id}/dismiss", response_model=SessionDetailResponse)
async def dismiss_reply_offer_route(session_id: str, offer_id: str, current_user: CurrentUser, db: DbSession) -> SessionDetailResponse:
    """A reply card's Cancel: delete the offer's unsent reply drafts
    (``services/studio_replies.dismiss``) and mark its card ``dismissed``. Nothing is
    sent. The owner's own session and a card it holds, else 404."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services import studio_replies
    from app.services.sessions import chat as _chat

    # Ownership before the lease: a foreign id never holds another user's session.
    if not await session_exists(current_user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(current_user.id, session_id) as token:
        session = await get_session(current_user.id, session_id, with_events=False)
        if not session or is_assistant_surface(session.state or {}):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        state = session.state or {}
        log = studio_replies.dismissed_log(state.get(ACTION_CARDS_LOG_KEY), offer_id)
        if log is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reply offer not found")
        _deleted, offers = await run_off_loop(
            studio_replies.dismiss, db, current_user, state.get(studio_replies.REPLY_OFFER_KEY), offer_id,
        )
        updated = await _chat.update_session_state(
            current_user.id, session_id,
            {studio_replies.REPLY_OFFER_KEY: offers, ACTION_CARDS_LOG_KEY: log},
            edit_lease_token=token,
        )
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return await session_detail_for(session_id, updated)
