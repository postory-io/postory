"""Finish one Studio edit across the ADK session and its publishable shadow."""

import logging

import anyio

from app.services.adk_session import get_session
from app.services.coded_http_error import CodedHTTPException, SAVE_UNAVAILABLE
from app.services.sessions.errors import ShadowSyncFailed
from app.services.sessions.post_shadow_probe import committed_shadow_revision

logger = logging.getLogger("app.api.routes.sessions")


def _rollback(db, session_id: str, post_id: str) -> None:
    try:
        db.rollback()
    except Exception:
        logger.critical(
            "Studio shadow SQL rollback failed session=%s post=%s",
            session_id, post_id, exc_info=True,
        )


async def _restore_original_state(
    state_writer, user_id, session_id: str, original_posts: list,
    original_archived: list, edit_lease_token: str | None, original_extra: dict | None = None,
) -> None:
    """Compensate an uncertain ADK write only under the caller's edit lease."""
    with anyio.fail_after(10, shield=True):
        restored = await state_writer(
            user_id=user_id, session_id=session_id,
            state_delta={"posts": original_posts, "archived_posts": original_archived, **(original_extra or {})},
            edit_lease_token=edit_lease_token,
        )
    if restored is None:
        raise RuntimeError("ADK state restore returned no session")


async def write_state_then_commit(
    db, user_id, session_id: str, post_id: str, shadow_write,
    current_posts: list, archived_posts: list, original_posts: list,
    original_archived: list, edit_lease_token: str | None, state_writer, extra_delta: dict | None = None,
    original_extra: dict | None = None,
):
    """ADK first, SQL commit second; compensate only with ownership and proof. ``extra_delta`` rides
    in the same write (the undo record, ``post_undo.change_delta``); a compensation puts
    ``original_extra`` (its keys' values from before) back with the posts."""
    delta = {"posts": current_posts, "archived_posts": archived_posts, **(extra_delta or {})}
    try:
        saved = await state_writer(
            user_id=user_id, session_id=session_id, state_delta=delta,
            edit_lease_token=edit_lease_token,
        )
    except BaseException as write_error:
        # The append may have committed and lost its reply. Read the state before
        # deciding whether to commit or roll back the still-open SQL transaction.
        try:
            with anyio.fail_after(10, shield=True):
                observed = await get_session(user_id, session_id, with_events=True)
            landed = observed is not None and all(
                observed.state.get(key) == value for key, value in delta.items()
            )
        except BaseException as observation_error:
            logger.critical(
                "Studio ADK write status uncertain session=%s post=%s", session_id, post_id,
                exc_info=True,
            )
            _rollback(db, session_id, post_id)
            try:
                await _restore_original_state(
                    state_writer, user_id, session_id, original_posts,
                    original_archived, edit_lease_token, original_extra,
                )
            except BaseException as restore_error:
                logger.critical(
                    "Studio ADK status uncertain and restore failed session=%s post=%s",
                    session_id, post_id, exc_info=True,
                )
                raise CodedHTTPException(status_code=503, detail="Couldn't save right now. Try again.", code=SAVE_UNAVAILABLE) from restore_error
            raise write_error from observation_error
        if not landed:
            _rollback(db, session_id, post_id)
            raise
        logger.warning("Studio ADK reply failed but write landed session=%s post=%s", session_id, post_id)
        saved = observed
        cancellation = write_error if not isinstance(write_error, Exception) else None
    else:
        cancellation = None
    if saved is None:
        _rollback(db, session_id, post_id)
        return None
    if shadow_write is None:
        if cancellation is not None:
            raise cancellation
        return saved

    shadow_id, revision = shadow_write
    pending_r2_keys = list(db.info.get("posts.parts.pending_r2_keys", []))
    try:
        db.commit()
    except Exception as commit_error:
        _rollback(db, session_id, post_id)
        try:
            shadow_exists, committed = committed_shadow_revision(shadow_id, user_id)
        except Exception:
            logger.critical(
                "Studio shadow commit uncertain and probe failed session=%s post=%s shadow=%s",
                session_id, post_id, shadow_id, exc_info=True,
            )
            raise CodedHTTPException(status_code=503, detail="Couldn't save right now. Try again.", code=SAVE_UNAVAILABLE) from commit_error
        if committed == revision:
            logger.error(
                "Studio shadow commit reply failed but write landed session=%s post=%s shadow=%s",
                session_id, post_id, shadow_id,
            )
            if pending_r2_keys:
                try:
                    from app.services.r2_storage import delete_objects

                    delete_objects(pending_r2_keys)
                except Exception:
                    logger.error(
                        "Studio committed shadow R2 cleanup failed session=%s post=%s",
                        session_id, post_id, exc_info=True,
                    )
            if cancellation is not None:
                raise cancellation
            return saved
        if not shadow_exists:
            logger.critical(
                "Studio shadow missing after commit error session=%s post=%s shadow=%s",
                session_id, post_id, shadow_id,
            )
            raise CodedHTTPException(status_code=503, detail="Couldn't save right now. Try again.", code=SAVE_UNAVAILABLE) from commit_error
        try:
            await _restore_original_state(
                state_writer, user_id, session_id, original_posts,
                original_archived, edit_lease_token, original_extra,
            )
        except Exception:
            logger.critical(
                "Studio shadow commit failed and ADK restore failed session=%s post=%s shadow=%s",
                session_id, post_id, shadow_id, exc_info=True,
            )
            raise CodedHTTPException(status_code=503, detail="Couldn't save right now. Try again.", code=SAVE_UNAVAILABLE) from commit_error
        raise ShadowSyncFailed() from commit_error
    if cancellation is not None:
        raise cancellation
    return saved
