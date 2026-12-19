"""Threads and Bluesky voice and media parity with X.

* the voice readers (counts, recent samples, language sample, the
  historical-posts tool) read the archive for a Threads or Bluesky account;
* ``voice_ready`` is the post count the chat gates on — no vectors needed;
* a Threads row's expiring media links are rewritten from a fresh answer,
  hidden from readers once dead, and re-read on demand;
* a provider row without a permalink never gets an x.com link off-X.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.models.x_import import XImportedPost
from app.services.voice_corpus import archive_voice, voice_corpus_counts
from app.services.x_data import content, ingest, read
from app.services.x_data import threads_media
from tests.factories import make_bluesky_connection, make_threads_connection, make_user

EMBED_DIM = 1536
VEC = [1.0] + [0.0] * (EMBED_DIM - 1)


@pytest.fixture()
def embed(monkeypatch):
    async def fake_aembed(inputs):
        return [VEC for _ in inputs]

    from app.services import post_embeddings as pe_mod

    monkeypatch.setattr(pe_mod, "_aembed", fake_aembed)


def _archive(db, conn, n, prefix="a"):
    for i in range(n):
        db.add(XImportedPost(
            user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=f"{prefix}{i}",
            text=f"archived post {i}",
            posted_at=datetime(2026, 10, 1, tzinfo=timezone.utc) + timedelta(minutes=i),
            permalink=f"https://www.threads.com/@me/post/{prefix}{i}",
        ))
    db.flush()


def _oe(delta: timedelta) -> str:
    stamp = int((datetime.now(timezone.utc) + delta).timestamp())
    return f"https://scontent.cdninstagram.com/v/a.jpg?stp=x&oe={stamp:X}&_nc_sid=1"


# --------------------------------------------------------------------------- #
# Voice readers
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_ten_archive_posts_without_vectors_are_voice_ready(db):
    user = make_user(db)
    conn = make_threads_connection(db, user)
    for i in range(10):
        db.add(XImportedPost(
            user_id=user.id, social_connection_id=conn.id, platform_post_id=f"n{i}",
            text=f"plain post {i}",
        ))
    db.add(XImportedPost(user_id=user.id, social_connection_id=conn.id,
                         platform_post_id="empty", text=""))
    db.flush()

    assert voice_corpus_counts(db, conn) == (10, 0)
    assert read.summary(db, conn, actor=user)["voice_ready"] is True


@pytest.mark.db
async def test_an_imported_bluesky_account_reads_the_archive_everywhere(db, embed):
    user = make_user(db)
    conn = make_bluesky_connection(db, user)
    _archive(db, conn, 11)

    assert archive_voice(db, conn.id, "bluesky") is True
    assert voice_corpus_counts(db, conn) == (11, 0)
    assert read.summary(db, conn, actor=user)["voice_ready"] is True

    from app.agents.tools.historical_posts_tools import _fetch_recent_or_by_date

    got = _fetch_recent_or_by_date(str(user.id), str(conn.id), "recent", 5, None, None)
    assert got["count"] == 5 and got["posts"][0]["post_text"] == "archived post 10"
    assert got["total_available"] == 11 and got["platform"] == "bluesky"

    from app.agents.shared.creator_profile import recent_post_samples

    assert recent_post_samples({"social_connection_id": str(conn.id)}, limit=2) == [
        "archived post 10", "archived post 9",
    ]


@pytest.mark.db
def test_voice_ready_is_false_below_ten_like_the_chat_gate(db):
    user = make_user(db)
    conn = make_threads_connection(db, user)
    _archive(db, conn, 9)
    assert read.summary(db, conn, actor=user)["voice_ready"] is False


# --------------------------------------------------------------------------- #
# Threads media links
# --------------------------------------------------------------------------- #
def test_expiry_is_read_off_the_oe_parameter_and_x_links_never_expire():
    assert threads_media.is_expired(_oe(-timedelta(hours=1)))
    assert not threads_media.is_expired(_oe(timedelta(days=3)))
    assert threads_media.is_expired(_oe(timedelta(hours=2)), margin=threads_media.REFRESH_MARGIN)
    assert threads_media.expires_at("https://pbs.twimg.com/media/a.jpg") is None
    assert threads_media.expires_at("https://cdn.bsky.app/img/x.jpg@jpeg") is None


def test_readers_drop_a_dead_link_and_ask_for_a_refresh(monkeypatch):
    asked = []
    monkeypatch.setattr(threads_media, "request_refresh", asked.append)
    dead, live = _oe(-timedelta(hours=1)), _oe(timedelta(days=3))

    assert threads_media.live_urls([dead, live], "conn-1") == [live]
    assert asked == ["conn-1"]
    assert threads_media.live_urls(["https://pbs.twimg.com/media/a.jpg"], "conn-2") == [
        "https://pbs.twimg.com/media/a.jpg"
    ]
    assert asked == ["conn-1"], "a permanent link never asks"


@pytest.mark.db
async def test_an_import_rewrites_a_stored_threads_rows_media(db, monkeypatch, embed):
    monkeypatch.setattr(threads_media, "request_refresh", lambda _cid: None)
    user = make_user(db)
    conn = make_threads_connection(db, user, platform_username="me")
    dead, fresh = _oe(-timedelta(hours=1)), _oe(timedelta(days=5))
    item = {"id": "777", "text": "pic", "timestamp": "2026-10-01T10:00:00+00:00",
            "permalink": "https://www.threads.com/@me/post/P", "media_type": "IMAGE",
            "media_urls": [dead], "video_urls": []}
    await ingest.ingest_items(db, conn, stream="posts", items=[item])
    row = db.query(XImportedPost).filter_by(social_connection_id=conn.id).one()
    assert content.serialize_post(row)["media_urls"] == [], "a dead link is never served"

    await ingest.ingest_items(db, conn, stream="posts", items=[{**item, "media_urls": [fresh]}])
    db.refresh(row)
    assert row.media_urls == [fresh]
    assert content.serialize_post(row)["media_urls"] == [fresh]


@pytest.mark.db
@pytest.mark.parametrize("platform", ["instagram", "facebook"])
async def test_a_meta_refresh_rewrites_a_stored_rows_dying_media(db, monkeypatch, embed, platform):
    """Instagram and Facebook links are oe=-signed too: a refresh writes the fresh ones."""
    from tests.factories import make_connection

    monkeypatch.setattr(threads_media, "request_refresh", lambda _cid: None)
    user = make_user(db)
    conn = make_connection(db, user, platform=platform, platform_username="me")
    dead, fresh = _oe(-timedelta(hours=1)), _oe(timedelta(days=4))
    item = {"id": "778", "text": "pic", "timestamp": "2026-10-01T10:00:00+00:00",
            "permalink": "https://example.com/p/778", "media_type": "IMAGE",
            "media_urls": [dead], "video_urls": []}
    await ingest.ingest_items(db, conn, stream="posts", items=[item])
    await ingest.ingest_items(db, conn, stream="posts", items=[{**item, "media_urls": [fresh]}])
    row = db.query(XImportedPost).filter_by(social_connection_id=conn.id).one()
    db.refresh(row)
    assert row.media_urls == [fresh]


@pytest.mark.db
def test_refresh_media_re_reads_each_stale_row_from_threads(db, monkeypatch):
    user = make_user(db)
    conn = make_threads_connection(db, user)
    dead, fresh = _oe(-timedelta(hours=1)), _oe(timedelta(days=5))
    db.add(XImportedPost(user_id=user.id, social_connection_id=conn.id, platform_post_id="900",
                         text="old pic", media_type="IMAGE", media_urls=[dead],
                         permalink="https://www.threads.com/@me/post/Q"))
    db.add(XImportedPost(user_id=user.id, social_connection_id=conn.id, platform_post_id="901",
                         text="ok pic", media_type="IMAGE", media_urls=[fresh],
                         permalink="https://www.threads.com/@me/post/R"))
    db.flush()
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json={"id": "900", "media_type": "IMAGE", "media_url": fresh})

    real = httpx.Client
    monkeypatch.setattr(threads_media.httpx, "Client",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))

    assert threads_media.refresh_media(db, conn) == 1
    assert asked == ["/v1.0/900"], "only the stale row is re-read"
    row = db.query(XImportedPost).filter_by(social_connection_id=conn.id,
                                            platform_post_id="900").one()
    assert row.media_urls == [fresh]


@pytest.mark.db
@pytest.mark.parametrize("platform, answer", [
    ("instagram", lambda image, video: {"media_type": "VIDEO", "thumbnail_url": image, "media_url": video}),
    ("facebook", lambda image, video: {"attachments": {"data": [
        {"media_type": "video", "media": {"image": {"src": image}, "source": video}}]}}),
])
def test_refresh_media_re_reads_instagram_and_facebook_too(db, monkeypatch, platform, answer):
    user = make_user(db)
    conn = make_threads_connection(db, user)
    conn.platform = platform
    dead, image = _oe(-timedelta(hours=1)), _oe(timedelta(days=5))
    video = image.replace(image.split("/")[2], "video.xx.fbcdn.net")
    db.add(XImportedPost(user_id=user.id, social_connection_id=conn.id, platform_post_id="77_900",
                         text="reel", media_type="VIDEO", media_urls=[dead]))
    db.flush()
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json=answer(image, video))

    real = httpx.Client
    monkeypatch.setattr(threads_media.httpx, "Client",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))

    assert threads_media.refresh_media(db, conn) == 1
    assert len(asked) == 1 and asked[0].endswith("/77_900")
    row = db.query(XImportedPost).filter_by(social_connection_id=conn.id).one()
    assert row.media_urls == [image] and row.video_urls == [video]


# --------------------------------------------------------------------------- #
# Permalink fallback
# --------------------------------------------------------------------------- #
def test_a_threads_row_without_a_permalink_never_gets_an_x_link():
    from types import SimpleNamespace

    item = {"id": "17900000000000001", "text": "hi", "timestamp": None, "permalink": None,
            "media_type": "TEXT", "media_urls": [], "video_urls": []}
    threads = SimpleNamespace(platform="threads", platform_username="me")
    x = SimpleNamespace(platform="x", platform_username="me")
    assert ingest._rows_for("posts", [item], threads)[0]["permalink"] == (
        "https://www.threads.com/@me"
    )
    assert ingest._rows_for("posts", [item], x)[0]["permalink"] == (
        "https://x.com/i/web/status/17900000000000001"
    )
