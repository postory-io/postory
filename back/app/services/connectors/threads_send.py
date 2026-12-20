"""The call that publishes a Threads container, guarded: a container whose
answer was lost is asked about, never replaced by a second one.

A container publishes once, and Meta says where it stands (``status``:
https://developers.facebook.com/docs/threads/troubleshooting). So its id is
noted before ``threads_publish`` (``send_note``), and the next send of the same
content reads it first (:func:`earlier_send`): PUBLISHED — the post is live and
is found among the account's own; FINISHED — the same container is published;
ERROR or EXPIRED — it can no longer go out, so a new one is made. Anything else
is unknown: a retryable 502, never a second post.
"""

from __future__ import annotations

import asyncio
import logging
import unicodedata
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from app.services.connectors.errors import (
    THREADS_API_BASE,
    _is_transient_threads_publish_error,
    _threads_oauth_error_code,
)
from app.services.send_note import SendNote, recorded_ids, unknown

logger = logging.getLogger(__name__)

#: How far before ``sent_at`` a found post may be dated (clock skew).
LOOKBACK_SECONDS = 120
#: Pages (50 posts each) read back to the send before the answer is "unknown".
LOOKUP_PAGES = 4
#: Meta's code for a container the publish endpoint does not see (yet).
NOT_VISIBLE = 24


def _squash(text: str | None) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


async def _read(client: httpx.AsyncClient, path: str, params: dict) -> dict:
    try:
        response = await client.get(f"{THREADS_API_BASE}/{path}", params=params)
        body = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError) as exc:
        raise unknown("Threads", type(exc).__name__) from exc
    if not isinstance(body, dict):
        raise unknown("Threads", f"status {response.status_code}")
    return body


async def _find_post(
    client: httpx.AsyncClient, db: Session, *, connection_id, access_token: str, since: float,
    text: str, reply_to: str | None,
) -> dict:
    """The account's own post a published container became."""
    start = since - LOOKBACK_SECONDS
    params = {
        "fields": "id,text,timestamp,permalink" + (",replied_to{id}" if reply_to else ""),
        "since": datetime.fromtimestamp(start, timezone.utc).strftime("%Y-%m-%d"),
        "limit": "50", "access_token": access_token,
    }
    ours: list[dict] = []
    for _ in range(LOOKUP_PAGES):
        body = await _read(client, "me/replies" if reply_to else "me/threads", params)
        posts = body.get("data") or []
        for post in posts:
            at = datetime.fromisoformat(post["timestamp"]).timestamp() if post.get("timestamp") else 0
            parent = str((post.get("replied_to") or {}).get("id") or "") or None
            if at >= start and parent == reply_to and _squash(post.get("text")) == _squash(text):
                ours.append(post)
        after = ((body.get("paging") or {}).get("cursors") or {}).get("after")
        if not posts or not after:
            break
        params["after"] = after
    recorded = recorded_ids(db, connection_id, [str(post["id"]) for post in ours]) if ours else set()
    # Oldest first: the earliest lost send, should two have landed.
    found = next((post for post in reversed(ours) if str(post["id"]) not in recorded), None)
    if found is None:
        raise unknown("Threads", "published, not listed yet")
    return found


async def earlier_send(
    client: httpx.AsyncClient, db: Session, note: SendNote, *, connection_id, access_token: str,
    text: str, reply_to: str | None,
) -> dict | str | None:
    """What became of an earlier send of this content: the live post's result,
    the id of its container still to be published, or None."""
    creation_id = note.data.get("creation_id")
    if creation_id is None:
        return None
    state = (await _read(client, creation_id, {"fields": "status", "access_token": access_token})).get("status")
    if state == "FINISHED":
        return creation_id
    if state in ("ERROR", "EXPIRED"):
        note.clear()
        return None
    if state != "PUBLISHED":
        raise unknown("Threads", f"container {state}")
    post = await _find_post(client, db, connection_id=connection_id, access_token=access_token,
                            since=note.sent_at, text=text, reply_to=str(reply_to) if reply_to else None)
    logger.info("Threads: the earlier send landed as %s; not sending again", post["id"])
    note.clear()
    return {"thread_id": str(post["id"]), "permalink": post.get("permalink")}


async def publish_container(
    client: httpx.AsyncClient, *, threads_user_id: str, access_token: str, creation_id: str, note: SendNote,
) -> httpx.Response:
    """``threads_publish``, retried on the spot while the container is not
    visible yet. The note goes once Meta answered for certain."""
    maybe_live = note.sent_at is not None
    note.write(creation_id=creation_id)
    for attempt in range(4):
        if attempt:
            await asyncio.sleep(2 * attempt)  # 2s, 4s, 6s
        response = await client.post(
            f"{THREADS_API_BASE}/{threads_user_id}/threads_publish",
            data={"creation_id": creation_id, "access_token": access_token},
        )
        if response.status_code == 200:
            break
        transient = _is_transient_threads_publish_error(response)
        if _threads_oauth_error_code(response) != NOT_VISIBLE and (transient or response.status_code >= 500):
            maybe_live = True
        if not transient:
            break
        # INFO, not WARNING: code 24 on attempt 1 is Meta's norm (the
        # container is not yet visible) and the retry handles it; a real
        # failure raises in the caller as "Failed to publish Threads post".
        logger.info("Threads publish transient error (attempt %d/4): %s", attempt + 1, response.text)
    if response.status_code != 200 and not maybe_live:
        note.clear()
    return response


__all__ = ["earlier_send", "publish_container"]
