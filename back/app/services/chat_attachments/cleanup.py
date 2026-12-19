"""Chat-photo sweeps run by the 10-minute media cleanup (``tasks/media_cleanup.py``).

``cleanup_incoming_objects``: the shared ``chat-incoming/`` prefix holds only
what browsers PUT and a confirm has not yet moved. A presigned PUT can be
replayed after its confirm, recreating the object, so the sweep goes by the
object's age, never by its row: anything there for over an hour is deleted.

``cleanup_chat_photos``:
* pending over an hour (presigned, never confirmed) — its objects and its row go;
* confirmed but never sent within 24 hours (the page was left) — its file goes;
* sent and past ``expires_at`` (30 days from sending) — its file goes; the chat
  state's ``expires_at`` is the same instant, so the bubble shows the expired
  plate and the agent says the photo is no longer stored (``registry.expired``).
A file that goes leaves its row ``removed`` (``removal.remove_rows``), counted in
the daily upload quota until that window passes; ``prune_removed_rows`` drops
such rows once they are older than the window plus ``REMOVED_ROW_GRACE``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.services import r2_storage
from app.services.chat_attachments.removal import remove_rows
from app.services.chat_attachments.uploads import INCOMING_PREFIX
from app.services.media_quota import UPLOAD_QUOTA_WINDOW

logger = logging.getLogger(__name__)

INCOMING_MAX_AGE = timedelta(hours=1)
PENDING_MAX_AGE = timedelta(hours=1)
UNSENT_MAX_AGE = timedelta(hours=24)
#: How long a removed row outlives the quota window it is counted in.
REMOVED_ROW_GRACE = timedelta(days=30)
#: Rows one sweep takes per branch; the next run (10 minutes) takes the rest.
SWEEP_BATCH = 500


def _stale_incoming_keys(cutoff: datetime) -> list[str]:
    client = r2_storage.get_r2_client()
    keys: list[str] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=r2_storage._bucket(None), Prefix=INCOMING_PREFIX):
        for obj in page.get("Contents", []):
            modified = obj.get("LastModified")
            if modified is not None and modified.astimezone(timezone.utc) < cutoff:
                keys.append(obj["Key"])
    return keys


def cleanup_incoming_objects(db: Session) -> int:
    """Delete every incoming object older than an hour; the number deleted."""
    del db  # the age is the object's own; no row is read
    keys = _stale_incoming_keys(datetime.now(timezone.utc) - INCOMING_MAX_AGE)
    failed = r2_storage.delete_objects(keys)
    if failed:
        logger.error(
            "Chat incoming sweep left %d objects", len(failed),
            extra={"failure_kind": "chat_incoming_sweep_partial"},
        )
    return len(keys) - len(failed)


def _batch(db: Session, *conditions) -> list[ChatAttachment]:
    return (
        db.query(ChatAttachment).filter(*conditions).order_by(ChatAttachment.created_at)
        .limit(SWEEP_BATCH).with_for_update(skip_locked=True).all()
    )


def _drop_pending(db: Session, rows: list[ChatAttachment]) -> int:
    """A presign never confirmed: nothing of it was kept, so its row goes with its objects."""
    pairs = [(row.id, row.r2_key, row.incoming_key) for row in rows]
    db.commit()
    failed = set(r2_storage.delete_objects([key for _, final, incoming in pairs for key in (final, incoming) if key]))
    gone = [i for i, final, incoming in pairs if final not in failed and incoming not in failed]
    if gone:
        db.query(ChatAttachment).filter(
            ChatAttachment.id.in_(gone), ChatAttachment.status == "pending",
        ).delete(synchronize_session=False)
    db.commit()
    return len(gone)


def prune_removed_rows(db: Session, now: datetime | None = None) -> int:
    """Removed rows past the quota window and the grace: nothing reads them any more."""
    now = now or datetime.now(timezone.utc)
    count = db.query(ChatAttachment).filter(
        ChatAttachment.status == "removed",
        ChatAttachment.created_at < now - UPLOAD_QUOTA_WINDOW - REMOVED_ROW_GRACE,
    ).delete(synchronize_session=False)
    db.commit()
    return count


def cleanup_chat_photos(db: Session) -> dict[str, int]:
    """One pass of the chat photos' lifecycle; how many each branch took."""
    now = datetime.now(timezone.utc)
    done = {
        "pending": _drop_pending(db, _batch(
            db, ChatAttachment.status == "pending", ChatAttachment.created_at < now - PENDING_MAX_AGE,
        )),
        "unsent": remove_rows(db, _batch(
            db, ChatAttachment.status == "uploaded", ChatAttachment.session_id.is_(None),
            ChatAttachment.created_at < now - UNSENT_MAX_AGE,
        )),
        "expired": remove_rows(db, _batch(
            db, ChatAttachment.status == "uploaded", ChatAttachment.session_id.is_not(None),
            ChatAttachment.expires_at <= now, ChatAttachment.source_asset_id.is_(None),
        )),
    }
    done["pruned"] = prune_removed_rows(db, now)
    if any(done.values()):
        logger.info("Chat photo sweep: %s", done)
    return done
