"""One Pinterest page for the refresh's posts walk (``pages_platform``).

``GET /v5/pins?pin_metrics=true`` with the account's token: its own Pins,
newest first, bookmark paged, each with its lifetime numbers in one call —
``impression`` (views), ``reaction`` (likes), ``comment`` (replies) and
``save`` (reposts) where Pinterest gives them; a number it leaves out is 0, as
Facebook's. A Pin saved from someone else (``parent_pin_id``) is not the
account's writing and is skipped (seen, so never pruned).

A 401 is ``token_expired`` (``platform_run`` marks the row and the run asks for
a reconnect). A 403 — apps registered since 2026-09-14 may get
``PINNER_DATA_ACCESS_DENIED`` reading a non-business account's Pins without
Pinterest's pinner-data approval — ends the walk once (``http_403``), never
retried in a loop.
"""

from __future__ import annotations

from typing import Optional

import httpx

from .pages_platform import TOKEN_EXPIRED, Fetched, FetchStop, http_failure

#: Items one list request asks for (the API's most is 250).
PAGE_LIMIT = 50
#: Counts ride on the list call: nothing to keep between refreshes.
PER_POST_INSIGHTS = False
#: The archive column each lifetime metric fills.
_METRICS = {"views": "impression", "likes": "reaction", "replies": "comment", "reposts": "save"}
_MEDIA_TYPE = {"image": "IMAGE", "video": "VIDEO", "multiple_images": "CAROUSEL", "multiple_videos": "CAROUSEL",
               "multiple_mixed": "CAROUSEL"}
#: The image sizes a Pin's ``media.images`` carries, the largest first.
_SIZES = ("1200x", "600x", "400x300", "150x150")


def walk_context(connection) -> dict:
    from app.services.connectors.pinterest import api_base

    return {"token": connection.access_token, "base": api_base()}


def _image(images) -> Optional[str]:
    for size in _SIZES:
        url = ((images or {}).get(size) or {}).get("url")
        if url:
            return url
    return None


def _media(raw: dict) -> tuple[str, list[str]]:
    media = raw.get("media") or {}
    kind = _MEDIA_TYPE.get(str(media.get("media_type") or ""), "IMAGE")
    parts = media.get("items") if isinstance(media.get("items"), list) else [media]
    urls = [url for part in parts if (url := _image((part or {}).get("images")) or (part or {}).get("cover_image_url"))]
    return kind, urls


def _item(raw: dict) -> dict:
    kind, images = _media(raw)
    metrics = (raw.get("pin_metrics") or {}).get("lifetime_metrics") or (raw.get("pin_metrics") or {}).get("90d") or {}
    words = " — ".join(part for part in (raw.get("title"), raw.get("description")) if part)
    pin_id = str(raw.get("id") or "")
    return {
        "id": pin_id,
        "text": words or None,
        "timestamp": raw.get("created_at"),
        "permalink": f"https://www.pinterest.com/pin/{pin_id}/",
        "media_type": kind,
        "media_urls": images,
        "video_urls": [],
        "is_quote_post": False,
        "is_repost": False,
        "is_reply": False,
        "quotes": 0,
        **{column: int(metrics.get(name) or 0) for column, name in _METRICS.items()},
    }


async def fetch_page(client: httpx.AsyncClient, context: dict, stream: str, cursor: Optional[str]) -> Fetched:
    token = context.get("token")
    if not token:
        raise FetchStop(TOKEN_EXPIRED)
    if stream != "posts":
        return Fetched(items=[], ids=set(), next_cursor=None)
    params: dict = {"page_size": min(PAGE_LIMIT, context.get("limit") or PAGE_LIMIT), "pin_metrics": "true"}
    if cursor:
        params["bookmark"] = cursor
    response = await client.get(f"{context['base']}/pins", headers={"Authorization": f"Bearer {token}"},
                                params=params)
    if response.status_code == 401:
        raise FetchStop(TOKEN_EXPIRED)
    if response.status_code != 200:
        raise http_failure("pinterest", stream, response)
    payload = response.json()
    rows = payload.get("items")
    if not isinstance(rows, list):
        raise ValueError("Pinterest pins response without items")
    seen = {str(row["id"]) for row in rows if isinstance(row, dict) and row.get("id")}
    items = [_item(row) for row in rows if isinstance(row, dict) and row.get("id") and not row.get("parent_pin_id")]
    return Fetched(items=items, ids=seen, next_cursor=payload.get("bookmark") or None)


__all__ = ["PER_POST_INSIGHTS", "fetch_page", "walk_context"]
