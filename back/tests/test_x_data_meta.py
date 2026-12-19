"""Instagram and Facebook Page connections in the one channel refresh.

A real run (``execute.run_x_data_run``) on an Instagram or a Facebook Page
connection with only Meta's Graph faked (``httpx.MockTransport`` behind every
client), so every layer between the response and the row is the production one:

* Instagram (through a Page, and through Instagram Login on its own host): the
  feed's posts land with likes and comment counts, ``views``/``shares`` from
  insights (a metric the media refuses with code 100 is skipped, never failing
  the run), the profile's followers / following / posts, the comments under the
  week's posts (the user's own answer marks its comment answered, a hidden one
  is not stored); 1 credit;
* Facebook Page: ``published_posts`` with reactions, comments, shares and the
  ``post_media_view`` insight in one call, the Page's follower count, its
  comments flattened with ``parent``;
* a 190 lands the run ``token_expired``, marks the row ``revoked`` and charges 0;
* the price: a connect-time refresh is free, a second refresh within the hour is
  the cached one at 0, and the Meta connect paths schedule the free refresh.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.models.x_import import XImportedPost
from app.models.x_received_reply import XReceivedReply
from app.services.x_data import execute, pages_facebook, received_meta, refresh, runs
from tests.factories import make_connection, make_credit_purchase, make_user

pytestmark = pytest.mark.db

_REAL_CLIENT = httpx.AsyncClient
_WHEN = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=1)
IG_ID, PAGE_ID = "17841400000000001", "100000000000001"
FB = "https://graph.facebook.com/v25.0"
IG_HOST = "https://graph.instagram.com/v25.0"


@pytest.fixture(autouse=True)
def _no_voice(monkeypatch):
    """A run's last stage rebuilds the writing profile through an LLM; not this file's."""

    async def no_voice(*_a, **_k):
        return False

    monkeypatch.setattr(execute.voice, "refresh_voice_if_due", no_voice)


def _serve(monkeypatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(recording)
        return _REAL_CLIENT(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return seen


def _stamp(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%S+0000")


def _owner(db):
    user = make_user(db, is_app_reviewer=True)
    make_credit_purchase(db, user, amount_cents=1000)
    return user


def _instagram(db, user, variant="facebook_login"):
    meta = {"auth_variant": variant}
    if variant == "facebook_login":
        meta["page_id"] = PAGE_ID
    scope = "instagram_manage_comments" if variant == "facebook_login" else "instagram_business_manage_comments"
    return make_connection(
        db, user, platform="instagram", platform_user_id=IG_ID, platform_username="me",
        platform_auth_meta=json.dumps(meta), auth_version="oauth2", granted_scopes=scope,
        token_expires_at=None, followers_count=None, following_count=None, tweet_count=None,
    )


def _page(db, user):
    return make_connection(
        db, user, platform="facebook", platform_user_id=PAGE_ID, platform_username=None,
        platform_auth_meta=json.dumps({"page_id": PAGE_ID}), auth_version="oauth2",
        granted_scopes="pages_read_engagement pages_manage_engagement", token_expires_at=None,
        followers_count=None,
    )


def _run(db, conn, user, trigger="user"):
    return runs.create_run(db, connection=conn, actor=user, kind="refresh", trigger=trigger, enqueue=False)


def _graph_error(code: int, status: int = 400) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "x"}})


def _ig_comment(cid, *, author, text="nice", hidden=False, replies=()):
    row = {"id": cid, "text": text, "timestamp": _stamp(_WHEN + timedelta(minutes=5)),
           "username": author, "from": {"id": IG_ID if author == "me" else f"u-{author}", "username": author},
           "like_count": 2, "hidden": hidden}
    if replies:
        row["replies"] = {"data": list(replies)}
    return row


def _ig_handler(base: str, *, refused: int | None = None):
    media = [
        {"id": "m1", "caption": "photo post", "media_type": "IMAGE", "media_product_type": "FEED",
         "permalink": "https://www.instagram.com/p/A1/", "timestamp": _stamp(_WHEN),
         "like_count": 3, "comments_count": 2, "media_url": "https://scontent.cdninstagram.com/a.jpg"},
        {"id": "m2", "caption": "a reel", "media_type": "VIDEO", "media_product_type": "REELS",
         "permalink": "https://www.instagram.com/reel/B2/", "timestamp": _stamp(_WHEN - timedelta(hours=3)),
         "like_count": 1, "comments_count": 0, "media_url": "https://scontent.cdninstagram.com/b.mp4",
         "thumbnail_url": "https://scontent.cdninstagram.com/b.jpg"},
    ]
    comments = [
        _ig_comment("c1", author="fan", text="love it",
                    replies=[_ig_comment("c2", author="me", text="thanks!")]),
        _ig_comment("c3", author="spam", hidden=True),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url).split("?")[0]
        if refused is not None:
            return _graph_error(refused)
        if url == f"{base}/{IG_ID}/media":
            return httpx.Response(200, json={"data": media, "paging": {"cursors": {}}})
        if url == f"{base}/m1/insights":
            metric = request.url.params["metric"]
            if metric == "views,shares" or metric == "shares":
                return _graph_error(100)  # shares refused for this media
            return httpx.Response(200, json={"data": [{"name": "views", "values": [{"value": 40}]}]})
        if url == f"{base}/m2/insights":
            return httpx.Response(200, json={"data": [
                {"name": "views", "values": [{"value": 7}]}, {"name": "shares", "values": [{"value": 1}]},
            ]})
        if url == f"{base}/{IG_ID}":
            return httpx.Response(200, json={
                "followers_count": 120, "follows_count": 5, "media_count": 2, "username": "me",
                "name": "Me Myself", "biography": "bio", "profile_picture_url": "https://x/p.jpg",
            })
        if url == f"{base}/m1/comments":
            return httpx.Response(200, json={"data": comments, "paging": {}})
        return httpx.Response(404, json={"error": {"message": f"unexpected {url}"}})

    return handler


def _posts(db, conn) -> dict[str, XImportedPost]:
    db.expire_all()
    return {p.platform_post_id: p for p in db.query(XImportedPost).filter_by(social_connection_id=conn.id)}


def _received(db, conn) -> dict[str, XReceivedReply]:
    db.expire_all()
    return {r.platform_post_id: r for r in db.query(XReceivedReply).filter_by(social_connection_id=conn.id)}


# --------------------------------------------------------------------------- #
# Instagram
# --------------------------------------------------------------------------- #
async def test_an_instagram_login_account_reads_on_its_own_host(db, monkeypatch):
    user = _owner(db)
    conn = _instagram(db, user, variant="instagram_login")
    seen = _serve(monkeypatch, _ig_handler(IG_HOST))
    run = _run(db, conn, user)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed", run.error_message
    assert set(_posts(db, conn)) == {"m1", "m2"}
    assert seen and all(str(r.url).startswith(IG_HOST) for r in seen)


async def test_a_refused_instagram_token_lands_token_expired_and_charges_nothing(db, monkeypatch):
    user = _owner(db)
    conn = _instagram(db, user)
    _serve(monkeypatch, _ig_handler(FB, refused=190))
    run = _run(db, conn, user)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    db.refresh(conn)
    assert (run.status, run.error_code) == ("failed", "token_expired")
    assert "Instagram" in run.error_message
    assert conn.token_status == "revoked"
    assert float(run.credits_charged) == 0


# --------------------------------------------------------------------------- #
# Facebook Page
# --------------------------------------------------------------------------- #
def _fb_handler(*, refused: int | None = None):
    posts = [{
        "id": f"{PAGE_ID}_901", "message": "page post", "created_time": _stamp(_WHEN),
        "permalink_url": "https://www.facebook.com/page/posts/901", "shares": {"count": 4},
        "attachments": {"data": [{"media_type": "photo", "media": {"image": {"src": "https://fb/i.jpg"}}}]},
        "reactions": {"summary": {"total_count": 9}}, "comments": {"summary": {"total_count": 2}},
        "insights": {"data": [{"name": "post_media_view", "values": [{"value": 321}]}]},
    }]
    comments = [
        {"id": "901_1", "message": "great", "created_time": _stamp(_WHEN + timedelta(minutes=1)),
         "from": {"id": "u1", "name": "Ann"}, "like_count": 1,
         "permalink_url": "https://www.facebook.com/page/posts/901?comment_id=1"},
        {"id": "901_2", "message": "thank you", "created_time": _stamp(_WHEN + timedelta(minutes=2)),
         "from": {"id": PAGE_ID, "name": "The Page"}, "parent": {"id": "901_1"}},
        {"id": "901_3", "message": "buy now", "created_time": _stamp(_WHEN + timedelta(minutes=3)),
         "from": {"id": "u2", "name": "Spam"}, "is_hidden": True},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url).split("?")[0]
        if refused is not None:
            return _graph_error(refused)
        if url == f"{FB}/{PAGE_ID}/published_posts":
            return httpx.Response(200, json={"data": posts, "paging": {"cursors": {}}})
        if url == f"{FB}/{PAGE_ID}":
            return httpx.Response(200, json={"followers_count": 6100, "fan_count": 5900, "name": "The Page",
                                             "picture": {"data": {"url": "https://fb/p.jpg"}}})
        if url == f"{FB}/{PAGE_ID}_901/comments":
            assert request.url.params["filter"] == "stream"
            return httpx.Response(200, json={"data": comments, "paging": {}})
        return httpx.Response(404, json={"error": {"message": f"unexpected {url}"}})

    return handler


@pytest.mark.parametrize("source, files", [
    ("https://video-fra3-2.xx.fbcdn.net/o1/v/reel.mp4?oe=6B28B47D", ["https://video-fra3-2.xx.fbcdn.net/o1/v/reel.mp4?oe=6B28B47D"]),
    ("https://www.youtube.com/embed/abc?autoplay=1", []),
    (None, []),
])
def test_a_facebook_video_keeps_its_cover_and_its_own_file(source, files):
    media = {"image": {"height": 720, "src": "https://scontent.xx.fbcdn.net/cover.jpg", "width": 405}}
    item = pages_facebook._item({"id": "1_2", "attachments": {"data": [
        {"media_type": "video", "type": "video_inline", "media": {**media, **({"source": source} if source else {})}},
    ]}})
    assert item["media_type"] == "VIDEO"
    assert item["media_urls"] == ["https://scontent.xx.fbcdn.net/cover.jpg"]
    assert item["video_urls"] == files


async def test_a_refused_page_token_lands_token_expired(db, monkeypatch):
    user = _owner(db)
    conn = _page(db, user)
    _serve(monkeypatch, _fb_handler(refused=190))
    run = _run(db, conn, user)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    db.refresh(conn)
    assert (run.status, run.error_code) == ("failed", "token_expired")
    assert conn.token_status == "revoked" and float(run.credits_charged) == 0


# --------------------------------------------------------------------------- #
# The price
# --------------------------------------------------------------------------- #
async def test_the_connect_refresh_is_free_and_a_second_within_the_hour_is_cached(db, monkeypatch):
    from app.tasks import x_import

    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    user = _owner(db)
    conn = _instagram(db, user)
    _serve(monkeypatch, _ig_handler(FB))
    run = _run(db, conn, user, trigger="connect")
    assert float(run.credit_budget) == 0

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed" and float(run.credits_charged) == 0
    again = refresh.start_refresh(db, conn, trigger="user", user=user)
    assert again.cached is True and again.credits_charged == 0 and again.run.id == run.id


def test_the_meta_connect_paths_schedule_the_free_refresh(monkeypatch):
    from app.services.connectors import meta_connect

    tasks = []
    background = SimpleNamespace(add_task=lambda fn, *args: tasks.append((fn, args)))
    rows = [SimpleNamespace(id="a"), SimpleNamespace(id="b")]

    meta_connect.schedule_connect_refresh(background, rows)

    assert [args for _fn, args in tasks] == [("a",), ("b",)]
    assert {fn.__name__ for fn, _ in tasks} == {"run_connect_refresh_task"}


# --------------------------------------------------------------------------- #
# Review fixes
# --------------------------------------------------------------------------- #
async def test_a_failed_insights_read_keeps_the_stored_counts(db, monkeypatch):
    """A transport error or a 5xx on ``/insights`` is not "Meta gave
    none": the post keeps the views and shares a refresh read before; a metric
    Meta refuses (code 100) is still 0, and a post never stored starts at 0."""
    user = _owner(db)
    conn = _instagram(db, user)
    _serve(monkeypatch, _ig_handler(FB))
    first = _run(db, conn, user)
    await execute.run_x_data_run(db, first.id)
    before = _posts(db, conn)
    assert (before["m1"].views, before["m2"].views, before["m2"].reposts) == (40, 7, 1)

    served = _ig_handler(FB)

    def flaky(request):
        url = str(request.url).split("?")[0]
        if url == f"{FB}/m1/insights" and request.url.params["metric"] == "views":
            raise httpx.ConnectError("down")  # after "shares" was refused with 100
        if url == f"{FB}/m2/insights":
            return httpx.Response(503, json={"error": {"code": 2, "message": "busy"}})
        return served(request)

    _serve(monkeypatch, flaky)
    second = _run(db, conn, user)
    await execute.run_x_data_run(db, second.id)

    db.refresh(second)
    assert second.status == "completed", second.error_message
    after = _posts(db, conn)
    assert (after["m1"].views, after["m1"].reposts) == (40, 0)
    assert (after["m2"].views, after["m2"].reposts) == (7, 1)
    assert (after["m1"].likes, after["m2"].likes) == (3, 1), "the list's own counts still land"


async def test_a_page_reads_its_comments_newest_first(db, monkeypatch):
    """Past the page cap the oldest comments are the ones not read;
    the walk keeps the first answer to a comment as before."""
    user = _owner(db)
    conn = _page(db, user)
    served = _fb_handler()
    orders = []
    later_answer = {"id": "901_4", "message": "and again", "created_time": _stamp(_WHEN + timedelta(minutes=9)),
                    "from": {"id": PAGE_ID, "name": "The Page"}, "parent": {"id": "901_1"}}

    def handler(request):
        if str(request.url).split("?")[0] == f"{FB}/{PAGE_ID}_901/comments":
            orders.append(request.url.params["order"])
            oldest_first = served(request).json()["data"] + [later_answer]
            return httpx.Response(200, json={"data": oldest_first[::-1], "paging": {}})
        return served(request)

    _serve(monkeypatch, handler)
    run = _run(db, conn, user)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed", run.error_message
    assert orders == ["reverse_chronological"]
    rows = _received(db, conn)
    assert set(rows) == {"901_1"} and rows["901_1"].answered_reply_id == "901_2"


# --------------------------------------------------------------------------- #
# an Instagram comment's replies past its inline page
# --------------------------------------------------------------------------- #
def _paged_replies_handler(*, nested_status: int = 200):
    """``c1``'s inline replies are one page (``paging.next``); the user's own
    answer ``c2`` sits on the second, read from ``/c1/replies``."""
    served = _ig_handler(FB)
    first = _ig_comment("c1", author="fan", text="love it", replies=[_ig_comment("c4", author="other")])
    first["replies"]["paging"] = {"cursors": {"after": "r1"}, "next": f"{FB}/c1/replies?after=r1"}

    def handler(request):
        url = str(request.url).split("?")[0]
        if url == f"{FB}/m1/comments":
            return httpx.Response(200, json={"data": [first], "paging": {}})
        if url == f"{FB}/c1/replies":
            if nested_status != 200:
                return _graph_error(2, status=nested_status)
            assert request.url.params["after"] == "r1"
            assert request.url.params["fields"] == received_meta._IG_COMMENT
            return httpx.Response(200, json={
                "data": [_ig_comment("c2", author="me", text="thanks!")], "paging": {"cursors": {}},
            })
        return served(request)

    return handler


async def test_an_own_answer_on_a_second_nested_page_marks_the_comment_answered(db, monkeypatch):
    user = _owner(db)
    conn = _instagram(db, user)
    seen = _serve(monkeypatch, _paged_replies_handler())
    run = _run(db, conn, user)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed", run.error_message
    rows = _received(db, conn)
    assert rows["c1"].answered_reply_id == "c2", "the answer on the nested second page is found"
    assert sum(str(r.url).startswith(f"{FB}/c1/replies") for r in seen) == 1


async def test_a_failed_nested_replies_read_lands_the_post_capped_not_covered(db, monkeypatch):
    user = _owner(db)
    conn = _instagram(db, user)

    async with _REAL_CLIENT(transport=httpx.MockTransport(_paged_replies_handler(nested_status=500))) as client:
        conv = await received_meta.fetch_instagram(client, db, conn, "m1")

    assert (conv.status, conv.stop) == ("capped", "http_500")
    assert conv.calls == 2, "the nested call is counted"
    assert {n.id for n in conv.nodes} == {"c1", "c4"}


async def test_a_dead_token_on_the_nested_replies_is_the_token_code(db, monkeypatch):
    user = _owner(db)
    conn = _instagram(db, user)
    handler = _paged_replies_handler()

    def refused(request):
        if str(request.url).split("?")[0] == f"{FB}/c1/replies":
            return _graph_error(190)
        return handler(request)

    async with _REAL_CLIENT(transport=httpx.MockTransport(refused)) as client:
        conv = await received_meta.fetch_instagram(client, db, conn, "m1")

    assert (conv.status, conv.stop) == ("capped", "token_expired")


async def test_inline_replies_with_no_more_pages_make_no_nested_call(db, monkeypatch):
    user = _owner(db)
    conn = _instagram(db, user)
    served = _ig_handler(FB)
    asked = []

    def handler(request):
        asked.append(str(request.url).split("?")[0])
        return served(request)

    async with _REAL_CLIENT(transport=httpx.MockTransport(handler)) as client:
        conv = await received_meta.fetch_instagram(client, db, conn, "m1")

    assert conv.status == "complete" and conv.calls == 1
    assert not any(url.endswith("/replies") for url in asked)
