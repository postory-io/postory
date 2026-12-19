"""One Facebook Page page for the refresh's posts walk (``pages_platform``).

``GET /{page-id}/published_posts`` with the Page token (it does not expire):
the Page's own posts, newest first, cursor paged. One request carries every
count a column holds — reactions (likes), comments (replies), shares (reposts)
and the lifetime ``post_media_view`` insight (views, Meta's v25 replacement of
impressions) as a field expansion — so a page costs one call, whatever its size.

The media: a photo post's image (``attachments`` media, an album's
sub-attachments); a video's or reel's poster frame, and its file where Facebook
gives one on its own CDN (a shared YouTube link's ``source`` is an embed page,
not a file); a link share keeps its preview image. ``media`` is asked for whole:
its fields differ by attachment kind.

A 190/102 is ``token_expired`` (``platform_run`` marks the row dead and the run
asks for a reconnect).
"""

from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import urlsplit

import httpx

from .pages_instagram import terminal
from .pages_platform import TOKEN_EXPIRED, Fetched, FetchStop, http_failure
from .pages_threads import _iso

logger = logging.getLogger(__name__)

#: Items one list request asks for.
PAGE_LIMIT = 50
#: Counts ride on the list call: nothing to keep between refreshes.
PER_POST_INSIGHTS = False
#: The insight that fills ``views``.
VIEWS_METRIC = "post_media_view"

#: A post's media: the walk's, and the re-read of expiring links (``threads_media``).
MEDIA_FIELDS = "attachments{media_type,type,media,subattachments{media_type,media}}"
_FIELDS = (
    "id,message,created_time,permalink_url,shares,"
    f"{MEDIA_FIELDS},"
    "reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0),"
    f"insights.metric({VIEWS_METRIC}){{name,values}}"
)
_MEDIA_TYPE = {"photo": "IMAGE", "album": "CAROUSEL", "video": "VIDEO"}
_METRICS = ("views", "likes", "replies", "reposts", "quotes")


def walk_context(connection) -> dict:
    from app.services.connectors.meta_oauth import FACEBOOK_GRAPH

    return {"token": connection.access_token, "base": FACEBOOK_GRAPH, "page_id": connection.platform_user_id}


def _total(raw: dict, edge: str) -> int:
    return int(((raw.get(edge) or {}).get("summary") or {}).get("total_count") or 0)


def _views(raw: dict) -> int:
    for row in (raw.get("insights") or {}).get("data") or []:
        if isinstance(row, dict) and row.get("name") == VIEWS_METRIC:
            value = ((row.get("values") or [{}])[0] or {}).get("value")
            return int(value) if isinstance(value, (int, float)) else 0
    return 0


def _video_file(part: dict) -> Optional[str]:
    """The attachment's playable file: ``media.source`` on Facebook's CDN, else None."""
    source = ((part or {}).get("media") or {}).get("source")
    host = urlsplit(source).hostname or "" if isinstance(source, str) else ""
    return source if host.endswith(".fbcdn.net") else None


def _media(raw: dict) -> tuple[str, list[str], list[str]]:
    """``(media_type, image urls, video urls)`` of the post's first attachment."""
    attachments = (raw.get("attachments") or {}).get("data") or []
    if not attachments:
        return "TEXT", [], []
    first = attachments[0] or {}
    kind = _MEDIA_TYPE.get(str(first.get("media_type") or ""), "TEXT")
    parts = ((first.get("subattachments") or {}).get("data") or []) or [first]
    images = [
        src for part in parts
        if (src := (((part or {}).get("media") or {}).get("image") or {}).get("src"))
    ]
    return kind, images, [url for part in parts if (url := _video_file(part))]


def _item(raw: dict) -> dict:
    kind, images, videos = _media(raw)
    return {
        "id": str(raw.get("id") or ""),
        "text": raw.get("message"),
        "timestamp": _iso(raw.get("created_time")),
        "permalink": raw.get("permalink_url"),
        "media_type": kind,
        "media_urls": images,
        "video_urls": videos,
        "is_quote_post": False,
        "is_repost": False,
        "is_reply": False,
        **dict.fromkeys(_METRICS, 0),
        "views": _views(raw),
        "likes": _total(raw, "reactions"),
        "replies": _total(raw, "comments"),
        "reposts": int((raw.get("shares") or {}).get("count") or 0),
    }


async def fetch_page(client: httpx.AsyncClient, context: dict, stream: str, cursor: Optional[str]) -> Fetched:
    token = context.get("token")
    if not token:
        raise FetchStop(TOKEN_EXPIRED)
    if stream != "posts":
        # A Page has no timeline of its own comments: nothing to walk.
        return Fetched(items=[], ids=set(), next_cursor=None)
    limit = min(PAGE_LIMIT, context.get("limit") or PAGE_LIMIT)
    params = {"fields": _FIELDS, "limit": str(limit), "access_token": token}
    if cursor:
        params["after"] = cursor
    response = await client.get(f"{context['base']}/{context['page_id']}/published_posts", params=params)
    if response.status_code != 200:
        if terminal(response):
            raise FetchStop(TOKEN_EXPIRED)
        raise http_failure("facebook", stream, response)
    payload = response.json()
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise ValueError("Facebook published_posts response without data")
    items = [_item(row) for row in rows if isinstance(row, dict) and row.get("id")]
    paging = payload.get("paging") or {}
    after = (paging.get("cursors") or {}).get("after")
    return Fetched(
        items=items,
        ids={i["id"] for i in items},
        next_cursor=after if after and paging.get("next") else None,
    )


__all__ = ["MEDIA_FIELDS", "PER_POST_INSIGHTS", "VIEWS_METRIC", "fetch_page", "walk_context"]
