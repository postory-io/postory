"""A comment newer than the channel's last refresh is found.

* ``received_live.read_post`` — the chat's live read of ONE named post: its
  thread fetched once, new comments stored, the user's answers marked; only the
  user's own post, never on X, nothing stored when the fetch fails;
* ``received_platform.recheck_anchors`` — a Bluesky refresh walks its newest
  posts even when the author feed's lagging ``replyCount`` says 0, and only them.

Only the provider is faked (``httpx.MockTransport``).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.models.x_received_reply import XReceivedReply
from app.services.x_data import execute, received_live
from tests.factories import make_bluesky_connection, make_user, make_x_connection
from tests.factories.x_archive import make_x_imported_post
from tests.test_x_data_received_platforms import _bsky_node, _no_voice, _owner, _rows, _run, _serve  # noqa: F401

pytestmark = pytest.mark.db


def _thread(post_uri, *nodes):
    return {"$type": "app.bsky.feed.defs#threadViewPost", "post": {"uri": post_uri}, "replies": list(nodes)}


def _bluesky(db):
    user = make_user(db)
    conn = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    return user, conn


def _thread_handler(threads: dict, calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "app.bsky.feed.getPostThread":
            uri = request.url.params["uri"]
            calls.append(uri)
            if uri in threads:
                return httpx.Response(200, json={"thread": threads[uri]})
            return httpx.Response(400, json={"error": "NotFound"})
        return httpx.Response(404)
    return handler


def test_a_named_bluesky_post_is_read_live_and_its_new_comment_stored(db, monkeypatch):
    user, conn = _bluesky(db)
    me = conn.platform_user_id
    post_uri = f"at://{me}/app.bsky.feed.post/root1"
    make_x_imported_post(db, user, conn, platform_post_id=post_uri, text="my post")
    fan = "did:plc:fan"
    fan_uri = f"at://{fan}/app.bsky.feed.post/c1"
    answered_uri = f"at://{fan}/app.bsky.feed.post/c2"
    calls: list = []
    _serve(monkeypatch, _thread_handler({post_uri: _thread(
        post_uri,
        _bsky_node("c1", post_uri, fan, "fan.bsky.social"),
        _bsky_node("c2", post_uri, fan, "fan.bsky.social", replies=[
            _bsky_node("m1", answered_uri, me, "me.bsky.social"),
        ]),
    )}, calls))

    # The link the user pasted, by their own handle.
    out = received_live.read_post(str(user.id), str(conn.id), "https://bsky.app/profile/me.bsky.social/post/root1")

    assert out == {"status": "checked", "post_id": post_uri, "new": 2, "found": 2, "calls": 1}
    assert calls == [post_uri], "one public call"
    rows = _rows(db, conn)
    assert set(rows) == {fan_uri, answered_uri}
    assert rows[fan_uri].parent_post_id == post_uri and rows[fan_uri].root_is_mine is True
    assert rows[fan_uri].import_run_id is None, "no run: the chat's own read"
    assert rows[fan_uri].answered_reply_id is None
    assert rows[answered_uri].answered_reply_id == f"at://{me}/app.bsky.feed.post/m1"

    # Read again: nothing new, nothing doubled.
    again = received_live.read_post(str(user.id), str(conn.id), post_uri)
    assert again["status"] == "checked" and again["new"] == 0 and again["found"] == 2
    assert len(_rows(db, conn)) == 2


def test_a_post_under_the_users_own_did_is_read_before_any_refresh_saved_it(db, monkeypatch):
    user, conn = _bluesky(db)
    post_uri = f"at://{conn.platform_user_id}/app.bsky.feed.post/new1"
    _serve(monkeypatch, _thread_handler({post_uri: _thread(
        post_uri, _bsky_node("c1", post_uri, "did:plc:fan", "fan.bsky.social"),
    )}, []))

    out = received_live.read_post(str(user.id), str(conn.id), post_uri)

    assert out["status"] == "checked" and out["new"] == 1


def test_someone_elses_post_and_an_x_post_are_never_read_live(db, monkeypatch):
    user, conn = _bluesky(db)
    calls: list = []
    _serve(monkeypatch, _thread_handler({}, calls))

    stranger = received_live.read_post(str(user.id), str(conn.id), "at://did:plc:other/app.bsky.feed.post/p1")
    by_link = received_live.read_post(
        str(user.id), str(conn.id), "https://bsky.app/profile/other.bsky.social/post/p1")
    x_conn = make_x_connection(db, user)
    on_x = received_live.read_post(str(user.id), str(x_conn.id), "https://x.com/me/status/123")
    other_user = make_user(db)
    not_theirs = received_live.read_post(str(other_user.id), str(conn.id), "at://whatever")

    assert stranger == {"status": "skipped", "reason": "not_your_post"}
    assert by_link["status"] == "skipped"
    assert on_x == {"status": "skipped", "reason": "not_live"}
    assert not_theirs == {"status": "skipped", "reason": "not_live"}
    assert calls == [], "nothing fetched"


def test_a_failed_live_read_stores_nothing_and_says_so(db, monkeypatch):
    user, conn = _bluesky(db)
    post_uri = f"at://{conn.platform_user_id}/app.bsky.feed.post/root1"
    calls: list = []
    _serve(monkeypatch, _thread_handler({}, calls))  # the AppView answers 400

    out = received_live.read_post(str(user.id), str(conn.id), post_uri)

    assert out["status"] == "failed" and out["stop"] == "http_400"
    assert calls == [post_uri]
    assert _rows(db, conn) == {}


# --------------------------------------------------------------------------- #
# A Bluesky refresh does not trust a lagging replyCount for its newest posts
# --------------------------------------------------------------------------- #
def _feed_post(uri, did, *, hours_ago, replies):
    created = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")
    return {"post": {
        "uri": uri, "cid": f"c-{uri[-4:]}", "record": {"text": f"post {uri[-4:]}", "createdAt": created},
        "author": {"did": did, "handle": "me.bsky.social"},
        "likeCount": 0, "repostCount": 0, "replyCount": replies, "quoteCount": 0,
    }}


async def test_a_bluesky_refresh_rereads_its_newest_posts_whatever_their_count(db, monkeypatch):
    user = _owner(db)
    conn = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    me = conn.platform_user_id
    newest = [f"at://{me}/app.bsky.feed.post/n{i}" for i in range(4)]
    older = f"at://{me}/app.bsky.feed.post/old1"
    # Four posts of the last day, all counted 0 by the lagging feed; one 5 days old.
    feed = [_feed_post(u, me, hours_ago=i + 1, replies=0) for i, u in enumerate(newest)]
    feed.append(_feed_post(older, me, hours_ago=5 * 24, replies=0))
    fan = "did:plc:fan"
    threads = {u: _thread(u) for u in newest + [older]}
    threads[newest[0]] = _thread(newest[0], _bsky_node("late", newest[0], fan, "fan.bsky.social"))
    calls: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "app.bsky.feed.getAuthorFeed":
            return httpx.Response(200, json={"feed": feed})
        return _thread_handler(threads, calls)(request)

    _serve(monkeypatch, handler)
    run = _run(db, conn, user)
    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed", run.error_message
    assert set(_rows(db, conn)) == {f"at://{fan}/app.bsky.feed.post/late"}, "the comment the count missed"
    # Bounded: the three newest posts, never the fourth or the 5-day-old one.
    assert sorted(calls) == sorted(newest[:3])
    assert db.query(XReceivedReply).filter_by(social_connection_id=conn.id).count() == 1
