"""Received replies and answering them on Threads and Bluesky.

* ``list_received_replies`` / ``get_replies_to_answer`` read a Threads or
  Bluesky account; what the platform cannot give is absent (Threads: no
  ``metrics``; Bluesky: no ``views``), and ``reply_url`` is the reply's page;
* ``answer_replies`` call 1 drafts and previews a Threads and a Bluesky answer
  — the target's link is the platform's, the Threads text keeps what the
  writer typed — and call 2 hands the target to the publisher (mocked);
* the rules: a Bluesky row without an AT-URI and a Threads account without
  reply permission are refused in their platform's words;
* a sent answer marks the received reply answered without an import.

The walk is ``tests/test_x_data_received_platforms.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models.x_received_reply import XReceivedReply
from tests.factories import make_bluesky_connection, make_threads_connection, make_user
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import dispatched  # noqa: F401

pytestmark = pytest.mark.db

NOW = datetime.now(timezone.utc)


def _received(db, conn, pid: str, *, permalink: str, parent: str = "1000", **kw) -> XReceivedReply:
    row = XReceivedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        conversation_id=parent, parent_post_id=parent, parent_kind="post",
        parent_text="my post", root_is_mine=True, author_username=kw.pop("author", "alex"),
        text=kw.pop("text", "nice one"), posted_at=NOW - timedelta(hours=1),
        permalink=permalink, likes=kw.pop("likes", 0), **kw,
    )
    db.add(row)
    db.flush()
    return row


@pytest.fixture()
def threads(db, monkeypatch):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_threads_connection(db, user, platform_username="me")
    as_caller(monkeypatch, db, user)
    _received(db, conn, "2001", permalink="https://www.threads.com/@alex/post/Ab1")
    return user, conn


@pytest.fixture()
def bluesky(db, monkeypatch):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    as_caller(monkeypatch, db, user)
    uri = "at://did:plc:alex/app.bsky.feed.post/a1"
    _received(
        db, conn, uri, parent=f"at://{conn.platform_user_id}/app.bsky.feed.post/p1",
        permalink="https://bsky.app/profile/alex.bsky.social/post/a1", likes=3,
    )
    return user, conn, uri


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    """No auto-refresh run: these tests read what is seeded."""
    from app.mcp import auto_refresh

    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(auto_refresh, "refresh_before_read", nothing)


async def test_a_threads_reply_lists_without_what_threads_cannot_give(db, fake_redis, threads):
    from app.mcp.tools_received import get_replies_to_answer, list_received_replies

    _user, conn = threads
    body = await list_received_replies(connection_id=str(conn.id))
    item = body["items"][0]
    assert item["id"] == "2001" and body["total"] == 1
    assert item["permalink"] == "https://www.threads.com/@alex/post/Ab1"
    assert "metrics" not in item and "followers" not in item["author"]

    prep = await get_replies_to_answer(connection_id=str(conn.id), examples_per_reply=0)
    assert prep["items"][0]["reply_url"] == "https://www.threads.com/@alex/post/Ab1"
    assert "X adds it" not in prep["note"]


async def test_a_bluesky_reply_keeps_its_counts_but_no_views(db, fake_redis, bluesky):
    from app.mcp.tools_received import list_received_replies

    _user, conn, uri = bluesky
    item = (await list_received_replies(connection_id=str(conn.id)))["items"][0]
    assert item["id"] == uri
    assert item["metrics"]["likes"] == 3 and "views" not in item["metrics"]


async def test_answer_replies_previews_a_threads_answer_as_written(
    db, fake_redis, threads, dispatched
):
    from app.mcp.tools_reply import answer_replies

    _user, conn = threads
    body = await answer_replies(
        connection_id=str(conn.id), items=[{"reply_to": "2001", "text": "@alex thanks!"}]
    )
    assert body["will_send"] == 1, body["items"]
    preview = body["items"][0]["preview"]
    assert preview["parts"][0]["text"] == "@alex thanks!", "only X prepends the @author"
    assert preview["reply_to"]["url"] == "https://www.threads.com/@alex/post/Ab1"
    assert dispatched == []


async def test_a_confirmed_bluesky_answer_goes_to_the_publisher_with_its_target(
    db, fake_redis, bluesky, dispatched
):
    from app.mcp.tools_reply import answer_replies
    from app.models.post import Post
    from app.tasks.publisher.options import reply_target_for

    _user, conn, uri = bluesky
    plan = await answer_replies(
        connection_id=str(conn.id), items=[{"reply_to": uri, "text": "thank you"}]
    )
    assert plan["will_send"] == 1, plan["items"]
    assert plan["items"][0]["preview"]["reply_to"]["url"].startswith("https://bsky.app/")
    sent = await answer_replies(confirmation_token=plan["confirmation_token"])
    assert sent["sent"] == 1 and len(dispatched) == 1
    db.expire_all()
    post = db.query(Post).filter(Post.reply_to_platform_post_id == uri).one()
    assert reply_target_for(post, "bluesky") == uri
    assert reply_target_for(post, "linkedin") is None


def test_the_reply_rules_speak_the_platforms_words(db):
    from app.services.post_delivery_validation import collect_reply_target_issues
    from app.services.publish import reply_target

    user = make_user(db)
    sky = make_bluesky_connection(db, user)
    _received(db, sky, "upe:123", permalink=None)
    issues = reply_target.collect_issues(db, sky, "upe:123", user_id=user.id)
    assert issues[0].code == "reply_target_unavailable"
    assert "its Bluesky id" in issues[0].message

    muted = make_threads_connection(db, user, reply_permission=False)
    post = SimpleNamespace(reply_to_platform_post_id="2001", social_connection_id=muted.id)
    codes = [i.code for i in collect_reply_target_issues(post, muted, ["hi"])]
    assert codes == ["reply_permission_required"]


def test_a_sent_answer_marks_the_reply_answered_at_once(db, bluesky):
    from app.models.post import Post
    from app.services.x_data import writeback

    user, conn, uri = bluesky
    post = Post(user_id=user.id, content="thank you", social_connection_id=conn.id,
                reply_to_platform_post_id=uri, status="archived")
    db.add(post)
    db.flush()
    answer = f"at://{conn.platform_user_id}/app.bsky.feed.post/ans1"
    assert writeback.record_published_post(
        db, conn, post_id=post.id, parts=[("thank you", None)], tweet_ids=[answer],
    ) == 1
    db.expire_all()
    row = db.query(XReceivedReply).filter_by(platform_post_id=uri).one()
    assert row.answered_reply_id == answer and row.answered_at is not None


def _answer(db, conn, pid: str, parent: str, *, posted_at):
    from app.models.x_import import XImportedReply

    db.add(XImportedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        parent_post_id=parent, text="thanks", posted_at=posted_at,
        likes=2, replies=0, reposts=0, quotes=0, views=0,
    ))
    db.flush()


async def test_my_answer_drops_the_counts_its_platform_cannot_give(db, fake_redis, bluesky):
    """A Bluesky `my_answer.metrics` read `views: 0` — Bluesky counts
    no views (`views_available: false`, never a faked 0). A Threads answer from
    before Meta's insights start carries no counts; a later one keeps them."""
    from app.mcp.tools_received import list_received_replies

    user, conn, uri = bluesky
    _answer(db, conn, f"at://{conn.platform_user_id}/app.bsky.feed.post/ans1", uri, posted_at=NOW)
    item = (await list_received_replies(connection_id=str(conn.id), unanswered_only=False))["items"][0]
    assert item["my_answer"]["metrics"]["likes"] == 2
    assert "views" not in item["my_answer"]["metrics"]

    threads = make_threads_connection(db, user, platform_username="me")
    _received(db, threads, "2001", permalink="https://www.threads.com/@alex/post/Ab1")
    _received(db, threads, "2002", permalink="https://www.threads.com/@alex/post/Ab2")
    _answer(db, threads, "3001", "2001", posted_at=datetime(2024, 1, 5, tzinfo=timezone.utc))
    _answer(db, threads, "3002", "2002", posted_at=NOW)
    items = (await list_received_replies(connection_id=str(threads.id), unanswered_only=False))["items"]
    answers = {i["id"]: i["my_answer"] for i in items}
    assert "metrics" not in answers["2001"], "before 2024-04-13: no counts, not zeros"
    assert answers["2002"]["metrics"]["likes"] == 2 and "views" in answers["2002"]["metrics"]


async def test_the_preview_counts_characters_as_bluesky_does(
    db, fake_redis, bluesky, dispatched
):
    """300 family emojis previewed `chars: 2100` (code points) while
    Bluesky's limit is 300 graphemes. The preview counts as the limit does."""
    from app.mcp.tools_reply import answer_replies

    _user, conn, uri = bluesky
    family = "\U0001F468‍\U0001F469‍\U0001F467‍\U0001F466"
    body = await answer_replies(
        connection_id=str(conn.id), items=[{"reply_to": uri, "text": family * 300}]
    )
    assert body["will_send"] == 1, body["items"]
    assert body["items"][0]["preview"]["parts"][0]["chars"] == 300


@pytest.mark.parametrize(
    "link", ["https://x.com/alex/status/123456", "https://twitter.com/alex/status/123456"]
)
def test_an_x_link_picks_the_x_account_like_a_threads_link_picks_threads(db, monkeypatch, link):
    """An x.com or twitter.com status link decodes on its own, yet names X: a
    read with no ``connection_id`` and X + Threads connected resolves the X
    account instead of asking which one (execution checkpoint: x.com links)."""
    from app.mcp.auth import McpCaller
    from app.mcp.post_refs import resolve_for_read
    from tests.factories import make_x_connection

    user = make_user(db)
    x = make_x_connection(db, user)
    threads = make_threads_connection(db, user, platform_username="me")
    caller = McpCaller(user_id=user.id, is_admin=False)

    refs = resolve_for_read(caller, None, post_id=link)
    assert (refs["connection_id"], refs["post_id"]) == (x.id, "123456")

    threads_link = "https://www.threads.com/@alex/post/Ab12"
    _received(db, threads, "2001", permalink=threads_link)
    refs = resolve_for_read(caller, None, reply_id=threads_link)
    assert (refs["connection_id"], refs["reply_id"]) == (threads.id, "2001")


async def test_an_unnamed_answer_goes_from_the_account_the_reply_was_received_on(
    db, fake_redis, threads, dispatched
):
    """Two accounts and no default: the reply id names the account (n8n's Reply → Answer has no account field)."""
    from app.mcp.tools_reply import answer_replies

    user, conn = threads
    make_bluesky_connection(db, user, platform_username="me.bsky.social")

    body = await answer_replies(items=[{"reply_to": "2001", "text": "thanks!"}])

    assert body["connection_id"] == str(conn.id)
    assert body["will_send"] == 1, body["items"]
