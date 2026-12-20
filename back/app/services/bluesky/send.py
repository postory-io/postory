"""The write that publishes to Bluesky, guarded: one post, one record key.

The key is ours and noted before the write (``send_note``). A send whose answer
was lost is looked up by that key: the post is there, or it is written again
under the same key, where a repo holds one record. A lookup that fails raises,
so nothing is written.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.bluesky.core import RECORD_NOT_FOUND, _pds_req, pds_refusal, post_url
from app.services.bluesky.reply_parent import _get_record
from app.services.networks.bluesky_gates import apply_writes_body, new_tid
from app.services.send_note import SendNote

logger = logging.getLogger(__name__)

POST = "app.bsky.feed.post"


def _live(handle: str, record: dict) -> dict:
    """The part's result from the record the PDS wrote, or still holds."""
    uri = record.get("uri") or ""
    return {
        "id": uri,
        "uri": uri,
        "cid": record.get("cid"),
        "permalink": post_url(handle, uri) if uri else None,
        "thread_id": uri,
        "tweet_id": uri,
    }


async def earlier_post(
    connection: SocialConnection, db: Session, handle: str, note: SendNote, boundary: dict,
) -> dict | None:
    """The result of an earlier send of this content that landed, else None."""
    rkey = note.data.get("rkey")
    if rkey is None:
        return None
    try:
        record = await _get_record(connection, db, f"at://{connection.platform_user_id}/{POST}/{rkey}", **boundary)
    except HTTPException as exc:
        if pds_refusal(exc) != (400, RECORD_NOT_FOUND):
            raise
        return None
    logger.info("Bluesky: the earlier send landed as %s; not sending again", record.get("uri"))
    note.clear()
    return _live(handle, record)


async def write_post(
    connection: SocialConnection, db: Session, handle: str, record: dict, gates: dict | None,
    *, is_root: bool, note: SendNote, boundary: dict,
) -> dict:
    """Write the post, with its gates in the same ``applyWrites`` when it has any."""
    did = connection.platform_user_id
    rkey = note.data.get("rkey") or new_tid()
    note.write(rkey=rkey)
    batch = apply_writes_body(did, record, gates, is_root=is_root, rkey=rkey)
    if batch is not None:
        written = await _pds_req(
            connection, db, "POST", "/xrpc/com.atproto.repo.applyWrites", body=batch, **boundary,
        )
        result = ((written or {}).get("results") or [{}])[0]
    else:
        result = await _pds_req(
            connection, db, "POST", "/xrpc/com.atproto.repo.createRecord",
            body={"repo": did, "collection": POST, "rkey": rkey, "record": record},
            **boundary,
        )
    note.clear()
    db.commit()
    return _live(handle, result)


__all__ = ["earlier_post", "write_post"]
