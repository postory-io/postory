"""`publish_to_threads` + the publisher reply-chain, for Threads.

Threads publishing is the un-undoable third-party write: a container is created,
polled, then published, and every non-200 is classified into "retry" (code 24 /
transient, up to 4 attempts) vs "permanent" (fail once). Multi-part threads chain
each part as a reply to the previous id, and the publisher persists that cursor
between parts so a retry resumes instead of double-posting. The token-freshness
and cross-tenant guards must both refuse *before* any Graph call.

Boundary: real `publish_to_threads` / real publisher task / real DB. Only
graph.threads.net (respx), the token-freshness check and `asyncio.sleep` are faked.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from urllib.parse import parse_qs

import pytest
from fastapi import HTTPException

from app.models.scheduled_post import ScheduledPost
from app.services.connectors import ThreadsReplyPermissionError, publish_to_threads
from tests.factories import (
    make_post,
    make_post_segment,
    make_scheduled_post,
    make_threads_connection,
    make_user,
)
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.http import mock_threads_graph

UID = "tuid"  # fixed platform_user_id so the Graph paths are predictable


@pytest.fixture()
def conn(db):
    user = make_user(db, plan="pro")
    c = make_threads_connection(db, user, platform_user_id=UID, reply_permission=True)
    return c


@pytest.fixture(autouse=True)
def _publish_env(monkeypatch):
    """Token always fresh (no refresh HTTP) and sleeps are instant."""
    async def _fresh(connection, db, **kwargs):
        return True

    async def _no_sleep(*a, **k):
        _no_sleep.calls.append(a[0] if a else 0)

    _no_sleep.calls = []
    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _fresh)
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    return _no_sleep


def _form(route) -> dict:
    return {k: v[0] for k, v in parse_qs(route.calls.last.request.content.decode()).items()}


def _container(mock_http, *, resp_id="cid-1", **kw):
    return mock_threads_graph(mock_http, f"/v1.0/{UID}/threads", {"id": resp_id}, method="POST", **kw)


def _publish(mock_http, response=None, **kw):
    return mock_threads_graph(
        mock_http, f"/v1.0/{UID}/threads_publish", response or {"id": "th-1"}, method="POST", **kw
    )


def _permalink(mock_http, thread_id="th-1", **kw):
    return mock_threads_graph(mock_http, f"/v1.0/{thread_id}", {"permalink": f"https://threads.net/p/{thread_id}"}, **kw)


# ─── text-only happy paths ───────────────────────────────────────────────────


async def test_text_only_publish(conn, db, mock_http):
    """text-only → TEXT container, then threads_publish, returning {thread_id, permalink}."""
    c = _container(mock_http)
    _publish(mock_http)
    _permalink(mock_http)

    result = await publish_to_threads(db, conn.user_id, "hello", conn.id)
    assert result == {"thread_id": "th-1", "permalink": "https://threads.net/p/th-1"}
    assert _form(c)["media_type"] == "TEXT"


async def test_topic_tag_and_reply_id_in_container(conn, db, mock_http):
    """topic_tag + reply_to_id are both carried on the container form body."""
    c = _container(mock_http)
    _publish(mock_http)
    _permalink(mock_http)

    await publish_to_threads(db, conn.user_id, "hi", conn.id, topic_tag="ai", reply_to_id="parent-9")
    body = _form(c)
    assert body["topic_tag"] == "ai"
    assert body["reply_to_id"] == "parent-9"


async def test_ghost_post_sets_flag_and_drops_topic_tag(conn, db, mock_http):
    """A ghost post carries is_ghost_post=true and NEVER a topic_tag (Meta docs)."""
    c = _container(mock_http)
    _publish(mock_http)
    _permalink(mock_http)

    await publish_to_threads(db, conn.user_id, "spooky", conn.id, topic_tag="X", is_ghost=True)
    body = _form(c)
    assert body["is_ghost_post"] == "true"
    assert "topic_tag" not in body


async def test_ghost_reply_rejected_before_any_http(conn, db, mock_http):
    """Ghost + reply is contradictory → 400 before a single Graph call."""
    route = _container(mock_http)
    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, conn.user_id, "x", conn.id, reply_to_id="1", is_ghost=True)
    assert exc.value.status_code == 400
    assert route.called is False


# ─── publish retry classification ────────────────────────────────────────────


def _code(code, *, is_transient=False):
    """A Meta error envelope carrying a numeric error code."""
    err = {"error": {"code": code, "message": "meta says no"}}
    if is_transient:
        err["error"]["is_transient"] = True
    return err


async def test_transient_publish_retries_then_succeeds(conn, db, mock_http, _publish_env):
    """Code 24, code 24, 200 → succeeds in exactly 3 attempts with 2s then 4s backoff."""
    import httpx

    _container(mock_http)
    _permalink(mock_http)
    pub = _publish(mock_http)
    pub.mock(side_effect=[
        httpx.Response(400, json=_code(24)),
        httpx.Response(400, json=_code(24)),
        httpx.Response(200, json={"id": "th-1"}),
    ])

    result = await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert result["thread_id"] == "th-1"
    assert pub.call_count == 3
    assert _publish_env.calls == [2, 4]  # backoff before attempts 2 and 3


async def test_code_24_first_attempt_logs_no_warning(conn, db, mock_http, caplog):
    """Code 24 then 200 publishes and logs the retried attempt at INFO, never WARNING.

    Meta answers code 24 on attempt 1 for most publishes; a WARNING there reached
    Product analytics as $exception and paged prod-watch for posts that published fine.
    """
    import logging

    import httpx

    _container(mock_http)
    _permalink(mock_http)
    pub = _publish(mock_http)
    pub.mock(side_effect=[
        httpx.Response(400, json=_code(24)),
        httpx.Response(200, json={"id": "th-1"}),
    ])

    logger_name = "app.services.connectors.threads_publish"
    with caplog.at_level(logging.INFO, logger=logger_name):
        result = await publish_to_threads(db, conn.user_id, "hi", conn.id)

    assert result["thread_id"] == "th-1"
    assert pub.call_count == 2
    ours = [r for r in caplog.records if r.name == logger_name]
    assert not [r for r in ours if r.levelno >= logging.WARNING]
    assert any(
        r.levelno == logging.INFO and "Threads publish transient error (attempt 1/4)" in r.getMessage()
        for r in ours
    )


async def test_transient_publish_exhausts_at_four_attempts(conn, db, mock_http):
    """Code 24 × 4 → 502 after exactly 4 attempts (never a 5th)."""
    import httpx

    _container(mock_http)
    pub = _publish(mock_http)
    pub.mock(side_effect=[httpx.Response(400, json=_code(24)) for _ in range(4)])

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert exc.value.status_code == 502
    assert pub.call_count == 4


async def test_code_24_exhausted_logs_info_not_error(conn, db, mock_http, caplog):
    """INFRA prod-watch 12-15: code 24 x4 raises the 502 the publisher retries, logged at INFO.

    Its ERROR paged P1 (app-errors + product analytics) for a post the publisher's retry
    published 2 min later; the publisher's exhausted ERROR stays the alarm.
    """
    import logging

    import httpx

    _container(mock_http)
    pub = _publish(mock_http)
    pub.mock(side_effect=[httpx.Response(400, json=_code(24)) for _ in range(4)])

    with caplog.at_level(logging.INFO, logger="app.services.connectors"):
        with pytest.raises(HTTPException) as exc:
            await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert exc.value.status_code == 502
    assert "Failed to publish Threads post" in exc.value.detail
    ours = [r for r in caplog.records if r.name.startswith("app.services.connectors")]
    assert not [r for r in ours if r.levelno >= logging.WARNING]
    assert any("Failed to publish Threads post" in r.getMessage() for r in ours)


async def test_permanent_publish_error_still_logs_error(conn, db, mock_http, caplog):
    """A non-transient publish refusal keeps its ERROR line (only code 24 dropped to INFO)."""
    import logging

    _container(mock_http)
    _publish(mock_http, response=_code(100), status_code=400)

    with caplog.at_level(logging.INFO, logger="app.services.connectors"):
        with pytest.raises(HTTPException):
            await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert any(
        r.levelno == logging.ERROR and "Failed to publish Threads post" in r.getMessage()
        for r in caplog.records
    )


async def test_permanent_error_not_retried(conn, db, mock_http):
    """A non-transient code 100 fails after a single attempt."""
    _container(mock_http)
    pub = _publish(mock_http, response=_code(100), status_code=400)

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert exc.value.status_code == 502
    assert pub.call_count == 1


async def test_reply_permission_missing_raises_403(conn, db, mock_http):
    """Code 10 on publish → ThreadsReplyPermissionError (403), one attempt."""
    _container(mock_http)
    pub = _publish(mock_http, response=_code(10), status_code=403)

    with pytest.raises(ThreadsReplyPermissionError) as exc:
        await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert exc.value.status_code == 403
    assert pub.call_count == 1


async def test_expired_token_on_publish_raises_401(conn, db, mock_http):
    """Code 190 on publish → 401 reconnect."""
    _container(mock_http)
    _publish(mock_http, response=_code(190), status_code=401)

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert exc.value.status_code == 401


async def test_permalink_fetch_failure_is_tolerated(conn, db, mock_http):
    """A 500 on the permalink fetch → thread_id returned with permalink=None, no raise."""
    _container(mock_http)
    _publish(mock_http)
    _permalink(mock_http, status_code=500)

    result = await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert result == {"thread_id": "th-1", "permalink": None}


# ─── refuse-before-HTTP guards ───────────────────────────────────────────────


async def test_dead_connection_refuses_before_any_graph_call(conn, db, mock_http, monkeypatch):
    """A connection whose token can't be refreshed → 403 with zero Graph traffic."""
    async def _dead(connection, db, **kwargs):
        return False

    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _dead)
    container = _container(mock_http)

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, conn.user_id, "hi", conn.id)
    assert exc.value.status_code == 403
    assert container.called is False


async def test_cross_tenant_post_id_is_404(conn, db, mock_http):
    """A post_id owned by another user → 404, and no container is ever created."""
    other = make_user(db, plan="pro")
    other_post = make_post(db, other)
    container = _container(mock_http)

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, conn.user_id, "hi", conn.id, post_id=other_post.id)
    assert exc.value.status_code == 404
    assert container.called is False


async def test_empty_media_ids_is_text_only(conn, db, mock_http):
    """An explicit media_ids=[] means text-only — never a fallback to the post's media."""
    post = make_post(db, make_user_for(conn, db))
    c = _container(mock_http)
    _publish(mock_http)
    _permalink(mock_http)

    await publish_to_threads(db, conn.user_id, "hi", conn.id, post_id=post.id, media_ids=[])
    assert _form(c)["media_type"] == "TEXT"
    assert "image_url" not in _form(c)


def make_user_for(conn, db):
    """The connection's owning user (media must belong to the same user)."""
    from app.models.user import User

    return db.query(User).filter(User.id == conn.user_id).one()


# ─── publisher reply-chain (Celery task, DB-backed) ──────────────────────────


def test_publisher_resumes_threads_chain_from_cursor(db, monkeypatch):
    """A 3-part thread with part 1 already live publishes only parts 2 & 3, chaining a→b."""
    import app.tasks.publisher as publisher

    user = make_user(db, plan="pro")
    # The publisher refuses an exhausted ledger before publishing; post-sunset no
    # plan carries an allowance, so the owner must hold bought credits.
    make_credit_purchase(db, user)
    c = make_threads_connection(db, user, platform_user_id=UID, reply_permission=True)
    post = make_post(db, user, content="part 1", status="draft", social_connection_id=c.id, is_thread=True)
    make_post_segment(db, post, position=1, content="part 2")
    make_post_segment(db, post, position=2, content="part 3")
    sp = make_scheduled_post(
        db, user, post, c, scheduled_at=datetime.now(timezone.utc), status="publishing",
        published_part_count=1, platform_post_ids=["a"], platform_post_id="a",
    )

    calls = []

    async def _fake_publish(**kw):
        calls.append(kw)
        return {"thread_id": f"id{len(calls)+1}", "permalink": "https://threads.net/p/x"}

    monkeypatch.setattr("app.services.connectors.publish_to_threads", _fake_publish)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)

    publisher.publish_scheduled_post.apply(args=[str(sp.id)])

    assert len(calls) == 2                    # only parts 2 and 3
    assert calls[0]["text"] == "part 2"
    assert calls[0]["reply_to_id"] == "a"     # chains onto the already-live part 1
    db.expire_all()
    fresh = db.query(ScheduledPost).filter(ScheduledPost.id == sp.id).one()
    assert fresh.status == "published"
    assert fresh.platform_post_ids == ["a", "id2", "id3"]


def test_publisher_preflight_blocks_thread_without_reply_permission(db, mock_http, monkeypatch):
    """A 2-part thread on a reply_permission=False connection fails before part 1 — zero Graph calls, no retry."""
    import app.tasks.publisher as publisher

    user = make_user(db, plan="pro")
    c = make_threads_connection(db, user, platform_user_id=UID, reply_permission=False)
    post = make_post(db, user, content="part 1", status="draft", social_connection_id=c.id, is_thread=True)
    make_post_segment(db, post, position=1, content="part 2")
    sp = make_scheduled_post(
        db, user, post, c, scheduled_at=datetime.now(timezone.utc), status="publishing",
    )
    container = _container(mock_http)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr("app.services.publish_failure_alert.notify_publish_failure", lambda *a, **kw: None)

    publisher.publish_scheduled_post.apply(args=[str(sp.id)])

    assert container.called is False
    db.expire_all()
    fresh = db.query(ScheduledPost).filter(ScheduledPost.id == sp.id).one()
    assert fresh.status == "failed"
    assert fresh.next_retry_at is None
