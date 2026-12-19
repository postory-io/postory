"""Delete one post from Bluesky: ``com.atproto.repo.deleteRecord``.

Lexicon: ``repo`` (the account's DID), ``collection``, ``rkey``; the PDS
answers 200 and does nothing when the record is already gone ("deletes a
repository record, or ensures it doesn't exist"), so a repeat is safe and a
deleted post reads as ``deletion.DELETED`` either way.

A first part may carry a threadgate and a postgate under the post's own rkey
(``networks/bluesky_gates``); they are deleted after the post — never before
it, so a failed post delete leaves its reply rules in place — and a failure
there is logged, not the user's: the post itself is gone.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.bluesky.core import _pds_req, pds_refusal
from app.services.networks import deletion
from app.services.networks.bluesky_gates import POST, POSTGATE, THREADGATE

#: A post, or an Auto-plug's repost of one (``services/plugs/bluesky_api``).
REPOST = "app.bsky.feed.repost"

logger = logging.getLogger(__name__)


def _split_uri(uri: str) -> tuple[str, str, str]:
    """``at://<did>/<collection>/<rkey>`` → its three parts."""
    parts = uri.removeprefix("at://").split("/")
    if len(parts) != 3 or not all(parts):
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, "not a Bluesky record URI")
    return parts[0], parts[1], parts[2]


async def _delete_record(connection, db, repo: str, collection: str, rkey: str) -> None:
    await _pds_req(
        connection, db, "POST", "/xrpc/com.atproto.repo.deleteRecord",
        body={"repo": repo, "collection": collection, "rkey": rkey},
    )


async def delete_from_bluesky(
    db: Session, connection: SocialConnection, uri: str, *, with_gates: bool = False
) -> str:
    repo, collection, rkey = _split_uri(uri)
    if collection not in (POST, REPOST):
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"not a post record: {collection}")
    if repo != connection.platform_user_id:
        # Only the account's own repo is ours to write.
        raise deletion.DeleteFailed(deletion.FORBIDDEN, "record of another repo")
    if not connection.access_token or (connection.token_status and connection.token_status != "valid"):
        raise deletion.DeleteFailed(deletion.AUTH, "Bluesky authorization expired")

    from app.services.token_refresh import BlueskyTokenRefreshTransient, ensure_bluesky_token_fresh

    try:
        token_ok = await ensure_bluesky_token_fresh(connection, db)
    except BlueskyTokenRefreshTransient as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, "could not refresh Bluesky authorization") from exc
    if not token_ok:
        raise deletion.DeleteFailed(deletion.AUTH, "Bluesky authorization expired")

    try:
        await _delete_record(connection, db, repo, collection, rkey)
    except HTTPException as exc:
        raise _failure(exc) from exc

    if with_gates:
        for gate in (THREADGATE, POSTGATE):
            try:
                await _delete_record(connection, db, repo, gate, rkey)
            except HTTPException:
                logger.warning("Bluesky %s of %s left behind after its post was deleted", gate, uri, exc_info=True)
    return deletion.DELETED


def _failure(exc: HTTPException) -> deletion.DeleteFailed:
    """``_pds_req``'s refusal as a delete code: 403 is its "reconnect" (it has
    already refreshed once and marked the connection), 503 a refresh it could
    not reach, else the PDS's own HTTP status."""
    if exc.status_code == 403:
        return deletion.DeleteFailed(deletion.AUTH, "Bluesky authorization expired")
    upstream, name = pds_refusal(exc)
    if upstream == 429:
        return deletion.DeleteFailed(deletion.RATE_LIMITED, "Bluesky answered 429")
    return deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Bluesky answered {upstream or exc.status_code} {name or ''}".strip())
