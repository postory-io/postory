"""What a network was asked to publish while its answer is not known yet.

A publish call can land though its answer is lost (a timeout, a dropped
connection, a 5xx, a worker killed). X, Threads, Bluesky and LinkedIn take no
idempotency key, so before the call the send is noted in Redis and the note
goes once the network answered for certain. The next send of the same content
to the same account finds the note and asks the network first:
``x_connector_send``, ``connectors/threads_send``, ``bluesky/publish``,
``linkedin_connector``.

* **Keyed by the content, not the delivery row**: a delivery that ran out of
  retries is failed, and a person or an agent publishes the post again as a NEW
  row — that send must look first too.
* **Unknown is not absent**: a check that fails is a retryable 502
  (:func:`unknown`), never a second send.

Redis down: the send goes on without a note (logged).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

NOTE_PREFIX = "publish:send:"
NOTE_TTL_SECONDS = 24 * 3600


class SendNote:
    """``data``: the facts of a send of this content whose answer is not known
    (``sent_at`` and what the network needs to find it), or empty."""

    def __init__(self, network: str, connection_id, *content) -> None:
        body = json.dumps([network, str(connection_id), *content], default=str)
        self.key = NOTE_PREFIX + hashlib.sha256(body.encode()).hexdigest()
        self.data: dict = {}
        try:
            from app.services.task_redis import get_redis

            raw = get_redis().get(self.key)
            self.data = json.loads(raw) if raw else {}
        except Exception:
            logger.error("Send note unreadable; a retry cannot tell a lost send", exc_info=True)

    @property
    def sent_at(self) -> float | None:
        return self.data.get("sent_at")

    def write(self, **facts) -> None:
        """Before the call. An earlier lost send's time stays: the lookup reads back to it."""
        self.data = {"sent_at": time.time(), **self.data, **facts}
        try:
            from app.services.task_redis import get_redis

            get_redis().set(self.key, json.dumps(self.data), ex=NOTE_TTL_SECONDS)
        except Exception:
            logger.error("Send note not written; a retry cannot tell a lost send", exc_info=True)

    def clear(self) -> None:
        self.data = {}
        try:
            from app.services.task_redis import get_redis

            get_redis().delete(self.key)
        except Exception:
            logger.error("Send note not cleared", exc_info=True)


def recorded_ids(db, connection_id, ids: list[str]) -> set[str]:
    """Which of ``ids`` a delivery of this account already recorded as its own:
    a lookup never takes one of them for the post it looks for."""
    from sqlalchemy import or_

    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    found: set[str] = set()
    for model in (PublishTask, ScheduledPost):
        rows = db.query(model.platform_post_id, model.platform_post_ids).filter(
            model.social_connection_id == connection_id,
            or_(model.platform_post_id.in_(ids), *(model.platform_post_ids.contains([i]) for i in ids)),
        )
        for first, parts in rows:
            found |= {str(i) for i in [first, *(parts or [])] if i}
    return found & set(ids)


def unknown(name: str, reason: str) -> HTTPException:
    """The network did not say whether the earlier send landed: retryable."""
    logger.warning("%s: the lookup of an earlier send failed (%s); retrying later, not sending twice", name, reason)
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"{name} did not say whether the earlier send landed. Postory checks again before sending it twice.",
    )


__all__ = ["SendNote", "recorded_ids", "unknown"]
