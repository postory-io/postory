"""``answer_replies`` and the archive tools on Instagram and Facebook Pages.

Instagram and Facebook are preview networks: the MCP layer's
``ARCHIVE_PLATFORMS`` / ``RECEIVED_PLATFORMS`` follow whom each call acts for,
so an app reviewer reaches them and anyone else does not.

A comment the channel refresh stored is answered the way a Threads reply is:
call 1 plans it, call 2 dispatches it, and the real publisher sends it with
Meta's Graph faked by respx —

* Instagram: ``POST /{comment-id}/replies`` (a reply under the comment, not a
  new comment on the post), no media needed;
* Facebook Page: ``POST /{comment-id}/comments`` with the Page token;

and the stored comment is marked answered.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from app.models.publish_task import PublishTask
from app.models.x_received_reply import XReceivedReply
from tests.factories import make_connection, make_user
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

FB = "https://graph.facebook.com/v25.0"
IG_ID, PAGE_ID = "17841400000000001", "100000000000001"
IG_COMMENT = "17800000000000001"
FB_COMMENT = f"{PAGE_ID}_222333444"
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    from app.mcp import auto_refresh
    import app.tasks.publisher as publisher

    async def nothing(*_a, **_k):
        return None

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(auto_refresh, "refresh_before_read", nothing)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)


@pytest.fixture()
def handed(monkeypatch) -> list[dict]:
    sent: list[dict] = []

    def fake_delay(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(id=f"celery-{len(sent)}")

    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", fake_delay)
    return sent


def _reviewer(db, monkeypatch, **kw):
    user = make_user(db, **kw)
    make_credit_purchase(db, user, credits=100)
    as_caller(monkeypatch, db, user)
    return user


def _instagram(db, user):
    return make_connection(
        db, user, platform="instagram", platform_user_id=IG_ID, platform_username="me",
        platform_auth_meta=json.dumps({"auth_variant": "facebook_login", "page_id": PAGE_ID}),
        auth_version="oauth2", granted_scopes="instagram_basic instagram_manage_comments",
        token_expires_at=None, access_token="ig-tok",
    )


def _page(db, user):
    return make_connection(
        db, user, platform="facebook", platform_user_id=PAGE_ID, platform_username="page",
        platform_auth_meta=json.dumps({"page_id": PAGE_ID}), auth_version="oauth2",
        granted_scopes="pages_read_engagement pages_manage_engagement pages_manage_posts",
        token_expires_at=None, access_token="page-tok",
    )


def _received(db, conn, pid: str, parent: str, permalink: str):
    row = XReceivedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        conversation_id=parent, parent_post_id=parent, parent_kind="post",
        parent_text="my post", root_is_mine=True, author_username="alex", text="nice one",
        posted_at=NOW - timedelta(hours=1), permalink=permalink,
    )
    db.add(row)
    db.flush()
    return row


async def _run_publisher(kwargs: dict) -> None:
    import anyio.to_thread

    import app.tasks.publisher as publisher

    await anyio.to_thread.run_sync(lambda: publisher.publish_post_task.apply(kwargs=kwargs))


def _answered(db, kwargs, pid):
    db.expire_all()
    task = db.query(PublishTask).filter(PublishTask.id == kwargs["publish_task_id"]).one()
    row = db.query(XReceivedReply).filter_by(platform_post_id=pid).one()
    return task, row


# --------------------------------------------------------------------------- #
# Who reaches the preview networks
# --------------------------------------------------------------------------- #
def test_the_archive_and_replies_networks_follow_whom_the_call_acts_for(db, meta_preview):
    from app.mcp.accounts import ARCHIVE_PLATFORMS, RECEIVED_PLATFORMS
    from app.services.networks.registry import acting_for

    everyone = make_user(db)
    reviewer = make_user(db, is_app_reviewer=True)
    with acting_for(everyone):
        assert "instagram" not in ARCHIVE_PLATFORMS and "facebook" not in RECEIVED_PLATFORMS
        assert "threads" in ARCHIVE_PLATFORMS and "threads" in tuple(RECEIVED_PLATFORMS)
    with acting_for(reviewer):
        assert {"instagram", "facebook"} <= set(ARCHIVE_PLATFORMS)
        assert {"instagram", "facebook"} <= set(RECEIVED_PLATFORMS)
    assert RECEIVED_PLATFORMS.capability == "replies"


# --------------------------------------------------------------------------- #
# Instagram: a reply under the comment
# --------------------------------------------------------------------------- #
async def test_an_instagram_comment_is_answered_under_it_and_marked(
    db, fake_redis, handed, mock_http, monkeypatch
):
    from app.mcp.tools_reply import answer_replies

    user = _reviewer(db, monkeypatch, is_app_reviewer=True)
    conn = _instagram(db, user)
    _received(db, conn, IG_COMMENT, "18100000000000002", "https://www.instagram.com/p/A1/")

    plan = await answer_replies(items=[{"reply_to": IG_COMMENT, "text": "thanks!"}])
    assert plan["will_send"] == 1 and plan["refused"] == 0, plan["items"]
    assert plan["spacing_seconds"] == 60
    sent = await answer_replies(confirmation_token=plan["confirmation_token"])
    assert sent["sent"] == 1, sent
    [kwargs] = handed
    assert kwargs["platform"] == "instagram"

    reply = mock_http.post(f"{FB}/{IG_COMMENT}/replies").mock(
        return_value=httpx.Response(200, json={"id": "18100000000000003"})
    )
    comment = mock_http.post(f"{FB}/{IG_COMMENT}/comments").mock(return_value=httpx.Response(500))
    await _run_publisher(kwargs)

    assert reply.call_count == 1 and not comment.called
    form = {k: v[0] for k, v in parse_qs(reply.calls.last.request.content.decode()).items()}
    assert form["message"].endswith("thanks!")
    task, row = _answered(db, kwargs, IG_COMMENT)
    assert task.status == "success", task.error_message
    assert row.answered_reply_id == "18100000000000003"


# --------------------------------------------------------------------------- #
# Facebook Page: a comment on the comment, with the Page token
# --------------------------------------------------------------------------- #
async def test_a_facebook_comment_is_answered_with_the_page_token_and_marked(
    db, fake_redis, handed, mock_http, monkeypatch
):
    from app.mcp.tools_reply import answer_replies

    user = _reviewer(db, monkeypatch, is_app_reviewer=True)
    conn = _page(db, user)
    _received(db, conn, FB_COMMENT, f"{PAGE_ID}_901", "https://www.facebook.com/page/posts/901")

    plan = await answer_replies(items=[{"reply_to": FB_COMMENT, "text": "thank you"}])
    assert plan["will_send"] == 1, plan["items"]
    sent = await answer_replies(confirmation_token=plan["confirmation_token"])
    assert sent["sent"] == 1, sent
    [kwargs] = handed
    assert kwargs["platform"] == "facebook"

    answer_id = f"{PAGE_ID}_555"
    post = mock_http.post(f"{FB}/{FB_COMMENT}/comments").mock(
        return_value=httpx.Response(200, json={"id": answer_id})
    )
    mock_http.get(f"{FB}/{answer_id}").mock(
        return_value=httpx.Response(200, json={"permalink_url": "https://www.facebook.com/c/555"})
    )
    await _run_publisher(kwargs)

    assert post.call_count == 1
    assert post.calls.last.request.url.params["access_token"] == "page-tok"
    assert json.loads(post.calls.last.request.content)["message"].endswith("thank you")
    task, row = _answered(db, kwargs, FB_COMMENT)
    assert task.status == "success", task.error_message
    assert row.answered_reply_id == answer_id


async def test_a_preview_network_comment_is_not_reached_by_everyone(db, fake_redis, handed, monkeypatch, meta_preview):
    """A user the preview is not open to cannot answer a stored Instagram comment."""
    from app.mcp.tools_reply import answer_replies

    user = _reviewer(db, monkeypatch)
    conn = _instagram(db, user)
    _received(db, conn, IG_COMMENT, "18100000000000002", "https://www.instagram.com/p/A1/")

    plan = await answer_replies(items=[{"reply_to": IG_COMMENT, "text": "thanks!"}])

    # The account itself is out of reach: no draft, no hold, no queue row.
    assert plan["code"] == "no_account" and "confirmation_token" not in plan
    assert handed == []
