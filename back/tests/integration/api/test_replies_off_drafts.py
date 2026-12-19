"""Replies leave the web's Drafts tabs and calendar — and show up where they belong.

A post carrying ``reply_to_platform_post_id`` answers a received reply. The web
lists it under that reply on the Data page (``x_data/pending_answers.py``) and,
as it is sent, on the MCP Activity row (``services/mcp_activity_replies.py``);
the Drafts tabs, their badge, the calendar feed and the bulk clear never see it
(``services.posts.not_a_reply``). MCP ``list_drafts`` still does.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.mcp_oauth import McpAuditEvent
from app.models.post import Post
from app.schemas.post import PostListFilters
from app.services import posts as posts_service
from app.services.x_data import pending_answers
from tests.factories import auth_headers, make_post, make_publish_task, make_scheduled_post

pytestmark = pytest.mark.db

TARGET = "1880000000000000001"


def _reply(db, user, conn, *, status="draft", content="Thanks man!", target=TARGET):
    post = make_post(db, user, content=content, status=status, social_connection_id=conn.id)
    post.reply_to_platform_post_id = target
    post.reply_to_author_username = "maker_dev"
    post.reply_to_text = "love this"
    post.created_via = "mcp"
    db.flush()
    return post


def _ids(client, headers, status):
    resp = client.get(f"/api/posts?status={status}", headers=headers)
    assert resp.status_code == 200, resp.text
    return {p["id"] for p in resp.json()["posts"]}


def test_drafts_tabs_hide_replies_and_mcp_still_lists_them(client, db, user, as_user, x_connection):
    plain = make_post(db, user, status="draft")
    draft_reply = _reply(db, user, x_connection)
    queued_reply = _reply(db, user, x_connection, status="scheduled", target="1880000000000000002")
    make_scheduled_post(db, user, queued_reply, x_connection, status="pending")
    sent_reply = _reply(db, user, x_connection, status="archived", target="1880000000000000003")
    db.commit()

    assert _ids(client, as_user, "draft") == {str(plain.id)}
    assert str(queued_reply.id) not in _ids(client, as_user, "scheduled")
    assert str(sent_reply.id) not in _ids(client, as_user, "archived")

    # MCP `list_drafts` / `list_scheduled` pass include_replies=True.
    page = posts_service.list_posts(db, user, PostListFilters(status="draft", include_replies=True))
    assert {p.id for p, _ in page.rows} == {plain.id, draft_reply.id}


def test_calendar_feed_and_badge_skip_replies(client, db, user, as_user, x_connection):
    post = make_post(db, user, status="scheduled")
    row = make_scheduled_post(db, user, post, x_connection, status="pending")
    reply = _reply(db, user, x_connection, status="scheduled")
    reply_row = make_scheduled_post(db, user, reply, x_connection, status="pending")
    db.commit()

    listed = client.get("/api/v1/scheduled-posts/", headers=as_user).json()
    assert [r["id"] for r in listed["scheduled_posts"]] == [str(row.id)]
    assert listed["total"] == 1
    # Callers that must count every delivery (disconnect warning, re-arm offer).
    everything = client.get(
        "/api/v1/scheduled-posts/", params={"include_replies": "true"}, headers=as_user
    ).json()
    assert {r["id"] for r in everything["scheduled_posts"]} == {str(row.id), str(reply_row.id)}
    # One post's own rows are always returned.
    own = client.get(
        "/api/v1/scheduled-posts/", params={"post_id": str(reply.id)}, headers=as_user
    ).json()
    assert [r["id"] for r in own["scheduled_posts"]] == [str(reply_row.id)]

    counts = client.get("/api/v1/scheduled-posts/counts", headers=as_user).json()
    assert counts["pending"] == 1 and counts["posts"] == 1


def test_clear_archived_keeps_sent_replies(client, db, user, as_user, x_connection):
    archived = make_post(db, user, status="archived")
    sent_reply = _reply(db, user, x_connection, status="archived")
    db.commit()
    archived_id, reply_id = archived.id, sent_reply.id

    assert client.delete("/api/posts?status=archived", headers=as_user).status_code == 204
    db.expire_all()
    assert db.get(Post, archived_id) is None
    assert db.get(Post, reply_id) is not None


def test_received_reply_carries_its_pending_answer(db, user, x_connection):
    draft = _reply(db, user, x_connection, content="draft words")
    queued = _reply(db, user, x_connection, status="scheduled", target="1880000000000000002")
    when = datetime.now(timezone.utc) + timedelta(minutes=5)
    make_scheduled_post(db, user, queued, x_connection, status="pending", scheduled_at=when)
    _reply(db, user, x_connection, status="archived", target="1880000000000000003")
    db.flush()

    page = {"items": [
        {"id": TARGET}, {"id": "1880000000000000002"}, {"id": "1880000000000000003"},
    ]}
    pending_answers.stamp_pending_answers(db, x_connection, page)
    first, second, third = page["items"]

    assert first["pending_answer"]["post_id"] == str(draft.id)
    assert first["pending_answer"]["status"] == "draft"
    assert first["pending_answer"]["text"] == "draft words"
    assert first["pending_answer"]["scheduled_at"] is None
    assert first["pending_answer"]["created_via"] == "mcp"
    assert second["pending_answer"]["status"] == "scheduled"
    assert datetime.fromisoformat(second["pending_answer"]["scheduled_at"]) == when
    # Sent: the archive's `my_answer` owns it now.
    assert third["pending_answer"] is None


def test_answered_reply_drops_a_stale_draft_but_keeps_a_queued_answer(db, user, x_connection):
    """An answered reply's leftover draft is not waiting on anything; a queued
    answer to it still is — it would send a second reply — so it stays."""
    answered_queued = "1880000000000000002"
    unanswered = "1880000000000000003"
    _reply(db, user, x_connection, content="stale draft")  # TARGET, answered
    # Answered + draft beside a queued answer: the draft must not mask it.
    _reply(db, user, x_connection, target=answered_queued, content="stale too")
    queued = _reply(db, user, x_connection, status="scheduled", target=answered_queued)
    make_scheduled_post(db, user, queued, x_connection, status="pending")
    waiting = _reply(db, user, x_connection, target=unanswered, content="still waiting")
    db.flush()

    page = {"items": [
        {"id": TARGET, "answered": True},
        {"id": answered_queued, "answered": True},
        {"id": unanswered, "answered": False},
    ]}
    pending_answers.stamp_pending_answers(db, x_connection, page)
    first, second, third = page["items"]

    assert first["pending_answer"] is None
    assert second["pending_answer"]["post_id"] == str(queued.id)
    assert second["pending_answer"]["status"] == "scheduled"
    assert third["pending_answer"]["post_id"] == str(waiting.id)
    assert third["pending_answer"]["status"] == "draft"


def test_answer_replies_activity_row_lists_each_reply(client, db, user, x_connection):
    sent = _reply(db, user, x_connection, status="archived", content="x" * 300)
    task = make_publish_task(
        db, user, post=sent, connection=x_connection, status="success",
        platform_post_id="1990000000000000001",
        platform_post_url="https://x.com/maker_dev/status/1990000000000000001",
    )
    queued = _reply(db, user, x_connection, status="scheduled", target="1880000000000000002")
    row = make_scheduled_post(db, user, queued, x_connection, status="pending")
    db.add(McpAuditEvent(
        user_id=user.id, tool="answer_replies", tool_class="PUBLISH", status="ok",
        args_summary={
            "sent": 1, "queued": 1,
            "delivery_01_task_posted_id": str(task.id),
            "delivery_02_schedule_scheduled_id": str(row.id),
        },
    ))
    db.flush()

    event = client.get("/api/mcp/grants/activity", headers=auth_headers(user)).json()["events"][0]
    first, second = event["replies"]
    assert (first["slot"], first["handle"], first["outcome"]) == (1, "maker_dev", "posted")
    assert first["platform_post_id"] == "1990000000000000001"
    # The answer's own page, which the Activity row links on every platform.
    assert first["platform_post_url"] == "https://x.com/maker_dev/status/1990000000000000001"
    assert second["platform_post_url"] is None
    assert first["reply_to"] == TARGET and len(first["text"]) == 140
    assert (second["slot"], second["outcome"]) == (2, "scheduled")
    assert second["text"] == "Thanks man!" and second["scheduled_at"]
    # The audit row itself still holds no content.
    assert "Thanks man!" not in str(event["metadata"])
