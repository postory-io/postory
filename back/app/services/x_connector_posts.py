"""Fetch the X post corpus the account analysis reads, through the official X API."""

import logging
from datetime import datetime, timedelta, timezone

import httpx

from app.services import x_connector_read as read
from app.services.x_v2_tweets import _within_window, own_posts, posts_of

logger = logging.getLogger(__name__)

POSTS_FETCH_LIMIT = 300            # hard cap on originals returned
POSTS_MAX_AGE_DAYS = 60            # preferred (soft) window — ~2 months
POSTS_MAX_AGE_DAYS_EXTENDED = 180  # hard cap window — ~6 months (escalation)
POSTS_MIN_DESIRED = 20             # escalation target: original posts to aim for
#: Pages one corpus read may take (100 posts each): X keeps 3,200 at most.
POSTS_MAX_PAGES = 10

#: The stop reason for X's own "this account is not viewable" answer — shared by
#: this read and ``x_data.pages`` / ``x_data.received_fetch``.
USER_UNAVAILABLE = read.USER_UNAVAILABLE


def never_posted_empty_fetch(
    status, *, profile_status, tweet_count, has_stored_posts
) -> bool:
    """A failed/partial empty walk of an account that has simply never posted.

    When this refresh's own /2/users says the account has 0 posts and none are
    stored, an empty walk is the account's true state whatever stopped it (X's
    unavailable answer to an empty timeline, or an error). Only a profile fetched
    fresh by this refresh counts (a stored count may predate posts); an unknown
    count (None), a count above 0 or stored posts (an account that deleted
    everything) keep the failure.
    """
    return (
        status in {"failed", "partial"}
        and profile_status == "fresh"
        and tweet_count == 0
        and not has_stored_posts
    )


class XPostCorpus(list):
    """Post rows plus freshness/completeness for paid scan consumers."""

    def __init__(self, rows=(), *, status: str, stop_reason: str | None = None):
        super().__init__(rows)
        self.status = status
        self.stop_reason = stop_reason


async def fetch_x_posts(
    user_id: str,
    max_posts: int = POSTS_FETCH_LIMIT,
    include_retweets: bool = False,
    max_age_days: int = POSTS_MAX_AGE_DAYS,
    min_posts: int = POSTS_MIN_DESIRED,
    max_age_days_extended: int = POSTS_MAX_AGE_DAYS_EXTENDED,
    *,
    connection=None,
) -> XPostCorpus:
    """The account's own posts, newest first, read with ``connection``'s token.

    The window escalates: the *preferred* window is ``max_age_days``; an account
    with fewer than ``min_posts`` originals there gets it widened toward
    ``max_age_days_extended``, only as far as needed. Reposts are collected
    (the analyzer reads the repost ratio) but never count toward ``max_posts``.
    """
    if connection is None or str(connection.platform_user_id or "") != str(user_id):
        return XPostCorpus(status="failed", stop_reason=read.TOKEN_EXPIRED)
    try:
        token = await read.read_token(connection)
    except read.XReadStop as stop:
        if stop.reason == read.TOKEN_EXPIRED:
            read.mark_token_dead(connection)
        return XPostCorpus(status="failed", stop_reason=stop.reason)

    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days_extended)
    soft_cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    all_tweets: list[dict] = []
    seen_ids: set[str] = set()
    originals_in_window = 0
    cursor: str | None = None
    fetch_status, stop_reason = "complete", None
    exclude = ("replies",) if include_retweets else ("replies", "retweets")

    async with httpx.AsyncClient(timeout=30.0) as client:
        for page in range(POSTS_MAX_PAGES):
            params = read.timeline_params(
                limit=None, cursor=cursor, exclude=exclude, parents=include_retweets,
            )
            try:
                body = await read.get(client, f"/users/{user_id}/tweets", params, token)
                posts_of(body)
            except read.XReadStop as stop:
                if stop.reason == read.TOKEN_EXPIRED:
                    read.mark_token_dead(connection)
                fetch_status, stop_reason = ("failed" if page == 0 else "partial"), stop.reason
                break
            except httpx.HTTPError as exc:
                logger.warning("X posts read failed on page %d: %s", page, type(exc).__name__)
                fetch_status, stop_reason = ("failed" if page == 0 else "partial"), "transport"
                break
            except ValueError:
                logger.error("X posts page %d is not a timeline for user %s", page, user_id,
                             exc_info=True, extra={"failure_kind": "x_data_provider", "platform": "x"})
                fetch_status, stop_reason = ("failed" if page == 0 else "partial"), "invalid_response"
                break
            tweets = own_posts(body, user_id, include_retweets=include_retweets)
            in_window_this_page = 0
            for t in tweets:
                if t["id"] in seen_ids:
                    continue
                seen_ids.add(t["id"])
                all_tweets.append(t)
                if _within_window(t.get("timestamp"), cutoff):
                    in_window_this_page += 1
                    originals_in_window += not t.get("is_repost")
            next_cursor = read.next_cursor(body)
            past_window = bool(tweets) and in_window_this_page == 0
            if originals_in_window >= max_posts or past_window or not next_cursor:
                stop_reason = (
                    "cap" if originals_in_window >= max_posts
                    else "past_window" if past_window else "no_cursor"
                )
                break
            cursor = next_cursor
        else:
            fetch_status = "partial" if all_tweets else "failed"
            stop_reason = "page_cap"

    in_window = sorted(
        (t for t in all_tweets if _within_window(t.get("timestamp"), cutoff)),
        key=lambda t: t.get("timestamp", ""),
        reverse=True,
    )
    originals = [t for t in in_window if not t.get("is_repost")]
    soft_cutoff_ts = soft_cutoff.isoformat()
    originals_soft = [t for t in originals if t.get("timestamp", "") >= soft_cutoff_ts]
    if len(originals_soft) >= min_posts:
        window_cutoff = soft_cutoff_ts
    elif len(originals) > min_posts:
        window_cutoff = originals[min_posts - 1].get("timestamp", "")
    else:
        window_cutoff = ""  # take everything in the hard window
    originals_final = [t for t in originals if t.get("timestamp", "") >= window_cutoff]
    if len(originals_final) > max_posts:
        window_cutoff = originals_final[max_posts - 1].get("timestamp", "")
    result = [t for t in in_window if t.get("timestamp", "") >= window_cutoff]
    if fetch_status == "complete" and not result:
        fetch_status = "fresh_empty"
    return XPostCorpus(result, status=fetch_status, stop_reason=stop_reason)
