"""TikTok Display API returns up to 20 public videos in reverse chronological order."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.services.connectors.tiktok import API, provider_error
from .pages_platform import Fetched, FetchStop, TOKEN_EXPIRED

COUNTS = {"views": "view_count", "likes": "like_count", "replies": "comment_count", "reposts": "share_count"}
FIELDS = ",".join(("id", "create_time", "cover_image_url", "share_url", "video_description", "duration", *COUNTS.values()))


def cover_url(url):
    """Keep the Display API’s six-hour TTL with the URL; a fragment never reaches its CDN."""
    if not url:
        return None
    expiry = int((datetime.now(timezone.utc) + timedelta(hours=6)).timestamp())
    return urlunsplit(urlsplit(url)._replace(fragment=f"postory-tiktok-expiry={expiry}"))


def refresh_covers(db, connection, rows):
    """Query only this owner's video IDs, up to the Display API maximum per request."""
    if "video.list" not in (connection.granted_scopes or "").split():
        return 0
    rows = list(rows)
    token = connection.access_token
    ids = [str(row.platform_post_id) for row in rows]
    db.commit()
    renewed = {}
    with httpx.Client(timeout=10) as client:
        for offset in range(0, len(ids), 20):
            page = client.post(f"{API}/video/query/", params={"fields": "id,cover_image_url"},
                               headers={"Authorization": f"Bearer {token}"},
                               json={"filters": {"video_ids": ids[offset:offset + 20]}})
            if not page.is_success or provider_error(page) != "ok":
                break
            for video in page.json()["data"]["videos"]:
                if cover := cover_url(video.get("cover_image_url")):
                    renewed[str(video["id"])] = cover
    for row, identity in zip(rows, ids):
        if identity in renewed:
            row.media_urls = [renewed[identity]]
    if renewed:
        db.commit()
    return len(renewed)


def walk_context(connection):
    return {"token": connection.access_token, "scopes": (connection.granted_scopes or "").split()}


async def fetch_page(client, context, stream, cursor):
    if stream != "posts":
        return Fetched([], set(), None)
    if "video.list" not in context["scopes"]:
        raise FetchStop("scope_not_authorized")
    body = {"max_count": min(context.get("limit", 20), 20)}
    if cursor:
        body["cursor"] = int(cursor)
    response = await client.post(f"{API}/video/list/", params={"fields": FIELDS},
                                 headers={"Authorization": f"Bearer {context['token']}"}, json=body)
    code = provider_error(response)
    if code == "access_token_invalid":
        raise FetchStop(TOKEN_EXPIRED)
    if not response.is_success or code != "ok":
        raise FetchStop(code or f"http_{response.status_code}")
    data = response.json()["data"]
    items = []
    for video in data["videos"]:
        # The shared archive has non-null counts. A partial response cannot
        # overwrite known metrics with invented zeroes: a video missing one is
        # seen (in ``ids``, so never pruned) but not written from this page.
        if any(video.get(field) is None for field in COUNTS.values()):
            continue
        counts = {column: int(video[field]) for column, field in COUNTS.items()}
        cover = cover_url(video.get("cover_image_url"))
        items.append({**counts, "id": str(video["id"]), "text": video.get("video_description"),
                      "timestamp": datetime.fromtimestamp(video["create_time"], timezone.utc).isoformat(),
                      # The API names no type; a photo post is the one item with no length.
                      "media_type": "CAROUSEL" if video.get("duration") == 0 else "VIDEO",
                      "media_urls": [cover] if cover else [],
                      "permalink": video.get("share_url")})
    return Fetched(items, {str(video["id"]) for video in data["videos"]},
                   str(data["cursor"]) if data["has_more"] else None)
