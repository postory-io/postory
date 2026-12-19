"""Bluesky public-feed normalization (``app.services.bluesky.feed``).

Feed items feed readers that were written against the
X reply shape — so a normalized Bluesky reply must expose ``parent.author_username``
(set to the parent's DID) or the "replies to others" signal silently reads as zero.
Pagination must degrade gracefully: a mid-walk error returns what was collected, and
a missing cursor ends the walk rather than looping.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.bluesky import feed
from app.services.bluesky.core import post_url

APPVIEW = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"


def _item(*, uri="at://did:plc:a/app.bsky.feed.post/rk", author=None, record=None, **post):
    p = {"uri": uri, "author": author or {}, "record": record or {"text": "hi"}}
    p.update(post)
    return {"post": p}


# ── _normalize_feed_item ───────────────────────────────────────────────────────


def test_normalize_marks_repost_and_takes_ids_from_the_post():
    item = _item(
        uri="at://did:plc:a/app.bsky.feed.post/rk",
        author={"handle": "bob.bsky.social", "did": "did:plc:bob"},
        record={"text": "reposted", "createdAt": "2026-01-01T00:00:00Z"},
    )
    item["reason"] = {"$type": "app.bsky.feed.defs#reasonRepost"}

    norm = feed._normalize_feed_item(item, "actor.bsky.social")

    assert norm["is_repost"] is True
    assert norm["id"] == "at://did:plc:a/app.bsky.feed.post/rk"
    assert norm["permalink"] == post_url("bob.bsky.social", item["post"]["uri"])


@pytest.mark.parametrize("count,expected", [(1, "IMAGE"), (2, "CAROUSEL")])
def test_normalize_record_with_media_images(count: int, expected: str):
    images = [{"fullsize": f"https://cdn/{i}.jpg"} for i in range(count)]
    item = _item(
        embed={
            "$type": "app.bsky.embed.recordWithMedia#view",
            "media": {"$type": "app.bsky.embed.images#view", "images": images},
        }
    )
    norm = feed._normalize_feed_item(item, "actor.bsky.social")
    assert norm["media_type"] == expected
    assert len(norm["media_urls"]) == count


def test_normalize_reply_exposes_parent_did_as_author_username():
    """X-compatible shape: a reader compares parent.author_username to the
    account identity, so a reply must carry the parent's DID there."""
    item = _item(
        record={
            "text": "a reply",
            "reply": {"parent": {"uri": "at://did:plc:parent/app.bsky.feed.post/z"}},
        }
    )
    norm = feed._normalize_feed_item(item, "actor.bsky.social")

    assert norm["is_reply"] is True
    assert norm["parent"]["author_username"] == "did:plc:parent"
    assert norm["in_reply_to_id"] == "at://did:plc:parent/app.bsky.feed.post/z"


def test_normalize_defaults_missing_counts_to_zero():
    norm = feed._normalize_feed_item(_item(), "actor.bsky.social")
    assert (norm["likes"], norm["replies"], norm["reposts"], norm["quotes"], norm["views"]) == (
        0,
        0,
        0,
        0,
        0,
    )
    assert norm["engagement_available"] is False


@pytest.mark.parametrize("bad", [True, -1, "1"])
def test_normalize_requires_nonnegative_integer_engagement_counts(bad):
    norm = feed._normalize_feed_item(
        _item(likeCount=bad, replyCount=0, repostCount=0, quoteCount=0),
        "actor.bsky.social",
    )
    assert norm["engagement_available"] is False


# ── fetch_bluesky_replies ──────────────────────────────────────────────────────


async def test_fetch_bluesky_replies_keeps_only_pure_replies_and_caps(monkeypatch):
    mixed = [
        {"id": "1", "is_reply": True, "is_repost": False},
        {"id": "2", "is_reply": False, "is_repost": False},  # original post — dropped
        {"id": "3", "is_reply": True, "is_repost": True},  # reposted reply — dropped
        {"id": "4", "is_reply": True, "is_repost": False},
        {"id": "5", "is_reply": True, "is_repost": False},
    ]

    async def _fake(actor, **kwargs):
        keep = kwargs["keep"]
        rows = [row for row in mixed if keep(row)][: kwargs["max_items"]]
        return feed.BlueskyFeedSnapshot(items=rows, status="complete", reached_end=True)

    monkeypatch.setattr(feed, "_get_author_feed_snapshot", _fake)

    out = await feed.fetch_bluesky_replies("actor.bsky.social", max_replies=2)

    assert [p["id"] for p in out] == ["1", "4"]  # #2/#3 filtered out, capped at 2


# ── _get_author_feed pagination ────────────────────────────────────────────────


async def test_get_author_feed_returns_partial_on_mid_pagination_error(mock_http):
    mock_http.get(APPVIEW).mock(
        side_effect=[
            httpx.Response(200, json={"feed": [_item(), _item()], "cursor": "c1"}),
            httpx.Response(500, text="boom"),
        ]
    )
    out = await feed._get_author_feed("actor.bsky.social", max_items=100)
    assert len(out) == 2  # page 1 kept; the 500 ends the walk without raising


async def test_snapshot_distinguishes_partial_from_successful_empty(mock_http):
    mock_http.get(APPVIEW).mock(
        side_effect=[
            httpx.Response(200, json={"feed": [_item()], "cursor": "c1"}),
            httpx.Response(503, text="later page failed"),
        ]
    )
    result = await feed._get_author_feed_snapshot("actor.bsky.social", max_items=100)
    assert result.status == "partial"
    assert len(result.items) == 1


async def test_reply_walk_stops_when_requested_replies_are_collected(mock_http):
    def reply_item(i):
        return _item(
            uri=f"at://did:plc:a/app.bsky.feed.post/{i}",
            record={
                "text": "reply",
                "createdAt": "2026-07-31T00:00:00Z",
                "reply": {"parent": {"uri": "at://did:plc:b/app.bsky.feed.post/p"}},
            },
            likeCount=0,
            replyCount=0,
            repostCount=0,
            quoteCount=0,
        )

    route = mock_http.get(APPVIEW).mock(
        side_effect=[
            httpx.Response(200, json={"feed": [reply_item(i) for i in range(100)], "cursor": "c1"}),
            httpx.Response(200, json={"feed": [reply_item(i) for i in range(100, 200)], "cursor": "c2"}),
        ]
    )
    result = await feed.fetch_bluesky_replies_snapshot(
        "actor.bsky.social", max_replies=200
    )
    assert len(result.items) == 200
    assert result.fetch_capped is True
    assert route.call_count == 2


async def test_get_author_feed_stops_after_one_page_when_cursor_absent(mock_http):
    route = mock_http.get(APPVIEW).mock(
        return_value=httpx.Response(200, json={"feed": [_item()]})  # no cursor
    )
    out = await feed._get_author_feed("actor.bsky.social", max_items=100)
    assert len(out) == 1
    assert route.call_count == 1
