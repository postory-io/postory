"""One row and one object, or neither — the storage half of an MCP attachment.

Split out of ``services/posts/media_from_url.py`` (seam: **the
flow · the storage transaction**) when video support pushed that module past
the 500-line cap. ``media_from_url`` decides WHAT is attached (the part, X's
rules, the fetch); this module claims the ``PostMedia`` row through the web's
own ``media.request_upload``, puts the object, confirms it, and undoes both on
any failure. Every storage call goes through the ``r2_storage`` and ``media``
MODULES at call time, which is what the tests patch.

A storage failure (R2 unconfigured, unreachable, refusing) is
``storage_unavailable`` — retryable, and nothing was attached. A refusal from a
rule (size, quota, count) keeps its own code.
"""

from __future__ import annotations

import logging
import time
from typing import BinaryIO, Callable, Optional
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from app.mcp.errors import McpFailure, Unavailable
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.services import media as media_service
from app.services import r2_storage

logger = logging.getLogger(__name__)

#: What a storage call raises when R2 cannot serve it: ``get_r2_client`` raises
#: ``RuntimeError`` without credentials; boto raises the other two for network,
#: auth and server failures.
STORAGE_ERRORS = (RuntimeError, BotoCoreError, ClientError)

STORAGE_UNAVAILABLE_MESSAGE = (
    "Media storage is unavailable right now; nothing was attached. "
    "Try again later."
)


def storage_unavailable(step: str) -> Unavailable:
    """The agent's error for a storage outage — logged here, because the MCP
    registry only reports ``internal_error`` to product analytics and an R2 outage must
    still be seen. Call from inside the ``except`` so the traceback rides."""
    logger.error(
        "MCP media attach: storage unavailable at %s",
        step,
        exc_info=True,
        extra={"failure_kind": "mcp_media_storage_unavailable"},
    )
    return Unavailable(STORAGE_UNAVAILABLE_MESSAGE, code="storage_unavailable")


def claim_row(
    db: Session,
    user: User,
    post: Post,
    *,
    file_name: str,
    mime_type: str,
    file_size: int,
    segment_id: Optional[UUID],
    commit: bool = False,
    unplaced: bool = False,
    media_id: Optional[UUID] = None,
) -> PostMedia:
    """``media.request_upload`` for real values, and the row it committed.

    The presigned URL it mints is discarded — nobody outside the backend is
    going to PUT to this key — but every rule it ran on the way to minting it
    (ownership, post status, MIME, per-file cap — the plan's video cap included
    — per-post count, the rolling byte quota) is exactly what this path needs.

    ``request_upload`` commits the row and only THEN presigns, so a presign
    failure raises with the row already in the table and its id never returned.
    The row is therefore caught as this session persists it — a listener on
    this one session, so a concurrent web upload's row can never be mistaken
    for ours — and removed on any failure before this function returns it.
    No object exists yet at that point, so none is deleted.

    ``media_id``: the row's id fixed by the caller beforehand (an AI video's
    finalisation); the row already there with it is returned as it is
    (``media.request_upload``).

    ``commit`` ends the transaction the row's re-read opened. The caller
    that passes it is about to PUT to R2, which takes seconds — and without the
    commit the session sits idle-in-transaction holding this row's UPDATE lock
    for all of them (``media_from_url``'s module docstring). Nothing is lost by
    committing early: the row is a PENDING claim, and every failure after this
    point runs ``compensate``, which handles a committed row (it re-reads it
    after the rollback) exactly as it handles an uncommitted one.
    """
    claimed: list[PostMedia] = []

    def _track(_session, instance) -> None:
        if isinstance(instance, PostMedia):
            claimed.append(instance)

    # The caller resolved this part itself: gone since is its 422, never the
    # composer's quiet ``unplaced`` (``media_library_attach.placement``).
    from app.services.media_library_attach import require_segment
    require_segment(post, segment_id)
    event.listen(db, "pending_to_persistent", _track)
    try:
        try:
            # Born on its part: set after the insert's commit, the row read as
            # part 1 in between.
            result = media_service.request_upload(
                db, user, post.id, file_name, mime_type, file_size,
                segment_id=segment_id, unplaced=unplaced, media_id=media_id,
            )
        finally:
            event.remove(db, "pending_to_persistent", _track)
        row = db.query(PostMedia).filter(PostMedia.id == result["media_id"]).one()
        if commit:
            db.commit()
        return row
    except Exception as exc:
        for orphan in claimed:
            compensate(db, orphan, drop_object=False)
        # A rule's refusal (HTTPException, LimitExceeded) is raised before the
        # insert and keeps its code; only a storage failure is re-labelled.
        if isinstance(exc, STORAGE_ERRORS):
            raise storage_unavailable("presign") from exc
        raise


def compensate(db: Session, row: PostMedia, *, drop_object: bool = True) -> None:
    """Undo a claimed row after a later step failed: no object, no row.

    Best effort and never raises over the original failure — the hourly
    ``cleanup_pending_uploads`` sweep is the backstop for anything left behind.
    ``drop_object=False`` when the failure came before any object was written.
    """
    try:
        # A failed flush leaves the session unusable until it is rolled back.
        # Nothing uncommitted is worth keeping on this path: the claimed row is
        # committed with its part already set.
        db.rollback()
        if not sa_inspect(row).persistent:
            return  # its INSERT never committed, so there is nothing to undo
        # rollback released the attachment transaction's aggregate locks.
        # Reacquire and re-read before any R2 side effect: a bulk approval may
        # now hold this draft, or another cleanup may already have removed it.
        from app.services.posts.media_locking import owned_media

        row = owned_media(db, row.user_id, row.id)
        if row is None:
            return
        r2_key = row.r2_key
        user_id, asset_id, claimed_at = row.user_id, row.asset_id, row.created_at
    except Exception:
        logger.error(
            "Failed to read a compensated media row",
            exc_info=True,
            extra={"failure_kind": "mcp_media_compensation"},
        )
        return
    from app.services.media_types import is_library_key
    if drop_object and not is_library_key(r2_key):
        try:
            r2_storage.delete_object(r2_key)
        except Exception:
            logger.error(
                "Failed to drop the R2 object of a compensated media row",
                exc_info=True,
                extra={"failure_kind": "mcp_media_compensation"},
            )
    try:
        db.delete(row)
        db.commit()
    except Exception:
        db.rollback()
        logger.error(
            "Failed to remove a compensated pending media row",
            exc_info=True,
            extra={"failure_kind": "mcp_media_compensation"},
        )
        return
    _discard_new_library_file(db, user_id, asset_id, claimed_at)


def _discard_new_library_file(db: Session, user_id, asset_id, claimed_at) -> None:
    """The library file the undone row's confirm made (``media.confirm_upload``
    links every confirmed file, ``explicit=False``) goes with the row, so a
    refused file takes no library room. A file the user had
    before is kept: a duplicate hit (made before the row was claimed), one saved
    on purpose (``keep_in_library``), or one a post, element or skill
    still uses (``delete_asset`` refuses it without ``force``)."""
    if asset_id is None or claimed_at is None:
        return
    from app.models.media_asset import MediaAsset
    from app.services.media_library import delete_asset

    try:
        asset = db.query(MediaAsset).filter(
            MediaAsset.id == asset_id, MediaAsset.user_id == user_id, MediaAsset.deleted_at.is_(None),
        ).first()
        if asset is None or asset.keep_in_library or asset.created_at < claimed_at:
            return
        delete_asset(db, user_id, asset_id)
    except HTTPException as exc:
        db.rollback()
        if exc.status_code != 409:  # 409: in use, kept on purpose
            logger.warning("A refused attachment's library file was not removed", exc_info=True,
                           extra={"failure_kind": "mcp_media_compensation"})
    except Exception:
        db.rollback()
        logger.error("A refused attachment's library file was not removed", exc_info=True,
                     extra={"failure_kind": "mcp_media_compensation"})


def store_and_confirm(
    db: Session, user: User, row: PostMedia, store: Callable[[], None], step: str, *, source: str = "post",
    duration_seconds: float | None = None,
) -> None:
    """Put the object (``store``), confirm the row — or leave neither behind.

    ``confirm_upload``'s 410 means the HEAD could not see an object this request
    has just written, which on this path is storage misbehaving, not an expired
    presign (the web meaning of that message); its 413 is a rule and keeps its
    code. The same mapping holds for every ``store`` — a bytes put, a streamed
    video upload, a server-side copy.
    """
    try:
        store()
        media_service.confirm_upload(db, user.id, row.id, source=source, duration_seconds=duration_seconds)
    except Exception as exc:
        compensate(db, row)
        if isinstance(exc, STORAGE_ERRORS) or (
            isinstance(exc, HTTPException) and exc.status_code == 410
        ):
            raise storage_unavailable(step) from exc
        raise


class DeadlineReader:
    """A file object whose ``read`` refuses once a monotonic deadline passes.

    What bounds a streamed upload in wall clock: boto3's per-request timeouts
    bound one request, not a transfer of many parts. The transfer manager
    reads every part through ``read``, and it aborts the multipart upload and
    re-raises when a read raises — so the overshoot is at most the part
    already in flight. Everything else is delegated to the wrapped file.
    """

    def __init__(self, inner: BinaryIO, deadline: float) -> None:
        self._inner = inner
        self._deadline = deadline

    def read(self, size: int = -1) -> bytes:
        if time.monotonic() > self._deadline:
            raise McpFailure(
                "That video took too long to copy into Postory; nothing was "
                "attached.",
                code="too_large",
                hint="Use a smaller or shorter video.",
            )
        return self._inner.read(size)

    def __getattr__(self, name: str):
        return getattr(self._inner, name)
