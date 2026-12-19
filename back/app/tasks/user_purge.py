"""Retry tasks that finish an account erasure the request couldn't complete.

``purge_user_data`` commits the account away and *then* cleans the two stores
that live outside the transaction: R2 blobs and the ADK chat tables. Neither can
be rolled back into the request, and once the ``users`` row is gone the user can
no longer log in to trigger the delete again — so a failure there used to mean
permanently orphaned data (findings L13 and L14).

Both tasks take only ``user_id`` and re-derive everything they need, so they are
idempotent, safe to retry, and self-healing for purges that failed before these
tasks existed.
"""

import logging
from typing import Optional
from uuid import UUID

from celery import shared_task
from sqlalchemy import text

from app.database import SessionLocal
from app.services.llm.litellm_clients import run_closing
from app.services import analytics_erasure  # noqa: F401  an edition that erases registers its retry task there
from app.services.r2_storage import abort_multipart, delete_objects, list_keys, list_multipart_uploads

logger = logging.getLogger(__name__)


def _account_is_gone(user_id: str) -> bool:
    """Guard: both tasks destroy data wholesale under a user prefix.

    Dispatched only after ``purge_user_data`` commits, so the account must not
    exist. If it does — a mis-dispatch, a replayed message, a recycled id — refuse
    rather than wipe a live user's media or chat history.
    """
    db = SessionLocal()
    try:
        row = db.execute(
            text("SELECT 1 FROM users WHERE id = CAST(:uid AS uuid)"), {"uid": user_id}
        ).first()
        return row is None
    finally:
        db.close()

# Every object an erasure deletes is user-prefixed: a library file is
# `{user_id}/library/…` and support media `feedback/{user_id}/{media_id}.{ext}`
# (services/support_media.py); a chat photo is `{user_id}/chat/…` once confirmed.
# Every browser PUT (a post upload, a library upload, a support file, a chat
# photo) lands under `chat-incoming/{user_id}/…` until its confirm copies it out
# (services/media.py, media_library_uploads.py, support_media.py,
# chat_attachments/uploads.py). That lets
# the retry rebuild the key list from the user id alone — no dead-letter table,
# and no user-identifying keys travelling through the broker or the logs. Each
# entry carries its bucket; `None` is the default media bucket.
_USER_KEY_PREFIXES = ("{user_id}/", "feedback/{user_id}/", "chat-incoming/{user_id}/")


def _user_key_prefixes() -> list[tuple[Optional[str], str]]:
    """(bucket, prefix) for every place one user's objects can be."""
    return [(None, prefix) for prefix in _USER_KEY_PREFIXES]


@shared_task(
    name="app.tasks.user_purge.retry_user_media_purge",
    ignore_result=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=3600,
    max_retries=10,
)
def retry_user_media_purge(user_id: str) -> int:
    """Delete every R2 object still under a deleted user's prefixes.

    Returns the number of deleted objects and aborted uploads. Raises on failure so
    Celery's backoff retries instead of leaving files in a public bucket.
    """
    if not _account_is_gone(user_id):
        logger.error(
            "Refusing to purge R2 media for an account that still exists",
            extra={"failure_kind": "user_purge_retry_live_account", "user_id": user_id},
        )
        return 0

    total = 0
    survivors = 0
    for bucket, prefix in _user_key_prefixes():
        owner_prefix = prefix.format(user_id=user_id)
        for key, upload_id in list_multipart_uploads(owner_prefix, bucket=bucket):
            abort_multipart(key, upload_id, bucket=bucket)
            total += 1
        keys = list_keys(owner_prefix, bucket=bucket)
        if not keys:
            continue
        total += len(keys)
        survivors += len(delete_objects(keys, bucket=bucket))

    if survivors:
        # Keys embed the user id and this logger ships to product analytics — count only.
        raise RuntimeError(
            f"{survivors} of {total} R2 objects survived the erasure retry"
        )
    if total:
        logger.info("Erasure retry deleted %d orphaned R2 objects", total)
    return total


@shared_task(
    name="app.tasks.user_purge.retry_adk_session_purge",
    ignore_result=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=3600,
    max_retries=10,
)
def retry_adk_session_purge(user_id: str) -> int:
    """Re-run the ADK chat-transcript deletion for an already-deleted account.

    Celery tasks are sync here, so the async ADK deletion runs under
    ``asyncio.run`` — awaiting it directly would register a coroutine that never
    executes.
    """
    from app.services.adk_session import delete_all_user_sessions

    if not _account_is_gone(user_id):
        logger.error(
            "Refusing to purge ADK sessions for an account that still exists",
            extra={"failure_kind": "user_purge_retry_live_account", "user_id": user_id},
        )
        return 0

    deleted = run_closing(delete_all_user_sessions(UUID(user_id)))
    logger.info("Erasure retry deleted %d orphaned ADK sessions", deleted)
    return deleted
