"""``answer_replies`` end to end on Threads and Bluesky.

A user's ask: through the MCP server a Threads user answers the replies
under their posts the way an X user does. ``test_received_threads_bluesky.py``
pins the pieces (the preview, the rules' words, the write-back mark); this file
walks the whole path once per platform with only the provider faked:

1. call 1 drafts the answer for a stored Threads reply: the target, the text as
   written (Threads adds no ``@author``), the price, the pace, and the reply's
   own page as ``reply_url``/``reply_to.url``;
2. call 2 dispatches it, and the real publisher sends ONE Threads container
   whose ``reply_to_id`` is the received reply's media id, then publishes it
   (``graph.threads.net`` faked by respx). A connection without
   ``threads_manage_replies`` is refused at call 1, before any draft, hold or
   queue row;
3. the publish marks the received reply answered: ``list_received_replies``
   (unanswered only) no longer lists it and a new plan for it is refused
   ``reply_target_answered``;
4. three Threads replies pace on the reply lane: first now, the rest queued a
   minute apart;
5. Threads' own text rules (500 characters, 5 links) refuse at call 1.

Bluesky runs the same 1-3 with its connector faked at the seam.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.x_received_reply import XReceivedReply
from tests.factories import make_bluesky_connection, make_threads_connection, make_user
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.http import mock_threads_graph
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

UID = "tuid"
REPLY = "18000000000000001"
PERMALINK = "https://www.threads.com/@alex/post/DAbCdEfGh12"
NOW = datetime.now(timezone.utc)


def _received(db, conn, pid: str, *, permalink, parent="17900000000000001", **kw):
    row = XReceivedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        conversation_id=parent, parent_post_id=parent, parent_kind="post",
        parent_text="my post", root_is_mine=True,
        author_username=kw.pop("author", "alex"), text=kw.pop("text", "nice one"),
        posted_at=NOW - timedelta(hours=1), permalink=permalink, **kw,
    )
    db.add(row)
    db.flush()
    return row


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    """No auto-refresh run (reads serve what is seeded), no analytics, instant
    sleeps, a token that needs no refresh, and no Redis result cache."""
    from app.mcp import auto_refresh
    import app.tasks.publisher as publisher

    async def nothing(*_a, **_k):
        return None

    async def fresh(connection, db, **_k):
        return True

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(auto_refresh, "refresh_before_read", nothing)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None)
    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", fresh)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)


@pytest.fixture()
def handed(monkeypatch) -> list[dict]:
    """``publish_post_task.delay`` recorded with its kwargs, so the test can run
    the real task on them."""
    sent: list[dict] = []

    def fake_delay(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(id=f"celery-{len(sent)}")

    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", fake_delay)
    return sent


@pytest.fixture()
def threads(db, monkeypatch):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_threads_connection(
        db, user, platform_user_id=UID, platform_username="me", access_token="tok",
    )
    as_caller(monkeypatch, db, user)
    _received(db, conn, REPLY, permalink=PERMALINK)
    return user, conn


def _graph(mock_http, *, answer_id="18000000000000099"):
    container = mock_threads_graph(
        mock_http, f"/v1.0/{UID}/threads", {"id": "creation-1"}, method="POST"
    )
    publish = mock_threads_graph(
        mock_http, f"/v1.0/{UID}/threads_publish", {"id": answer_id}, method="POST"
    )
    mock_threads_graph(
        mock_http, f"/v1.0/{answer_id}",
        {"permalink": "https://www.threads.com/@me/post/Answer1"},
    )
    return container, publish


def _form(route) -> dict:
    return {k: v[0] for k, v in parse_qs(route.calls.last.request.content.decode()).items()}


async def _run_publisher(kwargs: dict) -> None:
    """The real Celery task, run eagerly. On a worker thread: the task drives
    its own event loop (``asyncio.run``), which cannot nest in the test's."""
    import anyio.to_thread

    import app.tasks.publisher as publisher

    await anyio.to_thread.run_sync(lambda: publisher.publish_post_task.apply(kwargs=kwargs))


def _error_code(line: dict) -> str:
    return line["error"]["code"]


def _issue_codes(line: dict) -> list[str]:
    return [i["code"] for i in line["error"].get("issues") or []]


# --------------------------------------------------------------------------- #
# 1-3. One Threads reply: plan, send through Meta, answered
# --------------------------------------------------------------------------- #
async def test_a_threads_reply_is_planned_sent_as_reply_to_id_and_marked_answered(
    db, fake_redis, threads, handed, mock_http
):
    from app.mcp.tools_received import get_replies_to_answer, list_received_replies
    from app.mcp.tools_reply import answer_replies
    from app.services.publish_credits import publish_cost

    user, conn = threads
    prep = await get_replies_to_answer(examples_per_reply=0)
    assert prep["items"][0]["id"] == REPLY
    assert prep["items"][0]["reply_url"] == PERMALINK

    plan = await answer_replies(items=[{"reply_to": REPLY, "text": "@alex thanks!"}])

    assert plan["will_send"] == 1 and plan["refused"] == 0, plan["items"]
    line = plan["items"][0]
    assert line["preview"]["reply_to"]["id"] == REPLY
    assert line["preview"]["reply_to"]["url"] == PERMALINK
    assert line["preview"]["reply_to"]["author"] == "alex"
    # Threads adds no mention, so nothing is stripped: the text is as written.
    assert line["preview"]["parts"][0]["text"] == "@alex thanks!"
    assert line["offset_seconds"] == 0 and "pace" in line
    assert plan["cost"]["credits_total"] == publish_cost(user)
    assert plan["spacing_seconds"] == 60
    assert handed == []

    sent = await answer_replies(confirmation_token=plan["confirmation_token"])
    assert sent["sent"] == 1 and sent["queued"] == 0, sent
    [kwargs] = handed
    assert kwargs["platform"] == "threads"

    container, publish = _graph(mock_http)
    await _run_publisher(kwargs)

    assert container.call_count == 1 and publish.call_count == 1
    form = _form(container)
    assert form["reply_to_id"] == REPLY
    assert form["text"] == "@alex thanks!" and form["media_type"] == "TEXT"
    db.expire_all()
    task = db.query(PublishTask).filter(PublishTask.id == kwargs["publish_task_id"]).one()
    assert task.status == "success", task.error_message
    assert task.platform_post_id == "18000000000000099"
    row = db.query(XReceivedReply).filter_by(platform_post_id=REPLY).one()
    assert row.answered_reply_id == "18000000000000099" and row.answered_at is not None

    listed = await list_received_replies()
    assert listed["items"] == [] and listed["total"] == 0
    again = await answer_replies(items=[{"reply_to": REPLY, "text": "and again"}])
    assert again["will_send"] == 0
    assert _error_code(again["items"][0]) == "reply_target_answered"


async def test_a_threads_account_without_reply_permission_is_refused_at_the_plan(
    db, fake_redis, handed, monkeypatch
):
    """``threads_manage_replies`` never granted: refused before a draft exists,
    so nothing is held, queued or dispatched."""
    from app.mcp.tools_reply import answer_replies

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_threads_connection(db, user, platform_username="me", reply_permission=False)
    as_caller(monkeypatch, db, user)
    _received(db, conn, REPLY, permalink=PERMALINK)

    plan = await answer_replies(items=[{"reply_to": REPLY, "text": "thanks"}])

    assert plan["will_send"] == 0 and "confirmation_token" not in plan
    assert _error_code(plan["items"][0]) == "reply_permission_required"
    assert "Reconnect @me" in plan["items"][0]["error"]["message"]
    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0
    assert db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).count() == 0
    assert handed == []


# --------------------------------------------------------------------------- #
# 4. Pacing on the reply lane
# --------------------------------------------------------------------------- #
async def test_three_threads_replies_go_first_now_and_the_rest_a_minute_apart(
    db, fake_redis, threads, handed
):
    from app.mcp.tools_reply import answer_replies

    user, conn = threads
    ids = [REPLY, "18000000000000002", "18000000000000003"]
    for pid in ids[1:]:
        _received(db, conn, pid, permalink=f"https://www.threads.com/@alex/post/{pid}")

    plan = await answer_replies(items=[{"reply_to": pid, "text": f"thanks {pid}"} for pid in ids])
    assert plan["will_send"] == 3, plan["items"]
    assert [line["offset_seconds"] for line in plan["items"]] == [0, 60, 120]

    sent = await answer_replies(confirmation_token=plan["confirmation_token"])

    assert sent["sent"] == 1 and sent["queued"] == 2 and sent["failed"] == 0, sent
    assert [line["kind"] for line in sent["results"]] == ["sent", "queued", "queued"]
    assert len(handed) == 1
    db.expire_all()
    rows = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.user_id == user.id)
        .order_by(ScheduledPost.scheduled_at)
        .all()
    )
    assert len(rows) == 2
    gap = rows[1].scheduled_at - rows[0].scheduled_at
    assert gap == timedelta(seconds=60)


# --------------------------------------------------------------------------- #
# 5. Threads' text rules at the plan
# --------------------------------------------------------------------------- #
async def test_threads_text_rules_refuse_at_the_plan(db, fake_redis, threads, handed):
    from app.mcp.tools_reply import answer_replies

    _user, conn = threads
    second = "18000000000000002"
    _received(db, conn, second, permalink="https://www.threads.com/@alex/post/B2")
    links = " ".join(f"https://example.com/{i}" for i in range(6))

    plan = await answer_replies(items=[
        {"reply_to": REPLY, "text": "a" * 501},
        {"reply_to": second, "text": links},
    ])

    assert plan["will_send"] == 0 and "confirmation_token" not in plan
    assert _issue_codes(plan["items"][0]) == ["text_too_long"]
    assert _issue_codes(plan["items"][1]) == ["too_many_links"]
    # 500 is the limit, not 499.
    ok = await answer_replies(items=[{"reply_to": REPLY, "text": "a" * 500}])
    assert ok["will_send"] == 1, ok["items"]
    assert handed == []


# --------------------------------------------------------------------------- #
# Bluesky — the same path, its connector faked at the delivery seam
# --------------------------------------------------------------------------- #
async def test_a_bluesky_reply_is_sent_at_its_at_uri_and_marked_answered(
    db, fake_redis, handed, monkeypatch
):
    from app.mcp.tools_received import list_received_replies
    from app.mcp.tools_reply import answer_replies

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    as_caller(monkeypatch, db, user)
    uri = "at://did:plc:alex/app.bsky.feed.post/a1"
    link = "https://bsky.app/profile/alex.bsky.social/post/a1"
    _received(
        db, conn, uri, parent=f"at://{conn.platform_user_id}/app.bsky.feed.post/p1",
        permalink=link,
    )
    answer = f"at://{conn.platform_user_id}/app.bsky.feed.post/ans1"
    calls: list = []

    async def fake_bluesky(**kwargs):
        calls.append(kwargs)
        return {"post_id": answer, "permalink": "https://bsky.app/profile/me/post/ans1"}

    monkeypatch.setattr("app.services.bluesky_connector.publish_to_bluesky", fake_bluesky)

    plan = await answer_replies(items=[{"reply_to": uri, "text": "@alex.bsky.social thank you"}])
    assert plan["will_send"] == 1, plan["items"]
    preview = plan["items"][0]["preview"]
    assert preview["reply_to"]["url"] == link
    assert preview["parts"][0]["text"] == "@alex.bsky.social thank you"

    sent = await answer_replies(confirmation_token=plan["confirmation_token"])
    assert sent["sent"] == 1, sent
    await _run_publisher(handed[0])

    assert len(calls) == 1 and calls[0]["reply_to"] == uri, calls
    db.expire_all()
    row = db.query(XReceivedReply).filter_by(platform_post_id=uri).one()
    assert row.answered_reply_id == answer
    assert (await list_received_replies())["items"] == []
    again = await answer_replies(items=[{"reply_to": uri, "text": "again"}])
    assert _error_code(again["items"][0]) == "reply_target_answered"


async def test_an_answer_to_a_bluesky_reply_deleted_since_fails_once_and_hides_it(
    db, fake_redis, handed, monkeypatch
):
    """A received reply deleted on Bluesky stays stored (no
    prune-on-miss off X) and previewed as sendable. At send the PDS answers
    `getRecord` of it with HTTP 400 `RecordNotFound`, which `_pds_req` made a
    502 the publisher retried. Now: one attempt, failed as a permanent refusal
    (`client_error`), nothing charged, and the reply leaves the unanswered list."""
    import httpx

    from app.mcp.tools_received import list_received_replies
    from app.mcp.tools_reply import answer_replies
    from app.services.bluesky import oauth
    from app.services.plan_limits import credits_remaining

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    as_caller(monkeypatch, db, user)
    uri = "at://did:plc:alex/app.bsky.feed.post/gone1"
    _received(
        db, conn, uri, parent=f"at://{conn.platform_user_id}/app.bsky.feed.post/p1",
        permalink="https://bsky.app/profile/alex.bsky.social/post/gone1",
    )
    calls: list[tuple[str, str]] = []

    def pds(method, url, user_, body=None, params=None, **_kw):
        calls.append((method, url.rsplit("/", 1)[-1]))
        if url.endswith("com.atproto.repo.getRecord"):
            return httpx.Response(
                400, json={"error": "RecordNotFound", "message": "Could not locate record"},
            ), "nonce"
        raise AssertionError(f"no other PDS call is expected: {url}")

    async def fresh(*_a, **_k):
        return True

    monkeypatch.setattr(oauth, "pds_authed_req", pds)
    monkeypatch.setattr("app.services.token_refresh.ensure_bluesky_token_fresh", fresh)

    plan = await answer_replies(items=[{"reply_to": uri, "text": "thank you"}])
    assert plan["will_send"] == 1, plan["items"]
    balance = credits_remaining(db, user)
    sent = await answer_replies(confirmation_token=plan["confirmation_token"])
    assert sent["sent"] == 1, sent
    await _run_publisher(handed[0])

    assert calls == [("GET", "com.atproto.repo.getRecord")], "one attempt, no retry"
    db.expire_all()
    task = db.query(PublishTask).filter_by(user_id=user.id).one()
    assert (task.status, task.failure_code) == ("failed", "client_error")
    assert credits_remaining(db, user) == balance, "nothing charged"
    row = db.query(XReceivedReply).filter_by(platform_post_id=uri).one()
    assert row.unavailable_at is not None and row.answered_reply_id is None
    assert (await list_received_replies())["items"] == []
