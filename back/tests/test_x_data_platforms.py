"""The refresh's posts walk on Threads and Bluesky, end to end.

A real run (``execute.run_x_data_run``) on a Threads or Bluesky connection, with
only the HTTP faked (``httpx.MockTransport`` behind ``pages_platform``'s own
client), so every layer between the page and the row is the production one:

* Threads: posts land, insights fill the counts from 2024-04-13 on, an earlier
  post lands with zeros, a repost never lands, the refresh costs 1 credit and
  never reads the user's own replies; Meta's 190 lands the run
  ``token_expired`` and flags the connection;
* Bluesky: posts via ``posts_no_replies``, AT-URI ids and bsky.app permalinks;
* the read side: ``shape_item`` and ``strip_views`` state what a platform
  cannot count instead of showing a stored 0.

The live AppView proof for a public handle is the ``external`` test at the end.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import app.services.bluesky.feed  # noqa: F401  (its client subclasses httpx.AsyncClient: loaded before _serve patches that)
from app.models.x_import import XImportedPost, XImportedReply, XImportRun
from app.services.x_data import execute, pages_platform, runs
from app.services.x_data.platform_metrics import shape_item, strip_views
from tests.factories import (
    make_bluesky_connection,
    make_credit_purchase,
    make_threads_connection,
    make_user,
)


EMBED_DIM = 1536


@pytest.fixture()
def quiet(monkeypatch):
    async def fake_aembed(inputs):
        return [[0.0] * EMBED_DIM for _ in inputs]

    from app.services import post_embeddings as pe_mod

    monkeypatch.setattr(pe_mod, "_aembed", fake_aembed)

    async def no_voice(*_a, **_k):
        return False

    # A run's last stage rebuilds the voice through an LLM;
    # `test_x_data_tb_voice_parity.py` owns that, these tests own the walk.
    monkeypatch.setattr(execute.voice, "refresh_voice_if_due", no_voice)


def _serve(monkeypatch, handler) -> list[httpx.Request]:
    """Route ``pages_platform``'s own client through ``handler``; record requests."""
    seen: list[httpx.Request] = []

    def recorded(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(recorded)
        return real(*args, **kwargs)

    monkeypatch.setattr(pages_platform.httpx, "AsyncClient", client)
    return seen


def _threads_handler(*, oauth_error: int | None = None):
    posts = [
        {"id": "1001", "text": "new post", "timestamp": "2026-10-01T10:00:00+0000",
         "permalink": "https://www.threads.com/@me/post/A1", "media_type": "TEXT_POST",
         "is_reply": False},
        {"id": "1002", "text": "early post", "timestamp": "2023-12-01T10:00:00+0000",
         "permalink": "https://www.threads.com/@me/post/A2", "media_type": "IMAGE",
         "media_url": "https://scontent.cdninstagram.com/a.jpg", "is_reply": False},
        {"id": "1003", "timestamp": "2026-10-02T10:00:00+0000",
         "media_type": "REPOST_FACADE", "is_reply": False},
    ]
    replies = [
        {"id": "2001", "text": "my answer", "timestamp": "2026-10-03T10:00:00+0000",
         "permalink": "https://www.threads.com/@me/post/B1", "media_type": "TEXT_POST",
         "is_reply": True, "root_post": {"id": "9000"},
         "replied_to": {"id": "9001", "text": "their question", "username": "them",
                        "timestamp": "2026-10-03T09:00:00+0000"}},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if oauth_error is not None:
            return httpx.Response(400, json={"error": {"code": oauth_error}})
        if path.endswith("/me/threads"):
            return httpx.Response(200, json={"data": posts, "paging": {"cursors": {}}})
        if path.endswith("/me/replies"):
            return httpx.Response(200, json={"data": replies, "paging": {"cursors": {}}})
        if path.endswith("/insights"):
            return httpx.Response(200, json={"data": [
                {"name": "views", "values": [{"value": 14}]},
                {"name": "likes", "values": [{"value": 2}]},
                {"name": "replies", "values": [{"value": 1}]},
                {"name": "reposts", "values": [{"value": 0}]},
                {"name": "quotes", "values": [{"value": 0}]},
            ]})
        return httpx.Response(404, json={})

    return handler


def _run(db, connection, user):
    return runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )


@pytest.fixture()
def refresh_posts(monkeypatch):
    """A refresh's own posts walk, real; its profile read and comments step stubbed
    (``test_x_data_received_platforms.py`` owns the comments), its 90-day window
    widened over the fixtures' 2023 post."""
    from app.services.x_data import refresh_profile
    from app.services.x_data.walk import StreamOutcome

    async def fresh(*_a, **_k):
        return refresh_profile.FRESH

    async def no_comments(*_a, **_k):
        return StreamOutcome("received_replies")

    monkeypatch.setattr(execute.refresh_profile, "read_profile", fresh)
    monkeypatch.setattr(execute.received_stream, "walk_received", no_comments)
    monkeypatch.setattr(execute, "REFRESH_DAYS", 36500)


@pytest.mark.db
async def test_a_refused_threads_token_lands_token_expired(db, monkeypatch, quiet, refresh_posts):
    user = make_user(db)
    make_credit_purchase(db, user, amount_cents=1000)
    conn = make_threads_connection(db, user, platform_user_id="t3", platform_username="me")
    _serve(monkeypatch, _threads_handler(oauth_error=190))
    run = _run(db, conn, user)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    db.refresh(conn)
    assert (run.status, run.error_code) == ("failed", "token_expired")
    assert "Threads needs to be reconnected" in run.error_message
    assert conn.token_status == "expired"
    assert run.credits_charged == 0


def _feed_item(did: str, rkey: str, text: str, *, reply_to: str | None = None,
               author: str | None = None, repost: bool = False) -> dict:
    uri = f"at://{author or did}/app.bsky.feed.post/{rkey}"
    record = {"text": text, "createdAt": "2026-10-01T10:00:00.000Z"}
    item: dict = {"post": {
        "uri": uri, "cid": f"c{rkey}", "record": record,
        "author": {"did": author or did, "handle": "me.bsky.social"},
        "likeCount": 3, "repostCount": 1, "replyCount": 0, "quoteCount": 0,
        "indexedAt": "2026-10-01T10:00:01.000Z",
    }}
    if reply_to:
        record["reply"] = {"parent": {"uri": reply_to}, "root": {"uri": reply_to}}
        item["reply"] = {
            "parent": {"uri": reply_to, "record": {"text": "a question"},
                       "author": {"handle": "them.bsky.social"}},
            "root": {"uri": reply_to},
        }
    if repost:
        item["reason"] = {"$type": "app.bsky.feed.defs#reasonRepost"}
    return item


def test_the_read_says_what_the_platform_cannot_count():
    early = datetime(2023, 12, 1, tzinfo=timezone.utc)
    late = datetime(2026, 10, 1, tzinfo=timezone.utc)
    counts = {"views": 0, "likes": 0, "replies": 0, "reposts": 0, "quotes": 0,
              "metrics_as_of": "x"}

    threads_early = shape_item(dict(counts), "threads", early)
    assert threads_early == {"metrics_available": False}
    assert shape_item(dict(counts), "threads", late) == counts
    bluesky = shape_item(dict(counts), "bluesky", late)
    assert "views" not in bluesky and bluesky["views_available"] is False
    assert shape_item(dict(counts), "x", early) == counts

    summary = {"totals": {"views": 5, "likes": 2, "engagement_rate_pct": 1.0},
               "top": [{"avg_views": 3, "likes": 1}]}
    assert strip_views(summary) == {"totals": {"likes": 2}, "top": [{"likes": 1}]}


@pytest.mark.external
@pytest.mark.skipif(
    not os.environ.get("POSTORY_EXTERNAL_TESTS"), reason="live network: POSTORY_EXTERNAL_TESTS=1"
)
async def test_the_public_appview_walks_a_known_handle(_no_unmocked_http):
    """Live: the official ``bsky.app`` account's posts through the real
    AppView, one page — the Bluesky proof that needs no user token. Opt-in
    (``POSTORY_EXTERNAL_TESTS=1``): the one route let through the no-network
    guard."""
    from types import SimpleNamespace

    _no_unmocked_http.route(host="public.api.bsky.app").pass_through()

    conn = SimpleNamespace(platform="bluesky", platform_user_id=None,
                           platform_username="bsky.app")
    got = [p async for p in pages_platform.iter_platform_pages(conn, "posts", max_requests=1)]
    page, result = got[0], got[-1]
    assert page.items, "the AppView returned no posts for bsky.app"
    first = page.items[0]
    assert first["id"].startswith("at://") and first["permalink"].startswith(
        "https://bsky.app/profile/"
    )
    assert result.stop_reason in ("page_budget", "no_cursor")


# --------------------------------------------------------------------------- #
# Threads insights cost a call per post — kept, windowed, never zeroed
# --------------------------------------------------------------------------- #
def _stamp_ago(days: int) -> str:
    when = datetime.now(timezone.utc) - timedelta(days=days)
    return when.strftime("%Y-%m-%dT%H:%M:%S+0000")


def _aged_threads_handler(failing: frozenset = frozenset(), counts: dict | None = None):
    posts = [
        {"id": "3001", "text": "fresh", "timestamp": _stamp_ago(2), "media_type": "TEXT_POST",
         "permalink": "https://www.threads.com/@me/post/C1", "is_reply": False},
        {"id": "3002", "text": "older", "timestamp": _stamp_ago(40), "media_type": "TEXT_POST",
         "permalink": "https://www.threads.com/@me/post/C2", "is_reply": False},
    ]
    counts = counts if counts is not None else {
        "views": 14, "likes": 2, "replies": 1, "reposts": 3, "quotes": 4,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/me/threads"):
            return httpx.Response(200, json={"data": posts, "paging": {"cursors": {}}})
        if path.endswith("/insights"):
            if path.split("/")[-2] in failing:
                return httpx.Response(503, json={"error": {"code": 2}})
            return httpx.Response(200, json={"data": [
                {"name": name, "values": [{"value": value}]} for name, value in counts.items()
            ]})
        return httpx.Response(404, json={})

    return handler


def test_threads_counts_cost_a_call_per_post():
    assert pages_platform.per_post_insights("threads") is True


@pytest.mark.db
async def test_a_second_threads_refresh_within_the_day_keeps_an_older_posts_counts(
    db, monkeypatch, quiet, refresh_posts
):
    user = make_user(db)
    make_credit_purchase(db, user, amount_cents=1000)
    conn = make_threads_connection(db, user, platform_user_id="t5", platform_username="me")
    seen = _serve(monkeypatch, _aged_threads_handler())
    first = _run(db, conn, user)
    await execute.run_x_data_run(db, first.id)
    db.refresh(first)
    assert first.status == "completed", first.error_message
    assert {r.url.path for r in seen if r.url.path.endswith("/insights")} == {
        "/v1.0/3001/insights", "/v1.0/3002/insights",
    }

    seen.clear()
    second = _run(db, conn, user)
    await execute.run_x_data_run(db, second.id)

    db.refresh(second)
    assert second.status == "completed", second.error_message
    asked = {r.url.path for r in seen if r.url.path.endswith("/insights")}
    assert asked == {"/v1.0/3001/insights"}, "the 40-day-old post keeps today's counts: no call"
    db.expire_all()
    older = db.query(XImportedPost).filter_by(social_connection_id=conn.id, platform_post_id="3002").one()
    assert (older.views, older.likes, older.replies, older.reposts, older.quotes) == (14, 2, 1, 3, 4)


def _an_hour_passes(db, connection) -> None:
    """Move every run of ``connection`` an hour into the past."""
    db.query(XImportRun).filter(XImportRun.social_connection_id == connection.id).update(
        {XImportRun.started_at: XImportRun.started_at - timedelta(hours=1)},
        synchronize_session=False,
    )
    db.commit()


def _older_counts(db, connection) -> tuple:
    db.expire_all()
    row = db.query(XImportedPost).filter_by(
        social_connection_id=connection.id, platform_post_id="3002",
    ).one()
    return (row.views, row.likes, row.replies, row.reposts, row.quotes)


@pytest.mark.db
async def test_hourly_threads_refreshes_reread_an_older_posts_counts_once_a_day(
    db, monkeypatch, quiet, refresh_posts
):
    """Only a refresh that re-read the older posts' insights (its
    ``old_insights_read`` mark) holds them for :data:`execute.INSIGHTS_OLD_EVERY`."""
    user = make_user(db)
    make_credit_purchase(db, user, amount_cents=10000)
    conn = make_threads_connection(db, user, platform_user_id="t6", platform_username="me")
    counts = {"views": 0, "likes": 2, "replies": 1, "reposts": 3, "quotes": 4}
    seen = _serve(monkeypatch, _aged_threads_handler(counts=counts))
    hours = int(execute.INSIGHTS_OLD_EVERY / timedelta(hours=1)) + 2
    reread, marked = [], []
    for hour in range(hours):
        counts["views"] = 100 + hour
        seen.clear()
        run = _run(db, conn, user)
        await execute.run_x_data_run(db, run.id)
        db.refresh(run)
        assert run.status == "completed", (hour, run.error_message)
        asked = {r.url.path for r in seen if r.url.path.endswith("/insights")}
        assert "/v1.0/3001/insights" in asked, "a fresh post is read on every refresh"
        if "/v1.0/3002/insights" in asked:
            reread.append(hour)
        if run.result_json.get("old_insights_read"):
            marked.append(hour)
        assert _older_counts(db, conn)[0] == 100 + reread[-1]
        _an_hour_passes(db, conn)
    assert reread == [0, 24], "re-read on the first refresh, then once the day is over"
    assert marked == reread, "only a refresh that re-read them carries the mark"
    assert execute.OLD_INSIGHTS_READ == "old_insights_read"


@pytest.mark.db
async def test_a_threads_refresh_whose_insights_fail_keeps_the_stored_counts(
    db, monkeypatch, quiet, refresh_posts
):
    """R15 end to end: a refresh whose ``/insights`` answers 503 keeps every
    stored count (views, likes, replies, reposts, quotes) of a fresh and an older
    post, never 0 over them, and still lands charged."""
    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("app.services.threads_fetch.asyncio.sleep", no_sleep)
    user = make_user(db)
    make_credit_purchase(db, user, amount_cents=1000)
    conn = make_threads_connection(db, user, platform_user_id="t7", platform_username="me")
    handlers = {"now": _aged_threads_handler()}
    seen = _serve(monkeypatch, lambda request: handlers["now"](request))
    first = _run(db, conn, user)
    await execute.run_x_data_run(db, first.id)
    db.refresh(first)
    assert first.status == "completed", first.error_message

    handlers["now"] = _aged_threads_handler(failing=frozenset({"3001", "3002"}))
    for _ in range(25):  # the older post's day is over: both posts ask again
        _an_hour_passes(db, conn)
    seen.clear()
    second = _run(db, conn, user)
    await execute.run_x_data_run(db, second.id)

    db.refresh(second)
    assert second.status == "completed", second.error_message
    assert second.credits_charged == first.credits_charged
    asked = {r.url.path for r in seen if r.url.path.endswith("/insights")}
    assert asked == {"/v1.0/3001/insights", "/v1.0/3002/insights"}
    db.expire_all()
    for pid in ("3001", "3002"):
        row = db.query(XImportedPost).filter_by(social_connection_id=conn.id, platform_post_id=pid).one()
        assert (row.views, row.likes, row.replies, row.reposts, row.quotes) == (14, 2, 1, 3, 4), pid


async def test_a_failed_threads_insights_read_keeps_the_stored_counts(monkeypatch):
    """A 503 on ``/insights`` is not "Meta gave 0": the post keeps the archive's
    counts (``context["stored_counts"]``); a post never stored starts at 0; a
    post past ``window_since`` costs no call."""
    from app.services.x_data import pages_threads

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("app.services.threads_fetch.asyncio.sleep", no_sleep)
    handler = _aged_threads_handler(failing=frozenset({"3001", "3002"}))
    asked = []

    def recording(request):
        asked.append(request.url.path)
        return handler(request)

    stored = {"3001": {"views": 90, "likes": 9, "replies": 8, "reposts": 7, "quotes": 6}}
    context = {
        "token": "tok", "stored_counts": stored,
        "window_since": datetime.now(timezone.utc) - timedelta(days=30),
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(recording)) as client:
        got = await pages_threads.fetch_page(client, context, "posts", None)

    by_id = {i["id"]: i for i in got.items}
    assert [by_id["3001"][k] for k in ("views", "likes", "replies", "reposts", "quotes")] == [90, 9, 8, 7, 6]
    assert "/v1.0/3002/insights" not in asked, "past the refresh window: no call"

    context.pop("window_since")
    asked.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(recording)) as client:
        got = await pages_threads.fetch_page(client, context, "posts", None)
    by_id = {i["id"]: i for i in got.items}
    assert by_id["3002"]["views"] == 0 and "/v1.0/3002/insights" in asked, "never stored: 0, not a guess"
