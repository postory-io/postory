"""One Bluesky page for the archive walk (``pages_platform``): posts or own replies.

The public AppView (``bluesky/feed.py``'s host), no auth: a Bluesky
connection imports whatever its token state. Both streams page
``app.bsky.feed.getAuthorFeed`` for the connection's DID, 100 a page, cursor
paged, the whole history:

* **posts** — ``filter=posts_no_replies``: the author's own posts. A repost
  (``reasonRepost``) is someone else's words and is dropped by
  ``classify_post``, exactly as an X repost.
* **replies** — ``filter=posts_with_replies``, kept to the author's own replies;
  the feed item's ``reply.parent`` is the parent and ``reply.root`` the
  conversation. Thread continuations land here, flagged ``is_self_thread``
  by ``classify.reply_flags``, as X's do.

The platform post id is the AT-URI (``at://did/app.bsky.feed.post/rkey``):
stable, and unique per connection. Counts: likes, reposts, replies, quotes.
**Bluesky has no view counts**: ``views`` is stored 0 and the read side says
views are not available (``mcp/platform_metrics``), never that nobody saw it.

A video post stores its poster in ``media_urls`` and its HLS playlist in
``video_urls``, as X stores a thumbnail and an mp4 (:func:`video_links`).
"""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import unquote

import httpx

from .pages_platform import Fetched, http_failure

#: Items one request asks for (the AppView's maximum).
PAGE_LIMIT = 100
#: ``x_imported_*.platform_post_id`` / ``parent_post_id`` are String(100).
_ID_MAX = 100
_FILTER = {"posts": "posts_no_replies", "replies": "posts_with_replies"}


#: The AppView's video links: ``https://video.bsky.app/watch/<did>/<cid>/<file>``.
_WATCH = re.compile(r"^https://video\.bsky\.app/watch/([^/]+)/([^/]+)/[^/]+$")
_LEGACY_THUMB = re.compile(
    r"^https://video\.bsky\.app/watch/([^/]+)/([^/]+)/thumbnail\.jpg$"
)
#: Where the AppView's thumbnail link redirects (302). Stored directly: the
#: web's image hosts and the in-chat cards' CSP name this host, not the redirect.
VIDEO_CDN = "https://video.cdn.bsky.app"


def video_links(view: dict) -> tuple[list[str], list[str]]:
    """``(media_urls, video_urls)`` of an ``app.bsky.embed.video#view``: the
    poster on the video CDN and the playlist; empty lists for anything else."""
    thumb, playlist = view.get("thumbnail"), view.get("playlist")
    match = _WATCH.match(thumb) if isinstance(thumb, str) else None
    if match:
        did, cid = unquote(match.group(1)), match.group(2)
        thumb = f"{VIDEO_CDN}/hls/{did}/{cid}/thumbnail.jpg"
    media = [thumb] if isinstance(thumb, str) and thumb else []
    videos = [playlist] if isinstance(playlist, str) and playlist else []
    return media, videos


def legacy_video_links(
    media_type: Optional[str], media_urls: list[str], video_urls: list[str]
) -> tuple[list[str], list[str]]:
    """Render an old Bluesky video archive row without changing stored data.

    The old row has only the AppView thumbnail. A real AppView supplies the
    playlist at the same watch path; recent imports already hold both links.
    The exact source shape keeps X, Threads and new Bluesky rows unchanged.
    """
    if (
        media_type != "VIDEO"
        or video_urls
        or len(media_urls) != 1
        or not isinstance(media_urls[0], str)
    ):
        return media_urls, video_urls
    match = _LEGACY_THUMB.fullmatch(media_urls[0])
    if not match:
        return media_urls, video_urls
    encoded_did, cid = match.groups()
    poster = f"{VIDEO_CDN}/hls/{unquote(encoded_did)}/{cid}/thumbnail.jpg"
    playlist = f"https://video.bsky.app/watch/{encoded_did}/{cid}/playlist.m3u8"
    return [poster], [playlist]


def _video_view(embed: dict) -> Optional[dict]:
    """The video view of a post's embed — bare, or the media half of a quote."""
    for view in (embed, embed.get("media") or {}):
        if isinstance(view, dict) and "app.bsky.embed.video" in str(view.get("$type") or ""):
            return view
    return None


def walk_context(connection) -> dict:
    return {
        "actor": connection.platform_user_id or connection.platform_username,
        "did": connection.platform_user_id,
    }


def _parent(view) -> dict:
    """A feed item's ``reply.parent`` (a PostView, or a not-found/blocked stub)."""
    view = view if isinstance(view, dict) else {}
    record = view.get("record") or {}
    author = view.get("author") or {}
    uri = str(view.get("uri") or "")
    return {
        "id": uri if len(uri) <= _ID_MAX else "",
        "text": record.get("text"),
        "author_username": author.get("handle"),
        "author_display_name": author.get("displayName"),
        "author_avatar_url": author.get("avatar"),
        "timestamp": record.get("createdAt") or view.get("indexedAt"),
    }


def _item(raw: dict, stream: str, actor: str) -> Optional[dict]:
    from app.services.bluesky.feed import _normalize_feed_item

    item = _normalize_feed_item(raw, actor)
    if not item or not item.get("id") or len(item["id"]) > _ID_MAX:
        return None
    video = _video_view((raw.get("post") or {}).get("embed") or {})
    if video is not None:
        item["media_type"] = "VIDEO"
        item["media_urls"], item["video_urls"] = video_links(video)
    if stream == "replies":
        reply = raw.get("reply") or {}
        item["parent"] = _parent(reply.get("parent"))
        item["conversation_id"] = (reply.get("root") or {}).get("uri")
    return item


async def fetch_page(client: httpx.AsyncClient, context: dict, stream: str, cursor: Optional[str]) -> Fetched:
    from app.services.bluesky.feed import BSKY_PUBLIC_API

    actor = context["actor"]
    limit = min(PAGE_LIMIT, context.get("limit") or PAGE_LIMIT)
    params: dict = {"actor": actor, "limit": limit, "filter": _FILTER[stream]}
    if cursor:
        params["cursor"] = cursor
    response = await client.get(
        f"{BSKY_PUBLIC_API}/xrpc/app.bsky.feed.getAuthorFeed", params=params
    )
    if response.status_code != 200:
        raise http_failure("bluesky", stream, response)
    payload = response.json()
    rows = payload.get("feed")
    if not isinstance(rows, list):
        raise ValueError("Bluesky getAuthorFeed response without feed")
    own_did = context.get("did")
    items = []
    for raw in rows:
        item = _item(raw, stream, actor) if isinstance(raw, dict) else None
        if item is None:
            continue
        if stream == "replies" and not (
            item.get("is_reply")
            and not item.get("is_repost")
            and (not own_did or item.get("author_did") == own_did)
        ):
            continue
        items.append(item)
    ids = {
        str((raw.get("post") or {}).get("uri"))
        for raw in rows
        if isinstance(raw, dict) and (raw.get("post") or {}).get("uri")
    }
    return Fetched(items=items, ids=ids, next_cursor=payload.get("cursor") or None)


__all__ = ["VIDEO_CDN", "fetch_page", "video_links", "walk_context"]
