"""Delete one chat photo, or every photo of a deleted chat.

A photo not yet sent is just its objects and row. A sent one is also part of
its chat's state: under the chat's edit lease (a turn in flight answers 409
``generation_in_progress``, like every chat edit) its id joins
``chat_photos_removed`` — the bubble drops it and the agent forgets it — and
only then do its objects go. Copies on posts are their own media and stay.

The row stays, ``removed``: its bytes still count in the rolling daily upload
quota until that window passes (deleting must not refill the allowance), and
``cleanup.prune_removed_rows`` drops it later.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.services import r2_storage
from app.services.media_types import is_library_key
from app.services.chat_attachments import registry
from app.services.chat_attachments.uploads import owned
from app.services.loop_safe_locks import run_off_loop


def _bound_session(db: Session, user_id, attachment_id: UUID) -> Optional[str]:
    row = owned(db, user_id, attachment_id)
    session_id = row.session_id
    db.commit()
    return session_id


def remove_rows(db: Session, rows: list[ChatAttachment]) -> int:
    """Objects first, then each row marked ``removed`` (kept for the quota); a
    storage failure leaves its row as it was, to retry from. The number removed."""
    pairs = [(row.id, row.r2_key, row.incoming_key) for row in rows]
    db.commit()  # nothing held across the storage call
    failed = set(r2_storage.delete_objects([key for _, final, incoming in pairs for key in (final, incoming) if key and not is_library_key(key)]))
    gone = [i for i, final, incoming in pairs if final not in failed and incoming not in failed]
    if gone:
        db.query(ChatAttachment).filter(ChatAttachment.id.in_(gone)).update(
            # A document's text goes with its file.
            {ChatAttachment.status: "removed", ChatAttachment.text_content: None}, synchronize_session=False,
        )
    db.commit()
    return len(gone)


def delete_unsent(db: Session, user_id, attachment_id: UUID) -> bool:
    """Delete a photo no turn has sent; False when one sent it meanwhile."""
    row = owned(db, user_id, attachment_id, lock=True)
    if row.session_id is not None:
        db.commit()
        return False
    remove_rows(db, [row])
    return True


def _delete_bound(db: Session, user_id, attachment_id: UUID) -> None:
    rows = db.query(ChatAttachment).filter(
        ChatAttachment.id == attachment_id, ChatAttachment.user_id == user_id, ChatAttachment.status != "removed",
    ).all()
    remove_rows(db, rows)


def _late_delta(db: Session, user_id, session_id: str, state: dict) -> dict:
    from app.services.images.chat_turn import late

    return late(db, user_id, session_id, state).delta(state)


@asynccontextmanager
async def _lease(user_id, session_id: str, token: Optional[str]):
    from app.services.session_edit_lease import async_session_edit_lease

    if token is not None:
        yield token
        return
    async with async_session_edit_lease(user_id, session_id) as taken:
        yield taken


async def delete_photo(db: Session, user_id, attachment_id: UUID, *, lease_token: Optional[str] = None) -> None:
    """Delete one of the caller's chat photos (404 when it is not theirs). ``lease_token``: its chat's
    edit lease, already held by the caller."""
    from app.services.adk_session import get_session, update_session_state

    session_id = await run_off_loop(_bound_session, db, user_id, attachment_id)
    if session_id is None:
        if await run_off_loop(delete_unsent, db, user_id, attachment_id):
            return
        session_id = await run_off_loop(_bound_session, db, user_id, attachment_id)
    async with _lease(user_id, session_id, lease_token) as token:
        session = await get_session(user_id, session_id, with_events=False)
        if session is not None:
            state = session.state or {}
            removed = [str(i) for i in state.get(registry.REMOVED_KEY) or []]
            if str(attachment_id) not in removed:
                # One the chat shows but no turn numbered yet keeps the number it was shown with: never reused.
                late = {} if str(attachment_id) in registry.by_id(state) else await run_off_loop(
                    _late_delta, db, user_id, session_id, state)
                await update_session_state(
                    user_id, session_id, {**late, registry.REMOVED_KEY: [*removed, str(attachment_id)]},
                    with_events=False, edit_lease_token=token,
                )
        await run_off_loop(_delete_bound, db, user_id, attachment_id)


def _library_file(db: Session, user_id, attachment_id: UUID, force: bool) -> Optional[UUID]:
    """The live library file a chat photo or video shows (an AI or edited one is one), checked unused unless
    ``force`` (409 ``asset_in_use``); None for a photo that has none."""
    from app.models.media_asset import MediaAsset
    from app.services import media_library

    row = owned(db, user_id, attachment_id)
    asset = db.get(MediaAsset, row.source_asset_id) if row.source_asset_id else None
    asset_id = asset.id if asset is not None and asset.user_id == row.user_id and asset.deleted_at is None else None
    try:
        if asset_id is not None and not force:
            media_library.require_unused(db, asset_id)
    finally:
        db.commit()
    return asset_id


def everywhere_impact(db: Session, user_id, attachment_ids: list[UUID]) -> dict:
    """What "Delete everywhere" takes with these chat photos and videos: the live library files they show and the
    posts, chats, elements and skills that lose them — the Media library's own delete preview, so both confirms
    name the same things. Another user's id or a photo with no library file adds nothing."""
    from app.models.media_asset import MediaAsset
    from app.services import media_library, media_retention

    asset_ids = {asset_id for (asset_id,) in db.query(ChatAttachment.source_asset_id).filter(
        ChatAttachment.user_id == user_id, ChatAttachment.id.in_(attachment_ids),
        ChatAttachment.source_asset_id.is_not(None),
    ).all()}
    assets = media_library._live(db, user_id).filter(
        MediaAsset.id.in_(asset_ids)).all() if asset_ids else []
    return media_retention.impact(db, user_id, assets)


async def delete_everywhere(db: Session, user_id, attachment_id: UUID, *, force: bool = False) -> None:
    """Delete a chat photo or video from its chat AND its library file from Media, the posts, elements and
    skills that use it ("Delete everywhere"). A file in use answers 409 ``asset_in_use`` before
    anything is removed, unless ``force`` (the user confirmed it)."""
    from fastapi import HTTPException

    from app.services import media_library

    asset_id = await run_off_loop(_library_file, db, user_id, attachment_id, force)
    await delete_photo(db, user_id, attachment_id)
    if asset_id is None:
        return
    try:
        await run_off_loop(media_library.delete_asset, db, user_id, asset_id, force=force)
    except HTTPException as exc:
        if exc.status_code != 404:  # already gone from Media: what was asked
            raise


def purge_session_photos(db: Session, user_id, session_id: str) -> None:
    """Every photo of a deleted chat: its objects; rows kept ``removed`` (sync; the route runs it off the loop)."""
    rows = db.query(ChatAttachment).filter(
        ChatAttachment.user_id == user_id, ChatAttachment.session_id == session_id,
        ChatAttachment.status != "removed",
    ).all()
    if rows:
        remove_rows(db, rows)


def user_photo_keys(db: Session, user_id) -> list[str]:
    """Every object key a user's chat photos hold, for account deletion."""
    return [
        key for pair in db.query(ChatAttachment.r2_key, ChatAttachment.incoming_key)
        .filter(ChatAttachment.user_id == user_id).all() for key in pair if key
    ]
