"""Normalize X API v2 posts into Postory's tweet dictionaries (the open edition's X reader).

A v2 page is ``data`` (the posts) plus ``includes`` (``users``, ``tweets``,
``media``) that the posts point into by id. :class:`Includes` indexes them once
per page; :func:`tweet_to_dict` and :func:`reply_to_dict` give every reader
(the archive walk, the account analysis, the received replies) the same dict:

``id, text, timestamp, likes, reposts, replies, quotes, views, views_available,
media_type, media_urls, video_urls, is_repost, is_quote_post, in_reply_to_id,
is_thread_reply, permalink, author_username, author_display_name,
author_avatar_url, author_id, author_profile, platform_label,
possibly_sensitive`` — a reply adds ``is_reply``, ``conversation_id`` and
``parent``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from app.services.x_connector_author import upgrade_avatar_variant
from app.services.x_connector_video import playable_variant


def _author_profile(user: dict) -> dict:
    """Flatten an X API v2 user object into one profile dict.

    Keys are absent-tolerant and land on ``None`` rather than 0, so an ingestion
    can tell "X omitted this" from "this account has zero followers".
    """
    user = user or {}
    metrics = user.get("public_metrics") or {}
    return {
        "screen_name": user.get("username"),
        "name": user.get("name"),
        # Upgraded here, not at the call site: `apply_timeline_profile` writes
        # this value onto the connection.
        "avatar_url": upgrade_avatar_variant(user.get("profile_image_url")),
        "description": user.get("description"),
        "followers_count": metrics.get("followers_count"),
        "friends_count": metrics.get("following_count"),
        "statuses_count": metrics.get("tweet_count"),
        "verified_type": user.get("verified_type") if user.get("verified_type") not in ("", "none") else None,
    }


class Includes:
    """A page's ``includes``, indexed: users and posts by id, media by key."""

    def __init__(self, payload: Optional[dict]):
        includes = (payload or {}).get("includes") or {}
        self.users = {str(u["id"]): u for u in includes.get("users") or [] if isinstance(u, dict) and u.get("id")}
        self.tweets = {str(t["id"]): t for t in includes.get("tweets") or [] if isinstance(t, dict) and t.get("id")}
        self.media = {
            str(m["media_key"]): m for m in includes.get("media") or []
            if isinstance(m, dict) and m.get("media_key")
        }

    def user(self, user_id) -> dict:
        return self.users.get(str(user_id or ""), {})


def posts_of(payload: Optional[dict]) -> list[dict]:
    """The page's posts (``data``), each a dict with an id."""
    data = (payload or {}).get("data") or []
    if not isinstance(data, list):
        raise ValueError("X API page data is not a list")
    return [t for t in data if isinstance(t, dict) and t.get("id")]


def referenced(tweet: dict, kind: str) -> Optional[str]:
    """The id of the post ``tweet`` references as ``kind`` (replied_to, quoted, retweeted)."""
    for ref in tweet.get("referenced_tweets") or []:
        if isinstance(ref, dict) and ref.get("type") == kind and ref.get("id"):
            return str(ref["id"])
    return None


def is_retweet(tweet: dict) -> bool:
    """A repost, read from X's structure (``referenced_tweets`` type ``retweeted``),
    never from its text starting "RT @"."""
    return referenced(tweet, "retweeted") is not None


def _parse_x_timestamp(raw) -> str:
    """X's ISO 8601 ``created_at`` (``2026-12-01T10:00:00.000Z``) as ``+00:00`` ISO."""
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).isoformat()
    except (ValueError, TypeError):
        return raw or ""


def _within_window(ts: str | None, cutoff: datetime) -> bool:
    """True if the ISO timestamp is at or after the cutoff. Unparseable or
    missing timestamps return True so a parse failure never truncates paging."""
    if not ts:
        return True
    try:
        return datetime.fromisoformat(ts) >= cutoff
    except (ValueError, TypeError):
        return True


def _media(tweet: dict, includes: Includes) -> tuple[str, list[str], list[str]]:
    """``(media_type, media_urls, video_urls)``: a picture per item (a video's poster)
    in ``media_urls``, the playable mp4s apart in ``video_urls``."""
    keys = (tweet.get("attachments") or {}).get("media_keys") or []
    items = [includes.media[str(k)] for k in keys if str(k) in includes.media]
    if not items:
        return "TEXT", [], []
    if items[0].get("type") in ("video", "animated_gif"):
        media_type = "VIDEO"
    elif len(items) > 1:
        media_type = "CAROUSEL"
    else:
        media_type = "IMAGE"
    media_urls = [u for u in (m.get("url") or m.get("preview_image_url") for m in items) if u]
    video_urls = []
    for m in items:
        if m.get("type") not in ("video", "animated_gif"):
            continue
        pick = playable_variant([
            {"content_type": v.get("content_type"), "url": v.get("url"), "bitrate": v.get("bit_rate")}
            for v in m.get("variants") or [] if isinstance(v, dict)
        ])
        if pick:
            video_urls.append(pick)
    return media_type, media_urls, video_urls


def _text(tweet: dict) -> str:
    """The post's whole text (a long post's ``note_tweet``), without the t.co links X
    appends for its media and its quoted post — the author never typed those."""
    text = (tweet.get("note_tweet") or {}).get("text") or tweet.get("text") or ""
    strip = set()
    for entry in (tweet.get("entities") or {}).get("urls") or []:
        if not isinstance(entry, dict) or not entry.get("url"):
            continue
        expanded = entry.get("expanded_url") or ""
        if entry.get("media_key") or (
            referenced(tweet, "quoted") and "/status/" in expanded
            and ("twitter.com" in expanded or "x.com" in expanded)
        ):
            strip.add(entry["url"])
    if strip:
        for url in strip:
            text = text.replace(url, "")
        text = re.sub(r"\s+", " ", text).strip()
    return text


def _withheld_label(tweet: dict) -> Optional[dict]:
    """A post X withholds in some countries — a legal takedown, stated on the post."""
    withheld = tweet.get("withheld") or {}
    countries = withheld.get("country_codes") or []
    scope = withheld.get("scope")
    if countries or scope:
        where = ", ".join(str(c) for c in countries[:5]) if countries else str(scope)
        return {"kind": "withheld", "text": f"Withheld in {where}"[:200]}
    return None


def tweet_to_dict(tweet: dict, includes: Includes) -> dict:
    """One v2 post as Postory's tweet dict.

    A repost is shown as the ORIGINAL (its author, text and media) with the
    repost's own id and time, so the UI renders it as a repost and dedup and
    the time window see when the user reposted.
    """
    original_id = referenced(tweet, "retweeted")
    original = includes.tweets.get(original_id or "")
    if original is not None:
        row = tweet_to_dict(original, includes)
        row.update(
            id=str(tweet["id"]), is_repost=True, is_quote_post=False,
            timestamp=_parse_x_timestamp(tweet.get("created_at")) or row["timestamp"],
            in_reply_to_id=None, is_thread_reply=False,
            possibly_sensitive=bool(tweet.get("possibly_sensitive") or row.get("possibly_sensitive")),
        )
        return row

    tweet_id = str(tweet.get("id") or "")
    metrics = tweet.get("public_metrics") or {}
    views_available = isinstance(metrics.get("impression_count"), int)
    media_type, media_urls, video_urls = _media(tweet, includes)
    author_id = str(tweet.get("author_id") or "") or None
    author = includes.user(author_id)
    in_reply_to = referenced(tweet, "replied_to")
    return {
        "id": tweet_id,
        "text": _text(tweet),
        "timestamp": _parse_x_timestamp(tweet.get("created_at")),
        "likes": metrics.get("like_count", 0),
        "reposts": metrics.get("retweet_count", 0),
        "replies": metrics.get("reply_count", 0),
        "quotes": metrics.get("quote_count", 0),
        "views": metrics.get("impression_count", 0) if views_available else 0,
        "views_available": views_available,
        "media_type": media_type,
        "media_urls": media_urls,
        "video_urls": video_urls,
        "is_repost": original_id is not None,
        "is_quote_post": referenced(tweet, "quoted") is not None,
        "in_reply_to_id": in_reply_to,
        # On a timeline a post with a parent of its own author's is a thread part;
        # the reply readers overwrite this on their rows (``reply_to_dict``).
        "is_thread_reply": bool(in_reply_to),
        "permalink": f"https://x.com/i/web/status/{tweet_id}" if tweet_id else None,
        "author_username": author.get("username") or None,
        "author_display_name": author.get("name") or None,
        "author_avatar_url": upgrade_avatar_variant(author.get("profile_image_url") or None),
        "author_id": author_id,
        "author_profile": _author_profile(author) if author else None,
        "platform_label": _withheld_label(tweet),
        "possibly_sensitive": bool(tweet.get("possibly_sensitive")),
    }


def reply_to_dict(tweet: dict, includes: Includes) -> dict:
    """A reply as Postory's reply dict: the tweet dict plus its parent and conversation."""
    row = tweet_to_dict(tweet, includes)
    parent_id = referenced(tweet, "replied_to")
    row["is_reply"] = True
    row["in_reply_to_id"] = parent_id
    row.pop("is_thread_reply", None)
    row["conversation_id"] = str(tweet.get("conversation_id") or "") or (None if parent_id else row["id"])
    parent = includes.tweets.get(parent_id or "")
    if parent is not None:
        row["parent"] = tweet_to_dict(parent, includes)
    else:
        # The parent was not expanded (deleted, protected): its author, when X named
        # them, and its id — the "view parent" link is built from both.
        handle = includes.user(tweet.get("in_reply_to_user_id")).get("username")
        row["parent"] = {"author_username": handle, "id": parent_id} if handle else None
    return row


def own_posts(payload: dict, user_id: str, *, include_retweets: bool = False) -> list[dict]:
    """The page's posts authored by ``user_id`` that are not replies (thread parts
    included are excluded too); reposts only when asked."""
    includes = Includes(payload)
    out = []
    for tweet in posts_of(payload):
        if str(tweet.get("author_id") or "") != str(user_id):
            continue
        if referenced(tweet, "replied_to"):
            continue
        if is_retweet(tweet) and not include_retweets:
            continue
        out.append(tweet_to_dict(tweet, includes))
    return out


def own_replies(payload: dict, user_id: str) -> list[dict]:
    """The page's replies authored by ``user_id`` (reposts never are)."""
    includes = Includes(payload)
    return [
        reply_to_dict(tweet, includes) for tweet in posts_of(payload)
        if str(tweet.get("author_id") or "") == str(user_id)
        and referenced(tweet, "replied_to") and not is_retweet(tweet)
    ]


__all__ = [
    "Includes",
    "is_retweet",
    "own_posts",
    "own_replies",
    "posts_of",
    "referenced",
    "reply_to_dict",
    "tweet_to_dict",
]
