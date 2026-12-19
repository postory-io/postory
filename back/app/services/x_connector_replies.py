"""Fetch the account's most recent X replies, through the official X API."""

import logging

import httpx

from app.services import x_connector_read as read
from app.services.x_v2_tweets import own_replies, posts_of

logger = logging.getLogger(__name__)

REPLIES_FETCH_LIMIT = 200
REPLIES_MAX_PAGES = 20


class XReplyCorpus(list):
    """Reply rows plus freshness/completeness for cache + scan consumers."""

    def __init__(self, rows=(), *, status: str = "complete", stop_reason: str | None = None):
        super().__init__(rows)
        self.status = status
        self.stop_reason = stop_reason


async def fetch_x_replies(
    user_id: str,
    *,
    limit: int = REPLIES_FETCH_LIMIT,
    connection=None,
) -> XReplyCorpus:
    """The account's latest ``limit`` replies, newest first, read with ``connection``'s token.

    Pages ``GET /2/users/:id/tweets`` (reposts left out) until ``limit`` replies,
    the end of the timeline, or :data:`REPLIES_MAX_PAGES`. A failed first page is
    ``failed``, a later one ``partial``: the caller keeps its cached rows then.
    """
    if connection is None or str(connection.platform_user_id or "") != str(user_id):
        return XReplyCorpus(status="failed", stop_reason=read.TOKEN_EXPIRED)
    try:
        token = await read.read_token(connection)
    except read.XReadStop as stop:
        if stop.reason == read.TOKEN_EXPIRED:
            read.mark_token_dead(connection)
        return XReplyCorpus(status="failed", stop_reason=stop.reason)

    replies: list[dict] = []
    seen: set[str] = set()
    cursor: str | None = None
    status, stop_reason = "complete", None
    async with httpx.AsyncClient(timeout=30.0) as client:
        for page in range(REPLIES_MAX_PAGES):
            params = read.timeline_params(limit=None, cursor=cursor, exclude=("retweets",), parents=True)
            try:
                body = await read.get(client, f"/users/{user_id}/tweets", params, token)
                posts_of(body)
            except read.XReadStop as stop:
                if stop.reason == read.TOKEN_EXPIRED:
                    read.mark_token_dead(connection)
                status, stop_reason = ("failed" if page == 0 else "partial"), stop.reason
                break
            except httpx.HTTPError as exc:
                logger.warning(
                    "X replies read failed on page %d: %s", page, type(exc).__name__,
                    extra={"failure_kind": "x_replies_provider", "platform": "x"},
                )
                status, stop_reason = ("failed" if page == 0 else "partial"), "transport"
                break
            except ValueError:
                logger.error("X replies page %d is not a timeline", page, exc_info=True,
                             extra={"failure_kind": "x_replies_provider", "platform": "x"})
                status, stop_reason = ("failed" if page == 0 else "partial"), "invalid_response"
                break
            for reply in own_replies(body, user_id):
                if reply["id"] not in seen and len(replies) < limit:
                    seen.add(reply["id"])
                    replies.append(reply)
            cursor = read.next_cursor(body)
            if len(replies) >= limit or not cursor:
                stop_reason = "cap" if len(replies) >= limit else "no_cursor"
                break
        else:
            stop_reason = "page_cap"
    return XReplyCorpus(replies, status=status, stop_reason=stop_reason)
