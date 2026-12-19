"""The received-replies update's search hint: ONE page of new replies to the account per check.

Step 3 of ``received_stream``'s update. A reply the search page shows that the
store lacks forces a walk of its parent (``received_anchors.add_forced``); the
hint only ADDS walks. The high-water mark (``since_id``) is exclusive, so it is
settled only after the walks: :func:`settle_search` never moves it past a hit
whose forced anchor did not land. Split out of ``received_stream``
to keep that module under the 500-line cap.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from app.models.x_import import XImportRun

from . import received_fetch, received_parse, received_store
from . import received_anchors as anchors_mod
from .classify import RECEIVED_STREAM

if TYPE_CHECKING:
    from .received_stream import _Walk

#: A fetch stop that never reached the provider — it is not counted as a call.
NOT_A_CALL = received_fetch.NOT_A_CALL
_SUCCESS = ("completed", "partial")


def previous_search(walk: "_Walk") -> Optional[dict]:
    """The last successful run that covered this stream — its search state, or None."""
    row = (
        walk.db.query(XImportRun.result_json)
        .filter(
            XImportRun.social_connection_id == walk.connection.id,
            XImportRun.status.in_(_SUCCESS),
            XImportRun.id != walk.run.id,
            XImportRun.result_json["streams"].contains([RECEIVED_STREAM]),
        )
        .order_by(XImportRun.created_at.desc())
        .first()
    )
    if row is None:
        return None
    stream_json = (row.result_json or {}).get(RECEIVED_STREAM) or {}
    return stream_json.get("search") or {}


async def search_hint(walk: "_Walk", *, now: datetime) -> None:
    """ONE search page; a reply the store lacks forces a walk of its parent."""
    previous = previous_search(walk)
    if previous is None:
        walk.search = {"skipped": "first_run"}
        return
    connection = walk.connection
    if not connection.platform_username:
        walk.search = {"skipped": "no_handle"}
        return
    candidates = [received_store.newest_received_id(walk.db, connection.id), previous.get("max_id")]
    since_id = max((int(c) for c in candidates if c), default=None)
    payload, failure = await received_fetch.fetch_search_page(
        walk.client, connection.platform_username, since_id=since_id, connection=connection,
    )
    if payload is None:
        if failure not in NOT_A_CALL:
            walk.calls[received_fetch.CALLS["search"]] += 1
        # Keep the old high-water mark so the next run does not re-read the past.
        walk.search = {"since_id": since_id, "max_id": since_id, "stop_reason": failure}
        return
    walk.calls[received_fetch.CALLS["search"]] += 1
    walk.outcome.pages += 1
    walk.progress(pages_received_replies=1)
    page = received_parse.parse_search_page(payload, str(connection.platform_user_id))
    stored = received_store.stored_ids(walk.db, connection.id, [h.id for h in page.hits])
    forced: set[str] = set()
    for hit in page.hits:
        if hit.id in stored:
            continue
        state = walk.anchors.get(hit.parent_id)
        if state is not None and state.observed is not None and state.due > 0:
            continue  # already due; forcing it would only lose its count
        anchors_mod.add_forced(walk.anchors, hit.parent_id, conversation_id=hit.conversation_id, now=now)
        forced.add(hit.parent_id)
    walk.forced_ids |= forced
    walk.search_page_max = page.max_id
    # `max_id` is settled AFTER the walks (`settle_search`): `since_id` is
    # exclusive, so advancing it past a hit whose walk did not happen would lose
    # that reply for ever.
    walk.search = {
        "since_id": since_id,
        "max_id": since_id,
        "hits": len(page.hits),
        "forced": len(forced),
    }


def settle_search(walk: "_Walk") -> None:
    """Advance the search high-water mark only once every forced anchor landed.

    An anchor abandoned after ``MAX_WALK_FAILURES`` failed walks counts as landed
    (``received_stream._walk_anchor`` adds it to ``walked_ok``): holding the mark
    for it would re-force the same dead tweet from the same hit every check.
    """
    if not walk.search or walk.search.get("skipped") or "hits" not in walk.search:
        return
    if walk.forced_ids - walk.walked_ok:
        walk.search["pending_forced"] = len(walk.forced_ids - walk.walked_ok)
        return
    since_id = walk.search.get("since_id") or 0
    walk.search["max_id"] = max(walk.search_page_max or 0, since_id) or None
