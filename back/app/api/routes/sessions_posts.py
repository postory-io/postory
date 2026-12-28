"""A chat session's posts: edit in place, archive / hard-delete, restore, purge archived.

Split out of ``routes/sessions.py``. No prefix and no tags of its own:
``routes/sessions.py`` includes it last (after ``sessions_chat``), which adds the
``/sessions`` prefix and the ``Sessions`` tag and keeps the old route order. Do not
mount it in ``app/main.py``. Handlers load the caller's session,
call ``app.services.sessions.posts`` and map its domain errors to HTTP. Every
``detail`` literal stays on its ``HTTPException`` here — ``test_server_strings``
registers prose only there.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session as SASession

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.session import (
    FitSessionPostRequest,
    RestoreOutcome,
    SessionDetailResponse,
    SetChatAccountsRequest,
    UpdateSessionPostRequest,
)
from app.services.adk_session import get_session, session_exists
from app.services.coded_http_error import DELIVERY_PUBLISHING, CodedHTTPException, PENDING_DELIVERY, POST_PUBLISHING
from app.services.session_edit_lease import async_session_edit_lease
from app.services.sessions.accounts import MAX_CHAT_ACCOUNTS
from app.services.sessions.detail import session_detail_for
from app.services.sessions.errors import (
    AccountNotFound,
    ArchivedPostNotFound,
    GhostThreadRefused,
    PartsOverrideInvalid,
    PartsTooManyToFit,
    SessionPostNotFound,
    ShadowDeliveryPending,
    ShadowSyncFailed,
    ThreadPlatformRefused,
    VariantAccountsInvalid,
    VariantAccountsUnavailable,
    VersionAlreadySent,
)
from app.services.sessions.post_fit import fit_session_post
from app.services.sessions.posts import (
    archive_session_post,
    delete_archived_session_post,
    restore_session_post,
    update_session_post,
)
from app.services.threads_util import multipart_refusal

# Prefix and tag come from `routes/sessions.py`'s router, which includes this one.
router = APIRouter()

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[SASession, Depends(get_db)]


async def _post_edit_token(session_id: str, current_user: CurrentUser):
    """Hold the edit lease from before session read through the final response."""
    # A foreign session must still report 404, even if its owner is generating.
    if not await session_exists(current_user.id, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(current_user.id, session_id) as token:
        yield token


PostEditToken = Annotated[str, Depends(_post_edit_token)]


@router.put("/{session_id}/posts/{post_id}", response_model=SessionDetailResponse)
async def update_post_route(
    session_id: str,
    post_id: str,
    data: UpdateSessionPostRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: PostEditToken,
) -> SessionDetailResponse:
    """Update a post in place, creating an archived copy of the old version."""
    session = await get_session(current_user.id, session_id, with_events=False)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    try:
        updated_session = await update_session_post(db, current_user, session_id, session, post_id, data, edit_lease_token=edit_lease_token)
    except SessionPostNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    except AccountNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Account not found",
        )
    except GhostThreadRefused:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ghost posts must be a single text post",
        )
    except ThreadPlatformRefused as refused:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=multipart_refusal(refused.platform),
        )
    except VariantAccountsInvalid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more variant accounts are invalid",
        )
    except VariantAccountsUnavailable:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more variant accounts are unavailable",
        )
    except PartsOverrideInvalid as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except VersionAlreadySent:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This channel already got its post, so its text can't change.",
        )
    except ShadowSyncFailed:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not save the post. Please try again.",
        )
    if not updated_session:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update session state")
    return await session_detail_for(session_id, updated_session)


@router.put("/{session_id}/accounts", response_model=SessionDetailResponse)
async def set_chat_accounts_route(
    session_id: str,
    data: SetChatAccountsRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: PostEditToken,
) -> SessionDetailResponse:
    """The chat's default accounts ("Write for"): a full list (``social_connection_ids``, the main
    one first) or a delta (``add`` / ``remove``). New posts are written for it; no post on the board moves (each
    owns its accounts). 409 with a code: ``last_account``, ``too_many_accounts``, ``account_not_found``,
    ``drafts_only``; 403 ``network_not_available``."""
    from app.services.sessions.chat_accounts import AccountsRefused, set_accounts

    session = await get_session(current_user.id, session_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    try:
        updated = await set_accounts(db, current_user, session_id, session, data, edit_lease_token=edit_lease_token)
    except AccountsRefused as exc:
        if exc.code == "network_not_available":
            raise CodedHTTPException(403, "This network is not available to this account yet.", code=exc.code)
        if exc.code == "last_account":
            raise CodedHTTPException(409, "A chat needs at least one account.", code=exc.code)
        if exc.code == "too_many_accounts":
            raise CodedHTTPException(409, f"A chat writes for at most {MAX_CHAT_ACCOUNTS} accounts.", code=exc.code)
        if exc.code == "account_not_found":
            raise CodedHTTPException(409, "One of those accounts isn't connected anymore.", code=exc.code)
        raise CodedHTTPException(409, "This chat's accounts can't change here.", code=exc.code)
    if not updated:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update session state")
    return await session_detail_for(session_id, updated)


@router.post("/{session_id}/posts/{post_id}/fit", response_model=SessionDetailResponse)
async def fit_post_route(
    session_id: str,
    post_id: str,
    data: FitSessionPostRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: PostEditToken,
) -> SessionDetailResponse:
    """Split every part over the account's per-post limit where it breaks."""
    session = await get_session(current_user.id, session_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    try:
        updated_session = await fit_session_post(
            db, current_user, session_id, session, post_id, data.social_connection_id,
            edit_lease_token=edit_lease_token,
        )
    except SessionPostNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    except AccountNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
    except GhostThreadRefused:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ghost posts must be a single text post",
        )
    except ThreadPlatformRefused as refused:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=multipart_refusal(refused.platform),
        )
    except PartsTooManyToFit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This post needs more than 25 parts to fit the account's limit. Shorten it first.",
        )
    except VersionAlreadySent:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This channel already got its post, so its text can't change.",
        )
    except ShadowSyncFailed:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not save the post. Please try again.",
        )
    if not updated_session:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update session state")
    return await session_detail_for(session_id, updated_session)


@router.delete("/{session_id}/posts/{post_id}", response_model=SessionDetailResponse)
async def delete_post_route(
    session_id: str,
    post_id: str,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: PostEditToken,
    hard: bool = False,
) -> SessionDetailResponse:
    """Archive a post (soft delete). Moves from posts to archived_posts.

    If hard=True, the post is permanently removed without archiving (used after publish).
    """
    session = await get_session(current_user.id, session_id, with_events=False)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    try:
        updated_session = await archive_session_post(db, current_user, session_id, session, post_id, hard=hard, edit_lease_token=edit_lease_token)
    except SessionPostNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    except ShadowDeliveryPending as exc:
        if exc.code == "publishing_now":  # out right now: nothing to cancel, it waits
            raise CodedHTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A delivery is publishing right now. Wait for it to finish, then try again.",
                code=DELIVERY_PUBLISHING,
            )
        raise CodedHTTPException(status_code=status.HTTP_409_CONFLICT, detail="This post has a pending delivery", code=PENDING_DELIVERY)
    if not updated_session:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update session state")
    return await session_detail_for(session_id, updated_session)


@router.post("/{session_id}/posts/{post_id}/restore", response_model=SessionDetailResponse)
async def restore_post_route(
    session_id: str,
    post_id: str,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: PostEditToken,
) -> SessionDetailResponse:
    """Restore an archived post by moving it from archived_posts to posts."""
    session = await get_session(current_user.id, session_id, with_events=False)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    try:
        updated_session, outcome = await restore_session_post(
            db, current_user, session_id, session, post_id, edit_lease_token=edit_lease_token)
    except ArchivedPostNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Archived post not found")
    if not updated_session:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update session state")
    detail = await session_detail_for(session_id, updated_session)
    return detail.model_copy(update={"restore": RestoreOutcome(**outcome) if outcome else None})


@router.delete("/{session_id}/posts/{post_id}/archived", response_model=SessionDetailResponse)
async def delete_archived_post_route(
    session_id: str,
    post_id: str,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: PostEditToken,
) -> SessionDetailResponse:
    """Permanently delete an archived post from history."""
    session = await get_session(current_user.id, session_id, with_events=False)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    try:
        updated_session = await delete_archived_session_post(db, current_user, session_id, session, post_id, edit_lease_token=edit_lease_token)
    except ArchivedPostNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Archived post not found")
    except ShadowDeliveryPending:
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This post is still being published. Delete it once that finishes.",
            code=POST_PUBLISHING,
        )
    if not updated_session:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update session state")
    return await session_detail_for(session_id, updated_session)
