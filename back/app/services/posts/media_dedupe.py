"""The same bytes onto the same draft part twice make ONE attachment.

A chat app retries, a user drops the same photo into the upload card twice, a
model calls ``attach_media_from_url`` again after a timeout it could not read.
Each of those used to store a second identical ``post_media`` row. No column
holds a hash and this is not worth a migration, so the memory is Redis:

    mcp:media_sha:{post_id}:{part}:{sha256} -> media_id   (7 days)

written after an attach has stored and confirmed its object
(``media_from_url._attach_download``), and read there under the draft's lock,
after the sniff and before ``request_upload``. A hit counts only while that
``PostMedia`` row is still uploaded on that same part — a removed attachment
leaves a key that points nowhere, which is a miss, so nothing ever needs to
delete one.

Redis is a convenience here, never a gate: any Redis error is a miss on the
read and a no-op on the write, and the attach goes on exactly as without it.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

#: How long the same bytes are recognised on a part.
TTL_SECONDS = 7 * 24 * 3600


def _key(post_id, part: int, sha256: str) -> str:
    return f"mcp:media_sha:{post_id}:{int(part)}:{sha256}"


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def existing(post_id, part: int, sha256: Optional[str], part_media: Iterable):
    """The row on this part that already holds these bytes, or None.

    ``part_media`` is what the part holds NOW (the caller re-read it under the
    lock), so a key whose row was removed or moved is simply not found.
    """
    if not sha256:
        return None
    try:
        media_id = _redis().get(_key(post_id, part, sha256))
    except Exception:  # noqa: BLE001 — a dedupe miss, never a failed attach
        logger.warning("media dedupe read failed", exc_info=True)
        return None
    if not media_id:
        return None
    for row in part_media:
        if str(row.id) == str(media_id):
            return row
    return None


def remember(post_id, part: int, sha256: Optional[str], media_id) -> None:
    """Record that ``media_id`` holds these bytes on this part. Never raises."""
    if not sha256 or media_id is None:
        return
    try:
        _redis().set(_key(post_id, part, sha256), str(media_id), ex=TTL_SECONDS)
    except Exception:  # noqa: BLE001 — the attach already succeeded
        logger.warning("media dedupe write failed", exc_info=True)
