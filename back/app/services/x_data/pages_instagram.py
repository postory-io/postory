"""One Instagram page for the refresh's posts walk (``pages_platform``).

``GET /{ig-user-id}/media`` on the host the row was connected through
(``instagram_graph.graph_base``: graph.instagram.com for Instagram Login,
graph.facebook.com with the Page token for an account behind a Page): the
account's feed posts and reels, newest first, cursor paged. Stories are not
listed there (they expire in a day).

Counts: ``like_count`` and ``comments_count`` ride on the list; ``views`` and
``shares`` (stored as ``reposts``) come from ``/{media-id}/insights``, one call
per post, at most :data:`INSIGHTS_CONCURRENCY` at once. Only what a column holds
is asked for — everything Postory reads is shown to the user (a
Meta condition), so ``reach`` and ``saved`` are not read. A metric Meta refuses
for a media type (code 100) is retried one by one and the refused one skipped,
never failing the run; a read that fails (transport, 429, 5xx) keeps the post's
stored counts (``context["stored_counts"]``). A post older than the refresh window gets no insights
call, and an older post whose counts a refresh read within the day keeps them
(``execute._kept_counts``, ``context["kept_counts"]``).

A 190/102 is ``token_expired`` (``platform_run`` marks the row dead and the run
asks for a reconnect).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from .classify import parse_ts
from .pages_platform import TOKEN_EXPIRED, Fetched, FetchStop, http_failure
from .pages_threads import _iso

logger = logging.getLogger(__name__)

#: Items one list request asks for.
PAGE_LIMIT = 50
#: Insights calls in flight at once.
INSIGHTS_CONCURRENCY = 5
#: Counts cost one call per post: older posts keep a counts read within the day.
PER_POST_INSIGHTS = True
#: The insights metrics a column holds: ``views`` -> views, ``shares`` -> reposts.
INSIGHT_COLUMNS = {"views": "views", "shares": "reposts"}
#: Meta's "invalid metric for this media" code.
_INVALID_METRIC = 100

#: A post's media: the walk's, and the re-read of expiring links (``threads_media``).
MEDIA_FIELDS = "media_type,thumbnail_url,media_url,children{media_type,media_url,thumbnail_url}"
_FIELDS = f"id,caption,permalink,timestamp,like_count,comments_count,{MEDIA_FIELDS}"
_MEDIA_TYPE = {"IMAGE": "IMAGE", "VIDEO": "VIDEO", "CAROUSEL_ALBUM": "CAROUSEL"}
_METRICS = ("views", "likes", "replies", "reposts", "quotes")


def walk_context(connection) -> dict:
    from app.services.connectors.instagram_graph import graph_base

    return {
        "token": connection.access_token,
        "base": graph_base(connection),
        "user_id": connection.platform_user_id,
    }


def terminal(response: httpx.Response) -> bool:
    """Meta refused the token for good (190/102)."""
    from app.services.connectors.meta_oauth import META_TERMINAL_OAUTH_CODES, oauth_error_code

    return oauth_error_code(response) in META_TERMINAL_OAUTH_CODES or response.status_code == 401


def _media(raw: dict) -> tuple[str, list[str], list[str]]:
    """``(media_type, image urls, video urls)``; a video's thumbnail is an image."""
    kind = _MEDIA_TYPE.get(str(raw.get("media_type") or ""), "IMAGE")
    parts = ((raw.get("children") or {}).get("data") or []) if kind == "CAROUSEL" else [raw]
    images: list[str] = []
    videos: list[str] = []
    for part in parts:
        if str(part.get("media_type") or "") == "VIDEO":
            if part.get("media_url"):
                videos.append(part["media_url"])
            if part.get("thumbnail_url"):
                images.append(part["thumbnail_url"])
        elif part.get("media_url"):
            images.append(part["media_url"])
    return kind, images, videos


def _item(raw: dict) -> dict:
    kind, images, videos = _media(raw)
    return {
        "id": str(raw.get("id") or ""),
        "text": raw.get("caption"),
        "timestamp": _iso(raw.get("timestamp")),
        "permalink": raw.get("permalink"),
        "media_type": kind,
        "media_urls": images,
        "video_urls": videos,
        "is_quote_post": False,
        "is_repost": False,
        "is_reply": False,
        **dict.fromkeys(_METRICS, 0),
        "likes": int(raw.get("like_count") or 0),
        "replies": int(raw.get("comments_count") or 0),
    }


def _values(payload: dict) -> dict:
    out = {}
    for row in payload.get("data") or []:
        if not isinstance(row, dict) or row.get("name") not in INSIGHT_COLUMNS:
            continue
        values = row.get("values") or [{}]
        total = (row.get("total_value") or {}).get("value")
        value = total if total is not None else (values[0] or {}).get("value")
        if isinstance(value, (int, float)):
            out[INSIGHT_COLUMNS[row["name"]]] = int(value)
    return out


async def _insights(
    client: httpx.AsyncClient, base: str, token: str, media_id: str,
) -> tuple[dict, frozenset]:
    """``({column: count}, columns not read)`` for one post. A metric Meta gives
    none of (code 100 for this media type) is in neither; a read that failed
    (transport, 429, 5xx) names its columns, so the post keeps its stored counts
    (:func:`attach_insights`). Raises :class:`FetchStop` ``token_expired`` on a
    dead token."""
    from app.services.connectors.meta_oauth import oauth_error_code

    async def ask(metrics: str) -> Optional[httpx.Response]:
        try:
            return await client.get(
                f"{base}/{media_id}/insights", params={"metric": metrics, "access_token": token},
            )
        except httpx.HTTPError as exc:
            logger.info("x_data: instagram insights %s transport failure: %s", media_id, exc)
            return None

    every = frozenset(INSIGHT_COLUMNS.values())
    response = await ask(",".join(INSIGHT_COLUMNS))
    if response is None:
        return {}, every
    if response.status_code == 200:
        return _values(response.json()), frozenset()
    if terminal(response):
        raise FetchStop(TOKEN_EXPIRED)
    if oauth_error_code(response) != _INVALID_METRIC:
        logger.info("x_data: instagram insights %s answered %s", media_id, response.status_code)
        return {}, every
    # One metric this media type does not take: ask each alone, keep what answers.
    out: dict = {}
    unread: set[str] = set()
    for metric, column in INSIGHT_COLUMNS.items():
        single = await ask(metric)
        if single is not None and single.status_code == 200:
            out.update(_values(single.json()))
        elif single is not None and terminal(single):
            raise FetchStop(TOKEN_EXPIRED)
        elif single is None or oauth_error_code(single) != _INVALID_METRIC:
            unread.add(column)
    return out, frozenset(unread)


async def attach_insights(client: httpx.AsyncClient, context: dict, items: list[dict]) -> None:
    """Fill ``views``/``reposts`` on the items inside the window (see the module).

    A count whose read failed takes the archive's (``context["stored_counts"]``,
    ``execute._stored_counts``): the refresh rewrites every column, and a 0 there
    would erase the views a refresh read before.
    """
    kept = context.get("kept_counts") or {}
    stored = context.get("stored_counts") or {}
    since = context.get("window_since")
    wanted = []
    for item in items:
        if item["id"] in kept:
            for column in INSIGHT_COLUMNS.values():
                item[column] = int(kept[item["id"]].get(column) or 0)
            continue
        posted = parse_ts(item.get("timestamp"))
        if since is not None and posted is not None and posted < since:
            continue
        wanted.append(item)
    gate = asyncio.Semaphore(INSIGHTS_CONCURRENCY)

    async def one(item: dict) -> None:
        async with gate:
            values, unread = await _insights(client, context["base"], context["token"], item["id"])
        item.update(values)
        held = stored.get(item["id"]) or {}
        for column in unread:
            item[column] = int(held.get(column) or 0)

    await asyncio.gather(*(one(i) for i in wanted))


async def fetch_page(client: httpx.AsyncClient, context: dict, stream: str, cursor: Optional[str]) -> Fetched:
    token = context.get("token")
    if not token:
        raise FetchStop(TOKEN_EXPIRED)
    if stream != "posts":
        # Instagram has no timeline of the user's own comments: nothing to walk.
        return Fetched(items=[], ids=set(), next_cursor=None)
    limit = min(PAGE_LIMIT, context.get("limit") or PAGE_LIMIT)
    params = {"fields": _FIELDS, "limit": str(limit), "access_token": token}
    if cursor:
        params["after"] = cursor
    response = await client.get(f"{context['base']}/{context['user_id']}/media", params=params)
    if response.status_code != 200:
        if terminal(response):
            raise FetchStop(TOKEN_EXPIRED)
        raise http_failure("instagram", stream, response)
    payload = response.json()
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise ValueError("Instagram media response without data")
    items = [_item(row) for row in rows if isinstance(row, dict) and row.get("id")]
    await attach_insights(client, context, items)
    paging = payload.get("paging") or {}
    after = (paging.get("cursors") or {}).get("after")
    return Fetched(
        items=items,
        ids={i["id"] for i in items},
        next_cursor=after if after and paging.get("next") else None,
    )


__all__ = ["INSIGHT_COLUMNS", "MEDIA_FIELDS", "PER_POST_INSIGHTS", "attach_insights", "fetch_page", "terminal", "walk_context"]
