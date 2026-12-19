"""Auth classification for Bluesky media uploads.

``core._pds_req`` refreshes once on a PDS 401 and then marks the connection
``expired`` on a second 401/403. The blob and video uploads bypass it — raw body
on the PDS, a separate host for video — and every non-2xx became ``None``, which
the caller turned into a 502. The publisher treats a 502 as transient, so a
revoked grant on a post WITH an image was retried twice (re-downloading the media
from R2 each time) and then reported as a non-auth failure, "fix it and
republish", while the account still read as connected everywhere. A text-only
post on the same connection took the correct auth branch.

These helpers give the upload paths the same handling. Lives beside publish.py
rather than inside it to keep that module under the file-size limit.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.bluesky import oauth
from app.services.bluesky.core import _persist_session, _session_user

logger = logging.getLogger(__name__)

# Same sentence _pds_req raises, so the user reads one message whether or not
# the post carried an attachment.
AUTH_DETAIL = "Bluesky authorization expired. Please reconnect."

UPLOAD_AUTH_STATUSES = (401, 403)


async def refresh_after_upload_401(connection: SocialConnection, db: Session) -> bool:
    """Force one token refresh, mirroring ``_pds_req``'s retry-once behaviour.

    Bluesky access tokens last ~60 minutes and die terminally when left cold, so
    one 401 is not proof the grant is gone — it may simply be stale. Raises a
    retryable 503 when the refresh itself can't reach the auth server, so the
    publisher retries instead of telling the user to reconnect a healthy account.
    """
    from app.services.bluesky.token_refresh import (
        BlueskyTokenRefreshTransient,
        ensure_bluesky_token_fresh,
    )

    try:
        return await ensure_bluesky_token_fresh(connection, db, force=True)
    except BlueskyTokenRefreshTransient as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not refresh Bluesky authorization. Please try again.",
        ) from exc


def raise_upload_auth_error(
    connection: SocialConnection,
    db: Session,
    *,
    what: str,
    status_code: int,
    body: str,
) -> None:
    """Mark the connection expired and raise the auth error (never returns)."""
    logger.error(
        "Bluesky %s auth error %s: %s",
        what,
        status_code,
        (body or "")[:300],
        extra={
            "failure_kind": "bluesky_upload_auth_failed",
            "connection_id": str(connection.id),
            "user_id": str(connection.user_id),
            "platform": "bluesky",
        },
    )
    if connection.token_status != "expired":
        connection.token_status = "expired"
        db.commit()
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=AUTH_DETAIL)


async def upload_blob(
    connection: SocialConnection, db: Session, data: bytes, mime: str,
    *, finish_prepare: Callable[[], None] | None = None,
) -> dict | None:
    """Upload one blob. Returns None on a non-auth failure (caller raises 502);
    raises 403 (and marks the connection expired) when the PDS refuses the token,
    exactly like ``_pds_req`` does for every other call."""

    async def _attempt():
        user = _session_user(connection)
        pds = (user.get("pds_url") or "").rstrip("/")
        url = f"{pds}/xrpc/com.atproto.repo.uploadBlob"
        if finish_prepare is not None:
            finish_prepare()

        def _do():
            return oauth.pds_authed_req(
                "POST", url, user, raw_body=data, content_type=mime
            )

        resp, nonce = await asyncio.to_thread(_do)
        user["dpop_pds_nonce"] = nonce
        _persist_session(connection, user)
        # Persist the nonce before another attachment's download can begin.
        if finish_prepare is not None:
            finish_prepare()
        return resp

    resp = await _attempt()
    if resp.status_code == 401:
        # A ~60-minute token may simply be stale — refresh once before writing
        # the connection off, same as the PDS request path.
        if await refresh_after_upload_401(connection, db):
            resp = await _attempt()
    if resp.status_code in UPLOAD_AUTH_STATUSES:
        raise_upload_auth_error(
            connection,
            db,
            what="uploadBlob",
            status_code=resp.status_code,
            body=resp.text,
        )
    if resp.status_code not in (200, 201):
        logger.error("uploadBlob failed: %s %s", resp.status_code, resp.text[:300])
        return None
    return (resp.json() or {}).get("blob")
