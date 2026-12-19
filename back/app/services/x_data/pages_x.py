"""One X page for the archive walk (``pages_platform``): the account's posts or its own replies.

``GET /2/users/:id/tweets`` with the account's own token (``x_connector_read``),
newest first, ``pagination_token`` paged, as far back as X keeps a timeline
(its 3,200 most recent posts):

* **posts** — ``exclude=replies,retweets``: the account's own posts. Thread
  parts are replies to itself, so they stay out, as a repost does.
* **replies** — ``exclude=retweets``, kept to the account's replies, each with
  the post it answers (``referenced_tweets.id`` expanded).

Every page carries the author's user object (``includes.users``): the profile
refresh rides on it (``profile.apply_timeline_profile``), and so does the
pinned post's id, so ``prune`` never reads a pinned post as missing. X ids are
time-ordered, so the page's own ids bound what it proves.
"""

from __future__ import annotations

from typing import Optional

import httpx

from app.services import x_connector_read as read
from app.services.x_v2_tweets import Includes, own_posts, own_replies, posts_of

from .pages_platform import Fetched, FetchStop

#: What each stream leaves out of the timeline.
_EXCLUDE = {"posts": ("replies", "retweets"), "replies": ("retweets",)}


def walk_context(connection) -> dict:
    """The account's id; its token comes fresh from ``pages.iter_timeline_pages``."""
    return {"user_id": str(connection.platform_user_id)}


async def fetch_page(client: httpx.AsyncClient, context: dict, stream: str, cursor: Optional[str]) -> Fetched:
    user_id = context["user_id"]
    params = read.timeline_params(
        limit=context.get("limit"), cursor=cursor, exclude=_EXCLUDE[stream],
        parents=stream == "replies",
    )
    try:
        payload = await read.get(client, f"/users/{user_id}/tweets", params, context["token"])
    except read.XReadStop as stop:
        raise FetchStop(stop.reason) from stop
    tweets = posts_of(payload)
    items = own_posts(payload, user_id) if stream == "posts" else own_replies(payload, user_id)
    pinned = Includes(payload).user(user_id).get("pinned_tweet_id")
    return Fetched(
        items=items,
        ids={str(t["id"]) for t in tweets},
        next_cursor=read.next_cursor(payload),
        pinned_id=str(pinned) if pinned and stream == "posts" else None,
    )
