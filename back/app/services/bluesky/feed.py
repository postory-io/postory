"""Bluesky public AppView feed fetching + normalization (no auth required)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Literal

from app.services.bluesky.core import post_url

logger = logging.getLogger(__name__)

BSKY_PUBLIC_API = "https://public.api.bsky.app"

FetchStatus = Literal["complete", "partial", "failed"]


@dataclass(frozen=True)
class BlueskyProfileSnapshot:
    profile: dict = field(default_factory=dict)
    status: FetchStatus = "failed"
    retryable: bool = False
    http_status: int | None = None


@dataclass(frozen=True)
class BlueskyFeedSnapshot:
    items: list[dict] = field(default_factory=list)
    status: FetchStatus = "failed"
    reached_end: bool = False
    reached_window_start: bool = False
    fetch_capped: bool = False
    retryable: bool = False
    http_status: int | None = None


def _retryable_status(status: int) -> bool:
    return status == 429 or status >= 500


async def fetch_bluesky_profile_snapshot(actor: str) -> BlueskyProfileSnapshot:
    """Fetch a profile while preserving failure classification for scan callers."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                f"{BSKY_PUBLIC_API}/xrpc/app.bsky.actor.getProfile",
                params={"actor": actor},
            )
    except Exception:
        logger.error("Bluesky getProfile request failed", exc_info=True)
        return BlueskyProfileSnapshot(status="failed", retryable=True)
    if resp.status_code != 200:
        logger.warning("getProfile failed %s: %s", resp.status_code, resp.text[:200])
        return BlueskyProfileSnapshot(
            status="failed",
            retryable=_retryable_status(resp.status_code),
            http_status=resp.status_code,
        )
    return BlueskyProfileSnapshot(profile=resp.json(), status="complete")


async def fetch_bluesky_profile(actor: str) -> dict:
    """Public AppView profile (no auth)."""
    return (await fetch_bluesky_profile_snapshot(actor)).profile


def _normalize_feed_item(item: dict, handle: str) -> dict | None:
    post = item.get("post") or {}
    record = post.get("record") or {}
    author = post.get("author") or {}
    uri = post.get("uri") or ""
    text = (record.get("text") or "").strip()
    reason = item.get("reason") or {}
    is_repost = (reason.get("$type") or "").endswith("reasonRepost")
    embed = post.get("embed") or record.get("embed") or {}
    embed_type = embed.get("$type") or ""
    is_quote_post = "app.bsky.embed.record" in embed_type

    media_urls: list[str] = []
    media_type = "TEXT"
    images = []
    if "images" in embed_type:
        images = embed.get("images") or []
    elif "recordWithMedia" in embed_type:
        media = embed.get("media") or {}
        if "images" in (media.get("$type") or ""):
            images = media.get("images") or []
    if images:
        media_type = "IMAGE" if len(images) == 1 else "CAROUSEL"
        for img in images:
            # AppView shape: img.thumb / fullsize, or nested
            url = img.get("fullsize") or img.get("thumb")
            if url:
                media_urls.append(url)
    if "video" in embed_type or "app.bsky.embed.video" in embed_type:
        media_type = "VIDEO"

    viewer_handle = author.get("handle") or handle
    author_did = author.get("did") or ""
    reply_meta = record.get("reply") or {}
    is_reply = bool(reply_meta)
    parent_ref = reply_meta.get("parent") or {}
    parent_uri = parent_ref.get("uri") or ""
    # at://did:plc:…/app.bsky.feed.post/rkey → parent author DID
    parent_did = ""
    if parent_uri.startswith("at://"):
        parts = parent_uri.split("/")
        if len(parts) >= 3:
            parent_did = parts[2]
    return {
        "id": uri,
        "text": text,
        "timestamp": record.get("createdAt") or post.get("indexedAt"),
        "permalink": post_url(viewer_handle, uri) if uri else None,
        "likes": int((post.get("likeCount") or 0)),
        "replies": int((post.get("replyCount") or 0)),
        "reposts": int((post.get("repostCount") or 0)),
        "quotes": int((post.get("quoteCount") or 0)),
        # AppView normally emits all four counters, including genuine zeros. Keep
        # availability explicit so reach never backfills older posts past a row
        # whose counters were absent from a partial provider response.
        "engagement_available": all(
            isinstance(post.get(key), int)
            and not isinstance(post.get(key), bool)
            and post.get(key) >= 0
            for key in ("likeCount", "replyCount", "repostCount", "quoteCount")
        ),
        "views": 0,
        "media_type": media_type,
        "media_urls": media_urls,
        "is_repost": is_repost,
        "is_quote_post": is_quote_post,
        "is_reply": is_reply,
        # Shape shared with X replies, so a reader can compare
        # parent.author_username to the account identity (DID or handle).
        "in_reply_to_id": parent_uri or None,
        "parent": {
            "author_username": parent_did or None,
            "author_did": parent_did or None,
        },
        "author_did": author_did or None,
        "author_handle": viewer_handle,
    }


async def _get_author_feed(
    actor: str,
    *,
    max_items: int,
    filter_name: str | None = None,
) -> list[dict]:
    """Paginate public AppView getAuthorFeed."""
    return (
        await _get_author_feed_snapshot(
            actor,
            max_items=max_items,
            filter_name=filter_name,
        )
    ).items


def _item_timestamp(item: dict) -> datetime | None:
    post = item.get("post") or {}
    record = post.get("record") or {}
    raw = record.get("createdAt") or post.get("indexedAt")
    if not raw:
        return None
    try:
        stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


async def _get_author_feed_snapshot(
    actor: str,
    *,
    max_items: int,
    filter_name: str | None = None,
    keep: Callable[[dict], bool] | None = None,
    max_scanned: int | None = None,
    window_start: datetime | None = None,
) -> BlueskyFeedSnapshot:
    """Paginate with explicit source status and predicate-aware early stopping."""
    import httpx

    out: list[dict] = []
    cursor = None
    scanned = 0
    completed_pages = 0
    reached_window_start = False
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            while len(out) < max_items and (max_scanned is None or scanned < max_scanned):
                page_limit = min(100, (max_scanned - scanned) if max_scanned else 100)
                if keep is None:
                    page_limit = min(page_limit, max_items - len(out))
                if page_limit <= 0:
                    break
                params: dict = {"actor": actor, "limit": page_limit}
                if filter_name:
                    params["filter"] = filter_name
                if cursor:
                    params["cursor"] = cursor
                resp = await client.get(
                    f"{BSKY_PUBLIC_API}/xrpc/app.bsky.feed.getAuthorFeed",
                    params=params,
                )
                if resp.status_code != 200:
                    logger.warning("getAuthorFeed failed: %s", resp.text[:200])
                    return BlueskyFeedSnapshot(
                        items=out,
                        status="partial" if completed_pages else "failed",
                        reached_window_start=reached_window_start,
                        retryable=_retryable_status(resp.status_code),
                        http_status=resp.status_code,
                    )
                data = resp.json()
                rows = data.get("feed") or []
                completed_pages += 1
                for item in rows:
                    scanned += 1
                    stamp = _item_timestamp(item)
                    if window_start is not None and stamp is not None and stamp <= window_start:
                        reached_window_start = True
                    norm = _normalize_feed_item(item, actor)
                    if norm and (keep is None or keep(norm)):
                        out.append(norm)
                    if len(out) >= max_items or (max_scanned is not None and scanned >= max_scanned):
                        break
                cursor = data.get("cursor")
                if not cursor:
                    return BlueskyFeedSnapshot(
                        items=out,
                        status="complete",
                        reached_end=True,
                        reached_window_start=reached_window_start,
                    )
    except Exception:
        logger.error("Bluesky getAuthorFeed request failed", exc_info=True)
        return BlueskyFeedSnapshot(
            items=out,
            status="partial" if completed_pages else "failed",
            reached_window_start=reached_window_start,
            retryable=True,
        )

    return BlueskyFeedSnapshot(
        items=out,
        status="complete",
        reached_window_start=reached_window_start,
        fetch_capped=bool(cursor),
    )


async def fetch_bluesky_posts(actor: str, max_posts: int = 100) -> list[dict]:
    """Fetch original posts (no pure replies) via public AppView."""
    # posts_and_author_threads: top-level posts + the author's own thread
    # continuations, excluding replies to other people.
    return (await fetch_bluesky_posts_snapshot(actor, max_posts=max_posts)).items


async def fetch_bluesky_posts_snapshot(
    actor: str, max_posts: int = 100
) -> BlueskyFeedSnapshot:
    return await _get_author_feed_snapshot(
        actor, max_items=max_posts, filter_name="posts_and_author_threads"
    )


async def fetch_bluesky_replies(actor: str, max_replies: int = 200) -> list[dict]:
    """Fetch the author's replies to others via public AppView.

    getAuthorFeed has no replies-only filter, so we page ``posts_with_replies``
    and keep items whose record has a ``reply`` parent. Sorted newest-first
    (AppView order). Used for profile-audit reply cadence like Threads.
    """
    return (await fetch_bluesky_replies_snapshot(actor, max_replies=max_replies)).items


async def fetch_bluesky_replies_snapshot(
    actor: str,
    max_replies: int = 200,
    *,
    now: datetime | None = None,
) -> BlueskyFeedSnapshot:
    """Fetch newest replies, stopping as soon as the requested corpus is full."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)
    return await _get_author_feed_snapshot(
        actor,
        max_items=max_replies,
        max_scanned=max(max_replies * 3, 300),
        filter_name="posts_with_replies",
        keep=lambda post: bool(post.get("is_reply") and not post.get("is_repost")),
        window_start=current - timedelta(days=7),
    )
