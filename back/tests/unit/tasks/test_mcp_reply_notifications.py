"""Published reply notifications identify the target and the immutable send."""
# ruff: noqa: F811 — imported pytest fixtures are injected by name.
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.models.x_received_reply import XReceivedReply
from app.services import notifications
from app.services.publish import notify
from app.tasks.publisher import publish_scheduled_post
from app.tasks.telegram_message import _format_message
from tests.factories import make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401
from tests.unit.tasks.test_mcp_delivery_security import queued
from tests.unit.tasks.test_publish_attempt_clock import platform, _run  # noqa: F401

pytestmark = pytest.mark.db


@pytest.fixture()
def bells(monkeypatch):
    rows = []
    monkeypatch.setattr(notifications, "upsert", lambda *a, **k: rows.append(k))
    monkeypatch.setattr(notify, "_maybe_first_publish_email", lambda *a, **k: None)
    return rows


@pytest.mark.parametrize("scheduled", [False, True])
def test_successful_workers_report_target_and_frozen_copy(
    db, solo, fake_redis, platform, bells, scheduled, monkeypatch,
):
    user, conn, _ = solo
    monkeypatch.setattr(notify, "client_name_for_grant", lambda *a: "ChatGPT")
    post, delivery = queued(db, solo, scheduled=scheduled)
    post.reply_to_platform_post_id = "19000001"
    post.reply_to_author_username = "commenter"
    post.reply_to_text = "Which channel worked?"
    post.content = "An edit after approval, never sent"
    post.community_id = None
    delivery.confirmed_settings = {**delivery.confirmed_settings, "community_id": None}
    if scheduled:
        delivery.status = "publishing"  # The scheduler claims it before dispatch.
    db.commit()

    result = (publish_scheduled_post.apply(args=[str(delivery.id)]) if scheduled
              else _run(user, conn, post, delivery))
    assert not result.failed(), result.result
    assert len(platform) == 1
    assert platform[0]["text"] == "Approved"
    assert len(bells) == 1
    bell = bells[0]
    assert bell["data"]["reply_context"] == {
        "author": "commenter", "comment": "Which channel worked?", "text": "Approved",
    }
    message = _format_message(bell["title"], bell["body"], bell["type"], bell["data"])
    assert "AI app replied" in message
    assert "To @commenter" in message
    assert "Which channel worked?" in message
    assert "Approved" in message
    assert "An edit after approval" not in message
    assert "View on X" in message
    assert bell["dedup_key"] == str(delivery.id)
    assert bell["data"]["social_connection_id"] == str(conn.id)

    # Exercise the actual sender's owner-checked account enrichment, with only
    # the outbound Telegram transport mocked: no generic title to identify us.
    from app.models.telegram_connection import TelegramConnection
    from app.tasks import telegram_send

    db.add(TelegramConnection(user_id=user.id, chat_id=12345, tg_user_id=12345))
    db.commit()
    sent = []
    monkeypatch.setattr(telegram_send, "should_send_email", lambda email: True)
    monkeypatch.setattr(telegram_send.tg, "send_message_sync", lambda chat, text:
                        sent.append(text) or telegram_send.tg.SendOk())
    result = telegram_send.send_telegram_notification.apply(args=[
        str(user.id), bell["type"], bell["title"], bell["body"], bell["data"],
    ])
    assert result.result == {"sent": True}
    assert len(sent) == 1
    assert f"@{conn.platform_username}" in sent[0]
    assert "(X)" in sent[0]
    assert "To @commenter" in sent[0] and "Approved" in sent[0]
    assert "Via ChatGPT" in sent[0]


def test_missing_parent_and_snapshot_do_not_invent_published_copy(db):
    user = make_user(db)
    conn = make_x_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id,
                     reply_to_platform_post_id="missing", content="Mutable draft")
    context = notify._reply_context(db, user_id=user.id, post_id=post.id,
                                   connection_id=conn.id, resolved_parts=None)
    message = _format_message("Generic", "Generic", "mcp_publish", {"reply_context": context})
    assert "Original comment unavailable." in message
    assert "Published text unavailable." in message
    assert "Mutable draft" not in message


def test_received_fallback_is_owner_and_account_scoped(db):
    user, other = make_user(db), make_user(db)
    conn = make_x_connection(db, user)
    other_conn = make_x_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id, reply_to_platform_post_id="same-id")

    def received(owner, account, text):
        row = XReceivedReply(user_id=owner.id, social_connection_id=account.id,
                             platform_post_id="same-id", parent_post_id="root",
                             posted_at=datetime.now(timezone.utc), author_username="author", text=text)
        db.add(row)
        db.flush()
        return row

    received(user, other_conn, "Different account")
    # Corrupted foreign-owner row on this connection must not be read either.
    row = received(other, conn, "Different owner")
    args = dict(user_id=user.id, post_id=post.id, connection_id=conn.id,
                resolved_parts=[{"text": "Published"}])
    assert notify._reply_context(db, **args)["comment"] == ""
    row.user_id = user.id
    row.text = "Matching original"
    db.flush()
    assert notify._reply_context(db, **args)["comment"] == "Matching original"
    assert notify._reply_context(db, **{**args, "user_id": other.id}) is None
    assert notify._reply_context(db, **{**args, "connection_id": other_conn.id}) is None


def test_ordinary_and_missing_posts_keep_generic_notification(db, bells):
    user = make_user(db)
    conn = make_x_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id)
    for post_id in (post.id, uuid4()):
        notify.notify_mcp_publish(db, user_id=user.id, post_id=post_id, dedup_key=uuid4(),
                                  grant_id=uuid4(), handle="me", permalink=None,
                                  connection_id=conn.id, resolved_parts=[{"text": "Ordinary post"}])
    assert len(bells) == 2
    for bell in bells:
        assert "reply_context" not in bell["data"]
        assert "AI app published" in _format_message(bell["title"], bell["body"], bell["type"], bell["data"])


def test_reply_html_is_escaped_bounded_and_keeps_safe_links(monkeypatch):
    monkeypatch.setattr("app.tasks.telegram_message.settings.frontend_url", "https://postory.io")
    hostile = '<&"' * 3000
    message = _format_message("Ignored", "Ignored", "mcp_publish", {
        "reply_context": {"author": hostile, "comment": hostile, "text": hostile},
        "client_name": hostile,
        "social_connection_platform": "x", "social_connection_username": hostile,
        "cta": "/drafts?focus=123", "external_url": "https://x.com/me/status/123",
    }, account_label=hostile)
    assert len(message) < 4000
    assert "&lt;" in message and "&amp;" in message
    assert '<&"' not in message
    assert "View on X" in message
    from html.parser import HTMLParser

    class Tags(HTMLParser):
        def handle_entityref(self, name):
            assert name in {"lt", "gt", "amp", "quot"}
    Tags().feed(message)


@pytest.mark.parametrize("permalink,stored", [
    ("https://x.com/me/status/123", True),
    ("https://www.threads.com/@me/post/DQx1AbC", True),
    ("https://www.threads.net/@me/post/DQx1AbC", True),
    ("https://bsky.app/profile/me.bsky.social/post/3m5abcxyz", True),
    ("https://threads.com.evil.io/@me/post/DQx1AbC", False),
    ("http://www.threads.com/@me/post/DQx1AbC", False),
    ("https://bsky.social/profile/me/post/3m5abcxyz", False),
    ("https://evil.tld/phish", False),
    (None, False),
])
def test_publish_row_stores_the_sent_posts_permalink_on_every_platform(
    db, bells, permalink, stored,
):
    """The publisher's own permalink (Threads' media ``permalink``, the bsky.app
    link built from the at:// uri) reaches the row; anything else is dropped."""
    user = make_user(db)
    conn = make_x_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id)
    notify.notify_mcp_publish(db, user_id=user.id, post_id=post.id, dedup_key=uuid4(),
                              grant_id=uuid4(), handle="me", permalink=permalink,
                              connection_id=conn.id, resolved_parts=[{"text": "Sent"}])
    assert len(bells) == 1
    assert bells[0]["data"].get("external_url") == (permalink if stored else None)
