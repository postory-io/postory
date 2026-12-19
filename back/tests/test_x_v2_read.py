"""X read through the official API v2 with the account's own token (the open edition's X reader).

The parser (``x_v2_tweets``) and the timeline page fetcher (``x_data/pages_x`` on the
``pages_platform`` seam) are the same in both editions; the walker, the mentions hint and
the read wall's Redis state are the open edition's own (the cloud replaces those modules).
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app import edition
from app.services import x_connector_read as read
from app.services.x_data.page_types import Page, WalkResult
from app.services.x_data.pages_platform import iter_platform_pages
from app.services.x_v2_tweets import Includes, own_posts, own_replies, tweet_to_dict
from tests.factories import make_user, make_x_connection

ME = "111222333"
API = "https://api.x.com/2"
open_only = pytest.mark.skipif(edition.CLOUD, reason="the cloud reads X through its own provider")

_ME_USER = {
    "id": ME, "username": "me_user", "name": "Me",
    "profile_image_url": "https://pbs.twimg.com/profile_images/1/a_normal.jpg",
    "description": "bio", "verified_type": "none", "pinned_tweet_id": "150",
    "public_metrics": {"followers_count": 12, "following_count": 3, "tweet_count": 40},
}
_OTHER = {"id": "999", "username": "someone", "name": "Some One"}


def _post(tweet_id: str, text: str = "a post", **kw) -> dict:
    tweet = {
        "id": tweet_id, "text": text, "author_id": ME, "created_at": "2026-12-01T10:00:00.000Z",
        "conversation_id": tweet_id,
        "public_metrics": {"like_count": 4, "retweet_count": 2, "reply_count": 1,
                           "quote_count": 0, "impression_count": 321},
    }
    tweet.update(kw)
    return tweet


def _page(data: list[dict], *, next_token: str | None = None, **includes) -> dict:
    includes.setdefault("users", [_ME_USER, _OTHER])
    meta = {"result_count": len(data)}
    if next_token:
        meta["next_token"] = next_token
    return {"data": data, "includes": includes, "meta": meta}


# ---- the parser ----------------------------------------------------------- #
def test_a_long_post_with_photos_becomes_the_tweet_dict():
    tweet = _post(
        "200", text="short… https://t.co/media",
        note_tweet={"text": "the whole long text https://t.co/media"},
        attachments={"media_keys": ["3_1", "3_2"]},
        entities={"urls": [{"url": "https://t.co/media", "media_key": "3_1",
                            "expanded_url": "https://x.com/me_user/status/200/photo/1"}]},
    )
    payload = _page([tweet], media=[
        {"media_key": "3_1", "type": "photo", "url": "https://pbs.twimg.com/media/a.jpg"},
        {"media_key": "3_2", "type": "photo", "url": "https://pbs.twimg.com/media/b.jpg"},
    ])
    [row] = own_posts(payload, ME)
    assert row["id"] == "200" and row["text"] == "the whole long text"
    assert (row["likes"], row["reposts"], row["replies"], row["quotes"]) == (4, 2, 1, 0)
    assert row["views"] == 321 and row["views_available"] is True
    assert row["media_type"] == "CAROUSEL"
    assert row["media_urls"] == ["https://pbs.twimg.com/media/a.jpg", "https://pbs.twimg.com/media/b.jpg"]
    assert row["timestamp"].startswith("2026-12-01T10:00:00")
    assert row["permalink"] == "https://x.com/i/web/status/200"
    assert row["author_username"] == "me_user" and row["author_id"] == ME
    assert row["author_avatar_url"].endswith("a_400x400.jpg")
    assert row["author_profile"] == {
        "screen_name": "me_user", "name": "Me",
        "avatar_url": "https://pbs.twimg.com/profile_images/1/a_400x400.jpg",
        "description": "bio", "followers_count": 12, "friends_count": 3,
        "statuses_count": 40, "verified_type": None,
    }
    assert row["is_repost"] is False and row["is_quote_post"] is False


def test_a_video_keeps_its_poster_and_its_best_mp4():
    tweet = _post("201", attachments={"media_keys": ["7_1"]})
    payload = _page([tweet], media=[{
        "media_key": "7_1", "type": "video", "preview_image_url": "https://pbs.twimg.com/poster.jpg",
        "variants": [
            {"content_type": "application/x-mpegURL", "url": "https://video.twimg.com/a.m3u8"},
            {"content_type": "video/mp4", "bit_rate": 256000, "url": "https://video.twimg.com/low.mp4"},
            {"content_type": "video/mp4", "bit_rate": 2176000, "url": "https://video.twimg.com/high.mp4"},
        ],
    }])
    row = tweet_to_dict(tweet, Includes(payload))
    assert row["media_type"] == "VIDEO"
    assert row["media_urls"] == ["https://pbs.twimg.com/poster.jpg"]
    assert row["video_urls"] and row["video_urls"][0].endswith(".mp4")


def test_the_posts_stream_keeps_originals_only():
    payload = _page([
        _post("300"),
        _post("299", referenced_tweets=[{"type": "replied_to", "id": "298"}]),  # a thread part
        _post("297", referenced_tweets=[{"type": "retweeted", "id": "50"}]),
        _post("296", author_id="999"),
    ], tweets=[_post("50", text="their post", author_id="999")])
    assert [row["id"] for row in own_posts(payload, ME)] == ["300"]
    with_reposts = own_posts(payload, ME, include_retweets=True)
    repost = next(row for row in with_reposts if row["id"] == "297")
    assert repost["is_repost"] is True and repost["text"] == "their post"
    assert repost["author_username"] == "someone"


def test_a_reply_carries_its_parent_and_conversation():
    reply = _post("400", text="@someone thanks", conversation_id="390", in_reply_to_user_id="999",
                  referenced_tweets=[{"type": "replied_to", "id": "390"}])
    orphan = _post("401", text="@someone hi", conversation_id="380", in_reply_to_user_id="999",
                   referenced_tweets=[{"type": "replied_to", "id": "380"}])
    payload = _page([reply, orphan], tweets=[_post("390", text="their question", author_id="999")])
    rows = {row["id"]: row for row in own_replies(payload, ME)}
    assert rows["400"]["is_reply"] is True and rows["400"]["in_reply_to_id"] == "390"
    assert rows["400"]["conversation_id"] == "390"
    assert rows["400"]["parent"]["text"] == "their question"
    assert rows["400"]["parent"]["author_username"] == "someone"
    assert rows["401"]["parent"] == {"author_username": "someone", "id": "380"}


# ---- the timeline page walk ----------------------------------------------- #
async def _walk(connection, stream="posts", **kw) -> list:
    return [item async for item in iter_platform_pages(
        connection, stream, extra_context={"token": "user-token"}, **kw,
    )]


def _x_connection(db, **kw):
    return make_x_connection(db, make_user(db), platform_user_id=ME, platform_username="me_user", **kw)


async def test_the_walk_follows_next_token_to_the_end_of_the_feed(db, mock_http):
    route = mock_http.get(f"{API}/users/{ME}/tweets").mock(side_effect=[
        httpx.Response(200, json=_page([_post("300"), _post("299")], next_token="p2")),
        httpx.Response(200, json=_page([_post("250")])),
    ])
    events = await _walk(_x_connection(db), page_size=30)
    pages = [e for e in events if isinstance(e, Page)]
    assert [sorted(p.ids) for p in pages] == [["299", "300"], ["250"]]
    assert pages[0].pinned_id == "150" and pages[0].provider is None
    assert events[-1] == WalkResult(pages=2, next_cursor="END", items=3, stop_reason="no_cursor")
    first, second = (parse_qs(urlparse(str(c.request.url)).query) for c in route.calls)
    assert first["max_results"] == ["30"] and first["exclude"] == ["replies,retweets"]
    assert "pagination_token" not in first and second["pagination_token"] == ["p2"]
    assert route.calls[0].request.headers["Authorization"] == "Bearer user-token"


async def test_a_429_stops_the_walk_and_holds_the_wall_until_x_resets(db, mock_http, monkeypatch):
    noted = []
    monkeypatch.setattr(read.x_read_capacity, "note_rate_limited", noted.append)
    mock_http.get(f"{API}/users/{ME}/tweets").mock(side_effect=[
        httpx.Response(200, json=_page([_post("300")], next_token="p2")),
        httpx.Response(429, headers={"x-rate-limit-reset": "1999999999"}, json={"title": "Too Many Requests"}),
    ])
    events = await _walk(_x_connection(db), stream="replies")
    assert events[-1].status == "partial" and events[-1].stop_reason == "http_429"
    assert noted == [1999999999]


async def test_a_refused_token_fails_the_walk_on_its_first_page(db, mock_http):
    mock_http.get(f"{API}/users/{ME}/tweets").respond(401, json={"title": "Unauthorized"})
    events = await _walk(_x_connection(db))
    assert events == [WalkResult(status="failed", stop_reason=read.TOKEN_EXPIRED)]


async def test_an_account_x_does_not_show_is_user_unavailable(db, mock_http):
    mock_http.get(f"{API}/users/{ME}/tweets").respond(200, json={"errors": [{
        "type": "https://api.twitter.com/2/problems/resource-not-found", "detail": "Could not find user"}]})
    events = await _walk(_x_connection(db))
    assert events[-1].status == "failed" and events[-1].stop_reason == read.USER_UNAVAILABLE


# ---- the open edition's walker, mentions and wall -------------------------- #
@open_only
async def test_a_401_marks_the_connection_for_reconnect(db, mock_http):
    from app.services.x_data import pages

    connection = _x_connection(db)
    mock_http.get(f"{API}/users/{ME}/tweets").respond(401, json={"title": "Unauthorized"})
    events = [e async for e in pages.iter_timeline_pages("posts", ME, connection=connection)]
    assert events[-1].stop_reason == read.TOKEN_EXPIRED
    db.refresh(connection)
    assert connection.token_status == "expired"
    # A dead grant makes no call at all the next time.
    again = [e async for e in pages.iter_timeline_pages("posts", ME, connection=connection)]
    assert again == [WalkResult(status="failed", stop_reason=read.TOKEN_EXPIRED)]
    assert len(mock_http.calls) == 1


@open_only
async def test_mentions_give_other_peoples_replies_to_the_user(db, mock_http):
    from app.services.x_data import received_fetch, received_parse

    connection = _x_connection(db)
    route = mock_http.get(f"{API}/users/{ME}/mentions").respond(200, json=_page([
        _post("510", author_id="999", conversation_id="500", in_reply_to_user_id=ME,
              referenced_tweets=[{"type": "replied_to", "id": "500"}]),
        _post("511", author_id="999", text="@me_user look"),  # a mention, not a reply
        _post("512", conversation_id="500", in_reply_to_user_id=ME,
              referenced_tweets=[{"type": "replied_to", "id": "510"}]),  # mine
    ]))
    async with httpx.AsyncClient() as client:
        payload, stop = await received_fetch.fetch_search_page(
            client, "me_user", since_id=400, connection=connection,
        )
    assert stop is None
    assert parse_qs(urlparse(str(route.calls[0].request.url)).query)["since_id"] == ["400"]
    page = received_parse.parse_search_page(payload, ME)
    assert [(h.id, h.parent_id, h.conversation_id) for h in page.hits] == [("510", "500", "500")]
    assert page.max_id == 512


@open_only
def test_the_wall_refuses_until_xs_window_resets(monkeypatch):
    import time

    from app.services import x_read_capacity
    from app.services.guest_guard_core import AtCapacity

    store: dict = {}

    class _Redis:
        def set(self, key, value, ex=None):
            store[key] = value

        def get(self, key):
            return store.get(key)

    monkeypatch.setattr(x_read_capacity, "get_redis", lambda: _Redis())
    x_read_capacity.ensure_available()
    x_read_capacity.note_rate_limited(int(time.time()) + 120)
    with pytest.raises(AtCapacity):
        x_read_capacity.ensure_available()
    store[x_read_capacity._KEY] = str(int(time.time()) - 1)
    x_read_capacity.ensure_available()
