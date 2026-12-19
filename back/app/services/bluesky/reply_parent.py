"""The record a Bluesky reply answers — read before the reply is created.

Split off ``publish.py`` at the 500-line cap: a reply's ``record.reply`` needs
its parent's CID and its thread root, which ``com.atproto.repo.getRecord``
gives, and a parent that no longer exists is a permanent refusal of the reply,
not a transient PDS error (:func:`reply_parent`).
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.bluesky.core import RECORD_NOT_FOUND, _pds_req, pds_refusal
from app.services.publish_failure_codes import with_failure_code


def _parse_at_uri(uri: str) -> tuple[str, str, str]:
    # at://did:plc:xxx/app.bsky.feed.post/rkey
    if not uri.startswith("at://"):
        raise ValueError(f"Not an AT URI: {uri}")
    parts = uri[5:].split("/")
    if len(parts) < 3:
        raise ValueError(f"Malformed AT URI: {uri}")
    return parts[0], parts[1], parts[2]


async def _get_record(
    connection: SocialConnection, db: Session, uri: str,
    *, finish_prepare: Callable[[], None] | None = None,
) -> dict:
    repo, collection, rkey = _parse_at_uri(uri)
    return await _pds_req(
        connection,
        db,
        "GET",
        "/xrpc/com.atproto.repo.getRecord",
        params={"repo": repo, "collection": collection, "rkey": rkey},
        **({"finish_prepare": finish_prepare} if finish_prepare else {}),
    )


async def reply_parent(
    connection: SocialConnection, db: Session, uri: str, boundary: dict,
) -> dict:
    """The record being replied to, or a permanent refusal when it is gone.

    A received reply deleted on Bluesky stays in Postory's store (no
    prune-on-miss off X), so an answer to it reaches here: the PDS answers
    ``getRecord`` with HTTP 400 ``RecordNotFound``. That was a 502 the
    publisher retried and then failed as unreachable. Now it is a 400
    (``client_error``: not retried, nothing charged — credits are taken only on
    success) and the received reply is marked unavailable, so the unanswered
    lists stop offering it.
    """
    try:
        return await _get_record(connection, db, uri, **boundary)
    except HTTPException as exc:
        if pds_refusal(exc) != (400, RECORD_NOT_FOUND):
            raise
    from app.services.x_data.writeback_reply import mark_received_gone

    mark_received_gone(db, connection, uri)
    raise with_failure_code(HTTPException(
        status_code=400,
        detail="The post being replied to no longer exists on Bluesky.",
    ), failure_codes.CLIENT_ERROR)


__all__ = ["_get_record", "_parse_at_uri", "reply_parent"]
