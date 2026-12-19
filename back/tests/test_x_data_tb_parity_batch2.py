"""Threads and Bluesky parity, auditor batch 2.

* a Bluesky video post stores its poster on the video CDN and its playlist in
  ``video_urls`` (it showed "Media unavailable");
* MCP ``get_voice_profile``'s live style and the voice rebuild read the corpus
  the voice reads (``voice_corpus.archive_voice``);
* a row without a permalink gets an x.com link on X only (performance top and
  bottom, the MCP list item of a stub).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.models.x_import import XImportedPost
from app.services.x_data import content, pages_bluesky, performance, voice
from app.services.x_import_items import _item
from tests.factories import (
    make_bluesky_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)

DID = "did:plc:abhghmwwymksjs57dc4ykb2x"
CID = "bafkreihoid2eqvct7jgwjjw2lbcw3qbxu2eeg7n2duildjemnvwdi5yc64"
WATCH = f"https://video.bsky.app/watch/did%3Aplc%3Aabhghmwwymksjs57dc4ykb2x/{CID}"
POSTER = f"https://video.cdn.bsky.app/hls/{DID}/{CID}/thumbnail.jpg"


def _feed_item(embed: dict) -> dict:
    return {"post": {
        "uri": f"at://{DID}/app.bsky.feed.post/3mrq5pi6q3b2e",
        "author": {"did": DID, "handle": "me.bsky.social"},
        "record": {"text": "a clip", "createdAt": "2026-10-20T10:00:00Z"},
        "embed": embed,
        "likeCount": 1, "replyCount": 0, "repostCount": 0, "quoteCount": 0,
    }}


def test_a_video_post_stores_the_cdn_poster_and_the_playlist():
    video = {"$type": "app.bsky.embed.video#view", "cid": CID,
             "thumbnail": f"{WATCH}/thumbnail.jpg", "playlist": f"{WATCH}/playlist.m3u8"}
    item = pages_bluesky._item(_feed_item(video), "posts", "me.bsky.social")
    assert item["media_type"] == "VIDEO"
    assert item["media_urls"] == [POSTER]
    assert item["video_urls"] == [f"{WATCH}/playlist.m3u8"]

    # A quote with a video keeps it too: the video is the embed's media half.
    quote = {"$type": "app.bsky.embed.recordWithMedia#view", "record": {}, "media": video}
    item = pages_bluesky._item(_feed_item(quote), "posts", "me.bsky.social")
    assert (item["media_type"], item["media_urls"]) == ("VIDEO", [POSTER])

    image = {"$type": "app.bsky.embed.images#view",
             "images": [{"fullsize": "https://cdn.bsky.app/img/x.jpg"}]}
    item = pages_bluesky._item(_feed_item(image), "posts", "me.bsky.social")
    assert item["media_type"] == "IMAGE" and not item.get("video_urls")


def test_an_unknown_thumbnail_shape_is_kept_as_given():
    view = {"thumbnail": "https://elsewhere.test/t.jpg", "playlist": None}
    assert pages_bluesky.video_links(view) == (["https://elsewhere.test/t.jpg"], [])


def _video_archive_row(**changes):
    fields = dict(
        platform_post_id="at://did:plc:example/app.bsky.feed.post/clip",
        text="a clip", posted_at=None, permalink=None, media_type="VIDEO",
        media_urls=[f"{WATCH}/thumbnail.jpg"], video_urls=None,
        social_connection_id=None, views=0, likes=1, replies=0, reposts=0,
        quotes=0, is_quote_post=False, provisional=False,
        parent_post_id=None, parent_text=None, parent_posted_at=None,
        parent_author_username=None, parent_author_display_name=None,
        parent_author_avatar_url=None, is_nested=False, is_self_thread=False,
    )
    fields.update(changes)
    return SimpleNamespace(**fields)


def test_legacy_bluesky_video_is_playable_on_archive_read_without_mutating_row():
    row = _video_archive_row()
    expected_playlist = f"{WATCH}/playlist.m3u8"

    for item in (content.serialize_post(row), content.serialize_reply(row)):
        assert item["media_urls"] == [POSTER]
        assert item["video_urls"] == [expected_playlist]
    assert row.media_urls == [f"{WATCH}/thumbnail.jpg"]
    assert row.video_urls is None


def test_archive_video_normalization_leaves_new_and_other_media_unchanged():
    playlist = f"{WATCH}/playlist.m3u8"
    rows = (
        _video_archive_row(media_urls=[POSTER], video_urls=[playlist]),
        _video_archive_row(media_urls=["https://example.com/clip.mp4"]),
        _video_archive_row(media_type="IMAGE"),
        _video_archive_row(media_urls=[f"{WATCH}/thumbnail.jpg", POSTER]),
        _video_archive_row(media_urls=[None]),
    )
    for row in rows:
        item = content.serialize_post(row)
        assert item["media_urls"] == row.media_urls
        assert item["video_urls"] == (row.video_urls or [])


async def test_a_voice_rebuild_with_an_empty_archive_builds_nothing(db, monkeypatch):
    user = make_user(db)
    conn = make_threads_connection(db, user)

    async def never(*_a, **_k):
        raise AssertionError("no model call without archive posts")

    from app.services import connectors

    monkeypatch.setattr(connectors, "enrich_bio_best_effort", never)

    assert await voice.refresh_voice_if_due(db, conn, force=True) is False


def _period() -> performance.Period:
    now = datetime.now(timezone.utc)
    return performance.Period(now - timedelta(days=7), now, "UTC", ZoneInfo("UTC"))


def _row(db, conn, post_id):
    """A provider-landed row: a run id (a row without one is a placeholder)."""
    from app.models.x_import import XImportRun

    run = XImportRun(
        user_id=conn.user_id, social_connection_id=conn.id, kind="refresh", trigger="user",
        status="completed", credit_budget=0, requested_posts=0, requested_replies=0,
    )
    db.add(run)
    db.flush()
    db.add(XImportedPost(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=post_id,
        import_run_id=run.id, text="no link", permalink=None, likes=3,
        posted_at=datetime.now(timezone.utc) - timedelta(days=1),
    ))
    db.flush()


def test_a_ranked_row_without_a_link_gets_x_com_on_x_only(db):
    for make, expected in (
        (make_threads_connection, None),
        (make_x_connection, "https://x.com/i/web/status/17900000000000001"),
    ):
        user = make_user(db)
        conn = make(db, user)
        _row(db, conn, "17900000000000001")
        top, _bottom = performance._ranked(db, XImportedPost, conn.id, _period(), 5)
        assert top[0]["url"] == expected


def test_a_threads_stub_list_item_gets_no_x_com_link(db):
    user = make_user(db)
    conn = make_threads_connection(db, user)
    row = XImportedPost(
        user_id=user.id, social_connection_id=conn.id, platform_post_id="17900000000000001",
        text="legacy", permalink=None, provisional=False, import_run_id=None,
        media_type="TEXT", likes=0, replies=0, reposts=0, quotes=0, views=0,
        is_quote_post=False,
    )

    assert _item(row, content.serialize_post, platform="threads").get("permalink") is None
    assert _item(row, content.serialize_post, platform="x")["permalink"] == (
        "https://x.com/i/web/status/17900000000000001"
    )
