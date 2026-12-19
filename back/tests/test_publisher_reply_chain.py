"""Sending a reply: what part 1 is aimed at, and where the sent reply is filed.

Package 6-P1, the two halves a worker owns:

* the publish loops (``tasks/publisher/{direct,scheduled}.py`` over the shared
  ``options.py``) — part 1 of a reply post is sent with ``reply_to=<target>``,
  parts 2..N keep chaining from the previous part, and a **resumed** chain
  continues from its own last tweet and never re-targets. Threads, Bluesky and
  LinkedIn are never handed a target at all;
* the archive write-back (``x_data/writeback.py``) — a published reply lands in
  the ``replies`` stream under the tweet it answers, which is exactly what
  ``received_read._answered_in_archive`` reads to mark the received reply
  ANSWERED without a paid re-import. It must not read as a self-thread part 2.

Only the connectors are faked; the task, the session and the rows are real.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models.scheduled_post import ScheduledPost
from app.models.x_import import XImportedPost, XImportedReply
from app.models.x_received_reply import XReceivedReply
from app.services.x_data import received_read, writeback
from app.tasks.publisher import options
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_post_segment,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)

WHEN = datetime(2026, 9, 19, 12, 0, tzinfo=timezone.utc)
TARGET = "5001"


@pytest.fixture(autouse=True)
def _quiet_analytics(monkeypatch):
    import app.tasks.publisher as publisher

    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None
    )


@pytest.fixture()
def account(db, test_user):
    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_user_id="7", platform_username="owner")
    return SimpleNamespace(user=test_user, conn=conn)


def _reply_post(
    db, user, conn, *, parts: int = 1, target: str = TARGET, content: str = "thanks!"
):
    post = make_post(
        db,
        user,
        content=content,
        status="scheduled",
        social_connection_id=conn.id,
        is_thread=parts > 1,
        reply_to_platform_post_id=target,
        reply_to_author_username="fan",
        reply_to_text="nice one!",
    )
    for index in range(1, parts):
        make_post_segment(db, post, position=index, content=f"part {index + 1}")
    return post


def _fake_x(monkeypatch, calls: list):
    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {
            "tweet_id": f"new{len(calls)}",
            "permalink": "https://x.com/owner/status/new",
        }

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)


# --------------------------------------------------------------------------- #
# options.py — the shared resolution
# --------------------------------------------------------------------------- #
def test_x_threads_and_bluesky_are_handed_a_reply_target_linkedin_never():
    post = SimpleNamespace(reply_to_platform_post_id=TARGET)

    for platform in ("x", "threads", "bluesky"):
        assert options.reply_target_for(post, platform) == TARGET
    assert options.reply_target_for(post, "linkedin") is None


def test_a_delivery_with_no_post_row_carries_no_target():
    """The legacy session publish passes ``db_post=None``."""
    assert options.reply_target_for(None, "x") is None
    assert options.reply_target_for(SimpleNamespace(), "x") is None
    assert options.reply_target_for(
        SimpleNamespace(reply_to_platform_post_id=None), "x"
    ) is None


def test_scheduled_options_carries_the_posts_target(db, account):
    post = _reply_post(db, account.user, account.conn)
    sp = make_scheduled_post(db, account.user, post, account.conn)

    assert options.scheduled_options(sp, platform="x").reply_to == TARGET
    assert options.scheduled_options(sp, platform="threads").reply_to == TARGET
    assert options.scheduled_options(sp, platform="x").reply_to_author == "fan"
    assert options.scheduled_options(sp, platform="linkedin").reply_to is None


# --------------------------------------------------------------------------- #
# The @handle X prepends itself (6-AT) — stripped from part 1 at send
# --------------------------------------------------------------------------- #
def test_x_send_text_strips_only_part_one_sent_at_the_delivery_target():
    reply = options.DeliveryOptions(reply_to=TARGET, reply_to_author="fan")

    assert options.x_send_text("@Fan thanks!", 0, TARGET, reply) == "thanks!"
    # A chained part answers OUR previous tweet: the writer's text, untouched.
    assert options.x_send_text("@fan part 2", 1, "new1", reply) == "@fan part 2"
    # Part 1 aimed anywhere but the target (a chain resumed from its own tweet).
    assert options.x_send_text("@fan again", 0, "live-1", reply) == "@fan again"
    # A top-level post has no target: byte-identical.
    top = options.DeliveryOptions()
    assert options.x_send_text("@fan hello", 0, None, top) == "@fan hello"


def _publish_scheduled(db, account, monkeypatch, post) -> tuple[list, ScheduledPost]:
    import app.tasks.publisher as publisher

    sp = make_scheduled_post(
        db, account.user, post, account.conn,
        scheduled_at=datetime.now(timezone.utc), status="publishing",
    )
    db.commit()
    calls: list = []
    _fake_x(monkeypatch, calls)
    publisher.publish_scheduled_post.apply(args=[str(sp.id)]).get()
    db.expire_all()
    return calls, db.query(ScheduledPost).filter(ScheduledPost.id == sp.id).one()


def test_part_one_goes_out_without_the_handle_and_part_two_is_left_alone(
    db, account, monkeypatch
):
    """Multipart replies are refused upstream (``reply_multipart``); the rule is
    stubbed only so the loop's part-2 branch can be seen with a mention in it."""
    from app.services import post_delivery_validation

    monkeypatch.setattr(
        post_delivery_validation, "validate_effective_parts", lambda *a, **kw: None
    )
    post = _reply_post(db, account.user, account.conn, content="@Fan @fan thanks!")
    make_post_segment(db, post, position=1, content="@fan part 2")
    post.is_thread = True

    calls, sp = _publish_scheduled(db, account, monkeypatch, post)

    assert [c["text"] for c in calls] == ["thanks!", "@fan part 2"]
    assert [c["reply_to"] for c in calls] == [TARGET, "new1"]
    # The record of what was delivered is the STORED copy, as before.
    assert sp.resolved_parts[0]["text"] == "@Fan @fan thanks!"


def test_the_send_time_strip_leaves_the_approved_fingerprint_alone(
    db, account, monkeypatch
):
    """``preflight.fingerprint_for`` hashes the stored text; the strip is later."""
    from app.services.publish.preflight import fingerprint_for
    from app.services.threads_util import get_effective_parts_media

    post = _reply_post(db, account.user, account.conn, content="@fan thanks!")

    def fingerprint(parts) -> str:
        return fingerprint_for(
            parts, community_id=None, share_with_followers=True,
            kind="publish", scheduled_at=None, reply_to=TARGET,
        )

    before = fingerprint(get_effective_parts_media(db, post, account.conn.id))
    calls, sp = _publish_scheduled(db, account, monkeypatch, post)

    assert [c["text"] for c in calls] == ["thanks!"]
    snapshot = [(item["text"], item["media_ids"]) for item in sp.resolved_parts]
    assert fingerprint(snapshot) == before
    assert fingerprint(get_effective_parts_media(db, sp.post, account.conn.id)) == before


def test_an_ordinary_post_keeps_its_leading_mention_on_x(db, account, monkeypatch):
    post = make_post(
        db, account.user, content="@fan hello", status="scheduled",
        social_connection_id=account.conn.id,
    )

    calls, _sp = _publish_scheduled(db, account, monkeypatch, post)

    assert [(c["text"], c["reply_to"]) for c in calls] == [("@fan hello", None)]


def test_a_direct_publish_of_a_reply_strips_part_one_too(db, account, monkeypatch):
    """The other loop (``direct.py``) through the same ``options.x_send_text``."""
    import app.tasks.publisher as publisher
    from tests.factories import make_publish_task

    post = _reply_post(db, account.user, account.conn, content="@fan thanks!")
    task = make_publish_task(
        db, account.user, connection=account.conn, platform="x", post=post,
        status="publishing",
        resolved_parts=[{"text": "@fan thanks!", "media_ids": []}],
        published_part_count=0,
    )
    db.commit()
    calls: list = []
    _fake_x(monkeypatch, calls)
    monkeypatch.setattr("app.services.task_redis.set_publish_result", lambda *a, **kw: None)
    monkeypatch.setattr("app.services.task_redis.clear_publish_task", lambda *a, **kw: None)

    publisher.publish_post_task.apply(
        kwargs={
            "user_id": str(account.user.id),
            "post_id": str(post.id),
            "platform": "x",
            "connection_id": str(account.conn.id),
            "text": "@fan thanks!",
            "publish_task_id": str(task.id),
        }
    )

    assert [(c["text"], c["reply_to"]) for c in calls] == [("thanks!", TARGET)]


# --------------------------------------------------------------------------- #
# The scheduled loop
# --------------------------------------------------------------------------- #
def test_part_one_of_a_reply_is_sent_at_the_target(db, account, monkeypatch):
    import app.tasks.publisher as publisher

    post = _reply_post(db, account.user, account.conn)
    sp = make_scheduled_post(
        db, account.user, post, account.conn,
        scheduled_at=datetime.now(timezone.utc), status="publishing",
    )
    db.commit()
    calls: list = []
    _fake_x(monkeypatch, calls)

    publisher.publish_scheduled_post.apply(args=[str(sp.id)]).get()

    assert len(calls) == 1
    assert calls[0]["reply_to"] == TARGET


def test_a_resumed_chain_keeps_chaining_and_never_re_targets(db, account, monkeypatch):
    """The invariant the one-line loop change must not break.

    The rules refuse a multipart reply upstream (``reply_multipart``) — the
    worker's own ``validate_effective_parts`` call included — so this shape does
    not arise from the product and the pure rule is stubbed out here. What is
    under test is the loop BELOW it: ``reply_to`` is the post's target only
    while nothing of the chain has gone out, and never again after that.
    """
    import app.tasks.publisher as publisher
    from app.services import post_delivery_validation

    monkeypatch.setattr(
        post_delivery_validation, "validate_effective_parts", lambda *a, **kw: None
    )
    post = _reply_post(db, account.user, account.conn, parts=3)
    sp = make_scheduled_post(
        db, account.user, post, account.conn,
        scheduled_at=datetime.now(timezone.utc), status="publishing",
        platform_post_ids=["live-1"], published_part_count=1,
        platform_post_id="live-1",
    )
    sp.resolved_parts = [
        {"text": "thanks!", "media_ids": []},
        {"text": "part 2", "media_ids": []},
        {"text": "part 3", "media_ids": []},
    ]
    db.commit()
    calls: list = []
    _fake_x(monkeypatch, calls)

    publisher.publish_scheduled_post.apply(args=[str(sp.id)]).get()

    assert [c["text"] for c in calls] == ["part 2", "part 3"]
    assert [c["reply_to"] for c in calls] == ["live-1", "new1"]
    assert TARGET not in [c["reply_to"] for c in calls]


def test_a_threads_delivery_of_a_reply_reaches_the_connector_with_its_target(
    db, account, monkeypatch
):
    """A Threads answer is sent as ``reply_to_id`` = the target,
    and its text as written (only X prepends the ``@author``)."""
    import app.tasks.publisher as publisher

    conn = make_threads_connection(db, account.user)
    post = _reply_post(db, account.user, conn)
    sp = make_scheduled_post(
        db, account.user, post, conn,
        scheduled_at=datetime.now(timezone.utc), status="publishing",
    )
    db.commit()
    calls: list = []

    async def fake_publish_to_threads(**kwargs):
        calls.append(kwargs)
        return {"post_id": "th-1", "permalink": "https://threads.net/p/1"}

    monkeypatch.setattr(
        "app.services.connectors.publish_to_threads", fake_publish_to_threads
    )

    publisher.publish_scheduled_post.apply(args=[str(sp.id)]).get()

    assert len(calls) == 1
    assert calls[0]["reply_to_id"] == TARGET and calls[0]["text"] == "thanks!"


def test_an_ordinary_post_still_starts_a_top_level_chain(db, account, monkeypatch):
    """The everywhere-else promise: nothing changes for a post with no target."""
    import app.tasks.publisher as publisher

    post = make_post(
        db, account.user, content="hello", status="scheduled",
        social_connection_id=account.conn.id,
    )
    sp = make_scheduled_post(
        db, account.user, post, account.conn,
        scheduled_at=datetime.now(timezone.utc), status="publishing",
    )
    db.commit()
    calls: list = []
    _fake_x(monkeypatch, calls)

    publisher.publish_scheduled_post.apply(args=[str(sp.id)]).get()

    assert calls[0]["reply_to"] is None


# --------------------------------------------------------------------------- #
# The write-back
# --------------------------------------------------------------------------- #
@pytest.fixture()
def wb(db, monkeypatch):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="111", platform_username="owner")
    return SimpleNamespace(user=user, conn=conn)


def _received(db, conn, pid: str = TARGET, **kw) -> XReceivedReply:
    row = XReceivedReply(
        user_id=conn.user_id,
        social_connection_id=conn.id,
        platform_post_id=pid,
        conversation_id="4000",
        parent_post_id="4000",
        parent_kind="post",
        parent_text="my post",
        root_is_mine=True,
        author_username="fan",
        text="nice one!",
        posted_at=WHEN - timedelta(hours=3),
        **kw,
    )
    db.add(row)
    db.flush()
    return row


def test_a_published_reply_is_filed_as_a_reply_to_its_target(db, wb):
    """Not in ``posts``: that is what makes the received reply read ANSWERED."""
    _received(db, wb.conn)
    post = _reply_post(db, wb.user, wb.conn)
    db.flush()

    written = writeback.record_published_post(
        db, wb.conn, post_id=post.id,
        parts=[("thanks!", None)], tweet_ids=["t9"],
        permalink="https://x.com/owner/status/t9", published_at=WHEN,
    )

    assert written == 1
    assert db.query(XImportedPost).filter(
        XImportedPost.social_connection_id == wb.conn.id
    ).count() == 0
    row = db.query(XImportedReply).filter(
        XImportedReply.social_connection_id == wb.conn.id
    ).one()
    assert row.platform_post_id == "t9"
    assert row.parent_post_id == TARGET
    assert row.text == "thanks!"
    assert row.provisional is True
    assert row.is_self_thread is False, "answering someone, not continuing a thread"
    assert row.parent_author_username == "fan"


def test_the_received_reply_now_reads_as_answered(db, wb):
    """``unanswered_clause`` — no paid re-import needed."""
    received = _received(db, wb.conn)
    post = _reply_post(db, wb.user, wb.conn)
    db.flush()

    def _unanswered() -> int:
        return (
            db.query(XReceivedReply.id)
            .filter(
                XReceivedReply.id == received.id,
                received_read.unanswered_clause(wb.conn.id),
            )
            .count()
        )

    assert _unanswered() == 1

    writeback.record_published_post(
        db, wb.conn, post_id=post.id,
        parts=[("thanks!", None)], tweet_ids=["t9"],
        permalink="https://x.com/owner/status/t9", published_at=WHEN,
    )

    assert _unanswered() == 0


def test_an_ordinary_published_post_still_lands_in_the_posts_stream(db, wb):
    post = make_post(db, wb.user, content="hello", social_connection_id=wb.conn.id)
    db.flush()

    written = writeback.record_published_post(
        db, wb.conn, post_id=post.id,
        parts=[("hello", None)], tweet_ids=["t1"],
        permalink="https://x.com/owner/status/t1", published_at=WHEN,
    )

    assert written == 1
    assert db.query(XImportedPost).filter(
        XImportedPost.social_connection_id == wb.conn.id
    ).one().platform_post_id == "t1"
    assert db.query(XImportedReply).filter(
        XImportedReply.social_connection_id == wb.conn.id
    ).count() == 0


def test_the_reply_write_back_still_never_raises(db, wb, monkeypatch):
    post = _reply_post(db, wb.user, wb.conn)
    db.flush()

    def boom(*args, **kwargs):
        raise RuntimeError("archive is down")

    monkeypatch.setattr(writeback.ingest, "_insert_batch", boom)

    assert writeback.record_published_post(
        db, wb.conn, post_id=post.id,
        parts=[("thanks!", None)], tweet_ids=["t9"],
        permalink=None, published_at=WHEN,
    ) == 0
