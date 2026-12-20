"""The call that publishes to X, guarded: a post whose answer was lost is looked
up, never blindly sent twice.

X takes no idempotency key on ``POST /2/tweets``. So the send is noted first
(``send_note``), and the next send of the same content to the same account
reads the account's own posts since then (:func:`find_landed`) and returns the
one that landed. A post another delivery recorded is never taken for this one,
so a deliberate second publish, or an equal part of one thread, still goes out.

The read is the official X API with the account's own token
(``x_connector_read``); X bills each post read, so it asks only from the send on
and only after a lost answer. A post made only inside a community may not be in
the account's timeline: there X's own duplicate rule is what is left.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
import unicodedata
from collections.abc import Callable
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from app.services import x_connector_read as read
from app.services.send_note import SendNote, recorded_ids, unknown
from app.services.x_connector_auth import X_API_BASE
from app.services.x_v2_tweets import is_retweet, posts_of, referenced

logger = logging.getLogger(__name__)

#: How far before ``sent_at`` a found post may be dated (clock skew).
LOOKBACK_SECONDS = 120
#: Pages (100 posts each) read back to the send before the answer is "unknown".
LOOKUP_PAGES = 3
#: The waits after a lost answer before the account's posts are read, in the
#: same run: most lost answers are settled here, with no failed attempt shown.
#: X lists a new post 7-17 s after it is made (seen live 12-20).
SETTLE_SECONDS = (5, 15)
#: Until then a post that is not listed is unknown, not absent.
LISTED_SECONDS = 60

_LINK = "\x00"
_LEADING_MENTIONS = re.compile(r"^(?:@\w+\s+)+")


def _squash(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def _is_this_post(tweet: dict, *, text: str, reply_to: str | None, has_media: bool) -> bool:
    """Whether a live post is the one we sent: its parent, whether it carries
    media, and its text, where X put a t.co link for each URL (any word of ours
    may stand there), added one for the media, escaped ``& < >`` and opened a
    reply with the handles it answers."""
    if is_retweet(tweet) or referenced(tweet, "replied_to") != (str(reply_to) if reply_to else None):
        return False
    if bool((tweet.get("attachments") or {}).get("media_keys")) != has_media:
        return False
    note = tweet.get("note_tweet") or {}
    live = note.get("text") or tweet.get("text") or ""
    for source in (note, tweet):
        for link in (source.get("entities") or {}).get("urls") or []:
            if isinstance(link, dict) and link.get("url"):
                live = live.replace(link["url"], "" if link.get("media_key") else _LINK)
    live, sent = _squash(html.unescape(live)), _squash(text)
    if reply_to:
        live, sent = (_LEADING_MENTIONS.sub("", f"{side} ").strip() for side in (live, sent))
    pattern = r"\S+".join(re.escape(piece) for piece in live.split(_LINK))
    return re.fullmatch(pattern, sent) is not None


async def find_landed(
    db: Session, *, connection_id, account_id: str | None, token: str, since: float,
    text: str, reply_to: str | None, has_media: bool,
) -> str | None:
    """The id of the account's post a lost send made, None when none is listed.
    A read that failed or did not reach back to ``since`` raises a retryable 502."""
    if not account_id:
        raise unknown("X", "no account id")
    start = datetime.fromtimestamp(since - LOOKBACK_SECONDS, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    params = {
        "max_results": str(read.MAX_RESULTS), "start_time": start, "exclude": "retweets",
        "tweet.fields": "created_at,referenced_tweets,attachments,entities,note_tweet",
    }
    ours: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            for _ in range(LOOKUP_PAGES):
                body = await read.get(client, f"/users/{account_id}/tweets", params, token)
                ours += [str(t["id"]) for t in posts_of(body)
                         if _is_this_post(t, text=text, reply_to=reply_to, has_media=has_media)]
                cursor = read.next_cursor(body)
                if not cursor:
                    break
                params["pagination_token"] = cursor
            else:
                if not ours:
                    raise unknown("X", "too many posts since")
    except read.XReadStop as stop:
        raise unknown("X", stop.reason) from stop
    except (httpx.HTTPError, ValueError) as exc:
        raise unknown("X", type(exc).__name__) from exc
    if not ours:
        return None
    # Oldest first: the earliest lost send, should two have landed.
    recorded = recorded_ids(db, connection_id, ours)
    return next((tweet_id for tweet_id in reversed(ours) if tweet_id not in recorded), None)


async def earlier_post(note: SendNote, landed: Callable) -> str | None:
    """The post an earlier send of this content made, None when there was no such
    send or it made none. Asked too soon after the send to tell: a retryable 502."""
    if note.sent_at is None:
        return None
    tweet_id = await landed()
    if tweet_id is None and time.time() - note.data.get("last_at", note.sent_at) < LISTED_SECONDS:
        raise unknown("X", "sent moments ago, not listed yet")
    if tweet_id is not None:
        logger.info("X: the earlier send landed as %s; not sending again", tweet_id)
        note.clear()
    return tweet_id


async def post_once(
    client: httpx.AsyncClient, body: dict, token: str, *, note: SendNote, landed: Callable,
) -> httpx.Response | str:
    """``POST /2/tweets``: X's response, or the id of the post when it is live
    though X's answer was lost (now, or on an earlier send). ``landed`` is the
    lookup since ``note.sent_at``; the caller ran it once already when the note
    was there before this call."""
    lost_before = note.sent_at is not None
    note.write(last_at=time.time())
    try:
        resp = await client.post(
            f"{X_API_BASE}/tweets", json=body,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        if not lost_before:
            note.clear()  # never reached X
        raise
    except httpx.TransportError as exc:
        logger.warning("X: the answer to a send was lost (%s); looking the post up", type(exc).__name__)
        for seconds in SETTLE_SECONDS:
            await asyncio.sleep(seconds)
            tweet_id = await landed()
            if tweet_id is not None:
                note.clear()
                return tweet_id
        raise
    if resp.status_code >= 500:
        return resp  # X may have made the post: the note stays
    if resp.status_code >= 400 and lost_before:
        # A refusal of this call says nothing of the earlier one — except the
        # bare 403 X also gives a duplicate: the earlier send may have landed
        # after the lookup that preceded this call.
        tweet_id = await landed() if resp.status_code == 403 else None
        if tweet_id is None:
            return resp
        note.clear()
        return tweet_id
    if resp.status_code < 400:
        resp.json()  # an unreadable success raises here, its note kept
    note.clear()
    return resp


__all__ = ["earlier_post", "find_landed", "post_once"]
