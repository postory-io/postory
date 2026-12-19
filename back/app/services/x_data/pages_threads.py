"""One Threads page for the archive walk (``pages_platform``): posts or own replies.

* **posts** — ``GET /me/threads``: the user's own posts, newest first, cursor
  paged, the whole history (Threads launched 2023-07-05). A repost
  (``REPOST_FACADE``) is someone else's words and is marked ``is_repost`` so
  ``classify_post`` drops it, exactly as an X repost.
* **replies** — ``GET /me/replies``: the user's own replies, with the post they
  answer (``replied_to``) as the parent and ``root_post`` as the conversation.
  A connection whose ``reply_permission`` is False (``threads_read_replies``
  never granted) skips the stream with ``reply_permission_missing`` and a
  ``complete`` status, so the posts still land; Meta's code 10 mid-walk is the
  same answer.

Counts come from ``/{id}/insights`` (``threads_fetch.fetch_media_insights``:
bounded concurrency, transient retries): views, likes, replies, reposts,
quotes. There is no shares column, so shares are dropped. Meta refuses
insights for posts before :data:`INSIGHTS_START` — those are not asked for,
stored with zeros and marked not available on read (``mcp/platform_metrics``),
never an error. A post's counts cost a call of their own
(:data:`PER_POST_INSIGHTS`): a refresh keeps an older post's counts read within
the day (``context["kept_counts"]``), asks nothing for a post outside its
window (``context["window_since"]``), and a post whose insights read failed
keeps the archive's counts (``context["stored_counts"]``), never a 0 over them.

An OAuth 190/102 on the list call is ``token_expired``: the run fails with the
reconnect answer (``execute``) instead of "could not reach".
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Optional

import httpx

from .classify import parse_ts
from .pages_platform import (
    REPLY_PERMISSION_MISSING,
    TOKEN_EXPIRED,
    Fetched,
    FetchStop,
    http_failure,
)

logger = logging.getLogger(__name__)

#: A post's counts cost a call (``pages_platform.per_post_insights``).
PER_POST_INSIGHTS = True
#: The first day Meta's insights API answers for (THE literal; the read side
#: cites this name, ``mcp/platform_metrics``).
INSIGHTS_START = date(2024, 4, 13)
#: Items one list request asks for (the API's maximum).
PAGE_LIMIT = 100

_MEDIA = "media_type,media_url,thumbnail_url,children{media_type,media_url,thumbnail_url}"
_FIELDS = {
    "posts": f"id,text,timestamp,permalink,is_quote_post,is_reply,{_MEDIA}",
    "replies": (
        f"id,text,timestamp,permalink,is_quote_post,is_reply,{_MEDIA},"
        "root_post{id},replied_to{id,text,username,permalink,timestamp}"
    ),
}
_PATH = {"posts": "/me/threads", "replies": "/me/replies"}
#: Threads media types in the archive's vocabulary (X's and Bluesky's).
_MEDIA_TYPE = {
    "TEXT_POST": "TEXT",
    "IMAGE": "IMAGE",
    "VIDEO": "VIDEO",
    "CAROUSEL_ALBUM": "CAROUSEL",
    "AUDIO": "TEXT",
}
_METRICS = ("views", "likes", "replies", "reposts", "quotes")
_TERMINAL_OAUTH = (102, 190)


def walk_context(connection) -> dict:
    return {
        "token": connection.access_token,
        "reply_permission": connection.reply_permission,
        "username": connection.platform_username,
    }


def insights_known(posted_at: Optional[datetime]) -> bool:
    """Whether Meta answers insights for a post published at ``posted_at``."""
    if posted_at is None:
        return False
    return posted_at.astimezone(timezone.utc).date() >= INSIGHTS_START


def _iso(raw) -> Optional[str]:
    stamp = parse_ts(_offset_fix(raw))
    return stamp.isoformat() if stamp else None


def _offset_fix(raw):
    """``2026-10-11T07:48:01+0000`` → ``…+00:00`` (``fromisoformat`` wants the colon)."""
    text = str(raw or "")
    if len(text) > 5 and text[-5] in "+-" and text[-4:].isdigit():
        return f"{text[:-2]}:{text[-2:]}"
    return text or None


def _media(raw: dict) -> tuple[str, list[str], list[str]]:
    """``(media_type, image urls, video urls)`` — thumbnails are images."""
    kind = _MEDIA_TYPE.get(str(raw.get("media_type") or ""), "TEXT")
    parts = ((raw.get("children") or {}).get("data") or []) if kind == "CAROUSEL" else [raw]
    images: list[str] = []
    videos: list[str] = []
    for part in parts:
        if str(part.get("media_type") or "") == "VIDEO":
            if part.get("media_url"):
                videos.append(part["media_url"])
            if part.get("thumbnail_url"):
                images.append(part["thumbnail_url"])
        elif part.get("media_url") and str(part.get("media_type") or "") != "TEXT_POST":
            images.append(part["media_url"])
    return kind, images, videos


def _item(raw: dict, stream: str) -> dict:
    kind, images, videos = _media(raw)
    item = {
        "id": str(raw.get("id") or ""),
        "text": raw.get("text"),
        "timestamp": _iso(raw.get("timestamp")),
        "permalink": raw.get("permalink"),
        "media_type": kind,
        "media_urls": images,
        "video_urls": videos,
        "is_quote_post": bool(raw.get("is_quote_post")),
        "is_repost": str(raw.get("media_type") or "") == "REPOST_FACADE",
        "is_reply": bool(raw.get("is_reply")),
        **dict.fromkeys(_METRICS, 0),
    }
    if stream == "replies":
        parent = raw.get("replied_to") or {}
        item["parent"] = {
            "id": parent.get("id"),
            "text": parent.get("text"),
            "author_username": parent.get("username"),
            "timestamp": _iso(parent.get("timestamp")),
        }
        item["conversation_id"] = (raw.get("root_post") or {}).get("id")
    return item


async def _attach_insights(
    client: httpx.AsyncClient, token: str, items: list[dict], stream: str, context: dict,
) -> None:
    """Counts from ``/{id}/insights``, for the items a refresh wants (the module).

    ``context["kept_counts"]`` is ``{post id: stored counts}`` for posts older
    than 30 days whose counts a refresh already re-read within the day
    (``execute._kept_counts``): they take the stored counts
    and cost no call. A post older than ``context["window_since"]`` is past the
    refresh's window (``walk`` drops it): no call. A post whose read failed
    takes ``context["stored_counts"]`` (``execute._stored_counts``): the refresh
    rewrites every column, and a 0 there would erase what an earlier one read.
    """
    from app.services.connectors.errors import THREADS_API_BASE
    from app.services.threads_fetch import fetch_media_insights

    kept = context.get("kept_counts") or {}
    stored = context.get("stored_counts") or {}
    since = context.get("window_since")
    wanted = []
    for item in items:
        posted = parse_ts(item["timestamp"])
        if item["id"] in kept:
            item.update({key: int(kept[item["id"]].get(key) or 0) for key in _METRICS})
        elif since is not None and posted is not None and posted < since:
            continue
        elif insights_known(posted):
            wanted.append(item)
    if not wanted:
        return
    results = await fetch_media_insights(
        client, api_base=THREADS_API_BASE, access_token=token,
        media_ids=(i["id"] for i in wanted), kind="reply" if stream == "replies" else "post",
    )
    by_id = {r["id"]: r for r in results}
    for item in wanted:
        found = by_id.get(item["id"]) or {}
        source = found if found.get("insights_available") else (stored.get(item["id"]) or {})
        for key in _METRICS:
            item[key] = int(source.get(key) or 0)


def _oauth_code(response: httpx.Response) -> Optional[int]:
    from app.services.connectors.errors import _threads_oauth_error_code

    return _threads_oauth_error_code(response)


async def fetch_page(client: httpx.AsyncClient, context: dict, stream: str, cursor: Optional[str]) -> Fetched:
    from app.services.connectors.errors import THREADS_API_BASE

    if stream == "replies" and context.get("reply_permission") is False:
        raise FetchStop(REPLY_PERMISSION_MISSING, status="complete")
    token = context.get("token")
    if not token:
        raise FetchStop(TOKEN_EXPIRED)
    limit = min(PAGE_LIMIT, context.get("limit") or PAGE_LIMIT)
    params = {"fields": _FIELDS[stream], "limit": str(limit), "access_token": token}
    if cursor:
        params["after"] = cursor
    response = await client.get(f"{THREADS_API_BASE}{_PATH[stream]}", params=params)
    if response.status_code != 200:
        code = _oauth_code(response)
        if code in _TERMINAL_OAUTH:
            raise FetchStop(TOKEN_EXPIRED)
        if code == 10 and stream == "replies":
            raise FetchStop(REPLY_PERMISSION_MISSING, status="complete")
        raise http_failure("threads", stream, response)
    payload = response.json()
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise ValueError("Threads list response without data")
    items = [_item(row, stream) for row in rows if isinstance(row, dict) and row.get("id")]
    if stream == "replies":
        items = [i for i in items if i["is_reply"]]
    await _attach_insights(client, token, [i for i in items if not i["is_repost"]], stream, context)
    paging = payload.get("paging") or {}
    after = (paging.get("cursors") or {}).get("after")
    return Fetched(
        items=items,
        ids={str(row["id"]) for row in rows if isinstance(row, dict) and row.get("id")},
        next_cursor=after if after and paging.get("next") else None,
    )


__all__ = ["INSIGHTS_START", "PER_POST_INSIGHTS", "fetch_page", "insights_known", "walk_context"]
