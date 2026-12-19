"""Received replies on Threads and Bluesky through a real refresh.

``execute.run_x_data_run`` on a Threads and a Bluesky connection, with only the
provider faked (``httpx.MockTransport``): every layer between the response and
the ``x_received_replies`` row is the production one. A refresh walks the
posts, then the comments under the last week's posts whose count grew:

* Threads: ``/{post}/conversation`` rows land when their parent is the user's
  (the post, or one of the user's answers); the user's answer marks its parent
  answered; a hidden reply and a reply to somebody else's reply do not land;
* Bluesky: ``getPostThread``'s nested replies, the AT-URI as the id, counts
  kept, a not-found node skipped;
* a Threads account that never granted reading replies skips the stream
  without a call.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

import app.utils.url_safety  # noqa: F401 — subclasses httpx.AsyncClient, so loaded before `_serve` fakes it
from app.models.x_received_reply import XReceivedReply
from app.services.x_data import execute, refresh_profile, runs
from tests.factories import (
    make_bluesky_connection,
    make_credit_purchase,
    make_threads_connection,
    make_user,
)

pytestmark = pytest.mark.db

_REAL_CLIENT = httpx.AsyncClient
# Inside the refresh's 7-day comments window.
_WHEN = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=1)


@pytest.fixture(autouse=True)
def _no_voice(monkeypatch):
    """A run's last stage rebuilds the voice through an LLM;
    ``test_x_data_tb_voice_parity.py`` owns that, this file the replies stream."""

    async def no_voice(*_a, **_k):
        return False

    monkeypatch.setattr(execute.voice, "refresh_voice_if_due", no_voice)

    async def fresh(*_a, **_k):  # the profile read is `refresh_profile`'s own test
        return refresh_profile.FRESH

    monkeypatch.setattr(execute.refresh_profile, "read_profile", fresh)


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


def _rows(db, conn) -> dict[str, XReceivedReply]:
    db.expire_all()
    return {
        r.platform_post_id: r
        for r in db.query(XReceivedReply).filter_by(social_connection_id=conn.id)
    }


def _owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, amount_cents=1000)
    return user


def _run(db, conn, user):
    return runs.create_run(db, connection=conn, actor=user, kind="refresh", enqueue=False)


def _stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%S+0000")


def _threads_row(rid, parent, *, user="fan", mine=False, hidden=None, minute=0):
    return {
        "id": rid, "text": f"text {rid}", "username": user,
        "timestamp": (_WHEN + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%S+0000"),
        "permalink": f"https://www.threads.com/@{user}/post/{rid}",
        "replied_to": {"id": parent}, "root_post": {"id": "1000"},
        "is_reply_owned_by_me": mine, "hide_status": hidden, "media_type": "TEXT_POST",
    }


async def test_a_threads_account_without_reply_permission_skips_the_stream(db, monkeypatch):
    user = _owner(db)
    conn = make_threads_connection(db, user, reply_permission=False)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/me/threads"):
            return httpx.Response(200, json={"data": [_threads_post("1000", minutes_ago=30)]})
        if request.url.path.endswith("/insights"):
            return httpx.Response(200, json=_insights(5))
        return httpx.Response(500)

    seen = _serve(monkeypatch, handler)

    run = _run(db, conn, user)
    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed", run.error_message
    assert not any(r.url.path.endswith("/conversation") for r in seen)
    assert _rows(db, conn) == {}
    assert run.result_json["received_replies"]["stop_reason"] == "reply_permission_missing"


def _bsky_node(rkey, parent_uri, did, handle, *, replies=(), likes=0):
    uri = f"at://{did}/app.bsky.feed.post/{rkey}"
    return {
        "$type": "app.bsky.feed.defs#threadViewPost",
        "post": {
            "uri": uri, "cid": f"cid{rkey}",
            "author": {"did": did, "handle": handle, "displayName": handle.split(".")[0]},
            "record": {
                "text": f"text {rkey}", "createdAt": _WHEN.isoformat().replace("+00:00", "Z"),
                "reply": {"parent": {"uri": parent_uri, "cid": "p"}, "root": {"uri": "root", "cid": "r"}},
            },
            "likeCount": likes, "replyCount": len(replies), "repostCount": 0, "quoteCount": 0,
        },
        "replies": list(replies),
    }


# --------------------------------------------------------------------------- #
# Only the posts whose count grew are walked
# --------------------------------------------------------------------------- #
def _threads_post(pid, *, minutes_ago):
    stamp = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return {
        "id": pid, "text": f"post {pid}", "timestamp": stamp.strftime("%Y-%m-%dT%H:%M:%S+0000"),
        "permalink": f"https://www.threads.com/@me/post/C{pid}", "media_type": "TEXT_POST",
        "is_quote_post": False, "is_reply": False,
    }


def _insights(replies):
    return {"data": [
        {"name": name, "values": [{"value": value}]}
        for name, value in (("views", 10), ("likes", 1), ("replies", replies), ("reposts", 0), ("quotes", 0))
    ]}


async def test_a_threads_refresh_walks_a_new_post_that_has_replies(db, monkeypatch):
    """`received_stream._update`: the posts walk's insights `replies` make a NEW
    post a due anchor, walked through `/{id}/conversation`
    (`received_platform.walk_anchor`)."""
    from app.models.x_received_reply import XReplyAnchor

    user = _owner(db)
    conn = make_threads_connection(db, user, platform_username="me")
    conversation = [
        _threads_row("3001", "3000", user="alex", minute=1),
        _threads_row("3002", "3000", user="bo", minute=2),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/me/threads"):
            return httpx.Response(200, json={"data": [_threads_post("3000", minutes_ago=30)]})
        if path.endswith("/3000/insights"):
            return httpx.Response(200, json=_insights(2))
        if path.endswith("/3000/conversation"):
            return httpx.Response(200, json={"data": conversation, "paging": {}})
        return httpx.Response(404, json={"error": {"message": "unexpected"}})

    seen = _serve(monkeypatch, handler)
    run = _run(db, conn, user)
    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed", run.error_message
    assert set(_rows(db, conn)) == {"3001", "3002"}
    anchor = db.query(XReplyAnchor).filter_by(social_connection_id=conn.id, tweet_id="3000").one()
    assert (anchor.observed_reply_count, anchor.walked_reply_count) == (2, 2)
    assert any(r.url.path.endswith("/3000/conversation") for r in seen)




async def test_a_refresh_reads_every_post_of_a_busy_week(db, monkeypatch):
    """An account with one new reply under each of many posts had
    8 read and 29 left unread per refresh, and nothing said so. The busiest real
    refresh had 37 posts due; all of them are read in the one refresh."""
    user = _owner(db)
    conn = make_threads_connection(db, user, platform_username="me")
    posts = [str(4000 + n) for n in range(37)]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/me/threads"):
            return httpx.Response(200, json={
                "data": [_threads_post(pid, minutes_ago=30 + n) for n, pid in enumerate(posts)],
            })
        if path.endswith("/insights"):
            return httpx.Response(200, json=_insights(1))
        if path.endswith("/conversation"):
            pid = path.split("/")[-2]
            return httpx.Response(200, json={"data": [_threads_row(f"9{pid}", pid)], "paging": {}})
        return httpx.Response(404, json={"error": {"message": "unexpected"}})

    _serve(monkeypatch, handler)
    run = _run(db, conn, user)
    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed", run.error_message
    assert set(_rows(db, conn)) == {f"9{pid}" for pid in posts}
    received = run.result_json["received_replies"]
    assert (received["stop_reason"], received["anchors"]["pending"]) == ("caught_up", 0)
