"""`publish_scheduled_post` posting a thread as a real X reply chain.

A thread is N separate API calls, not one: part 1 posts standalone and every later part must
carry `reply_to` = the id the *previous* call returned, or the parts land as orphan tweets.
The task therefore records its progress on the `ScheduledPost` row itself
(`platform_post_ids` + `published_part_count`), which is what lets a retry after a mid-thread
crash resume from the cursor instead of double-posting the parts that are already live.

Only `publish_to_x` is faked — the task, the session and the rows are real.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_post_segment,
    make_scheduled_post,
    make_x_connection,
)


# ─── Publisher reply chain (DB-backed) ───────────────────────────────────────


@pytest.fixture()
def thread_setup(db, test_user):
    """A 3-part X thread (Post + 2 segments) + a publishing ScheduledPost."""
    # Publishing costs an credit on Free, and these tests are about delivery
    # mechanics, not billing — without a balance every one of them would fail at
    # the credit hold and prove nothing about the thing it is named after.
    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(
        db,
        test_user,
        content="part 1",
        status="draft",
        social_connection_id=conn.id,
        is_thread=True,
    )
    make_post_segment(db, post, position=1, content="part 2")
    make_post_segment(db, post, position=2, content="part 3")
    sp = make_scheduled_post(
        db,
        test_user,
        post,
        conn,
        scheduled_at=datetime.now(timezone.utc),
        status="publishing",
    )
    return SimpleNamespace(conn=conn, post=post, sp=sp)


def test_publish_thread_chain(db, thread_setup, monkeypatch):
    """All 3 parts publish in order, each replying to the previous."""
    import app.tasks.publisher as publisher

    calls = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        n = len(calls)
        return {"tweet_id": f"id{n}", "permalink": f"https://x.com/tester/status/id{n}"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)

    publisher.publish_scheduled_post.apply(args=[str(thread_setup.sp.id)])

    # 3 calls, reply_to chains id1 -> id2.
    assert len(calls) == 3
    assert calls[0]["reply_to"] is None
    assert calls[1]["reply_to"] == "id1"
    assert calls[2]["reply_to"] == "id2"
    # Only the first part carries the real post_id (for media); later parts None.
    assert calls[0]["post_id"] == thread_setup.post.id
    assert calls[1]["post_id"] is None

    db.expire_all()
    sp = db.query(ScheduledPost).filter(ScheduledPost.id == thread_setup.sp.id).first()
    assert sp.status == "published"
    assert sp.platform_post_ids == ["id1", "id2", "id3"]
    assert sp.published_part_count == 3
    assert sp.platform_post_id == "id1"  # legacy column mirrors part 1


def test_publish_thread_resumes_from_cursor(db, thread_setup, monkeypatch):
    """A retry resumes from published_part_count and does not re-post earlier parts."""
    import app.tasks.publisher as publisher

    # Simulate part 1 already published in a prior (crashed) attempt.
    thread_setup.sp.published_part_count = 1
    thread_setup.sp.platform_post_ids = ["id1"]
    thread_setup.sp.platform_post_id = "id1"
    db.flush()

    calls = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        n = len(calls)
        return {"tweet_id": f"resumed{n}", "permalink": "https://x.com/tester/status/x"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)

    publisher.publish_scheduled_post.apply(args=[str(thread_setup.sp.id)])

    # Only parts 2 and 3 publish; part 2 replies to the already-live id1.
    assert len(calls) == 2
    assert calls[0]["reply_to"] == "id1"
    assert calls[0]["text"] == "part 2"

    db.expire_all()
    sp = db.query(ScheduledPost).filter(ScheduledPost.id == thread_setup.sp.id).first()
    assert sp.status == "published"
    assert sp.platform_post_ids == ["id1", "resumed1", "resumed2"]
    assert sp.published_part_count == 3


# ─── Delivery snapshot (`resolved_parts`) ────────────────────────────────────
#
# The snapshot exists so a mid-chain retry can't reply an edited tail onto parts
# that are already live under a shifted index. It is scoped to exactly that: the
# published PREFIX is frozen, the unpublished tail is not — otherwise a failed row
# the user fixed and retried republishes the copy that failed.


def test_publish_rearmed_row_delivers_current_copy_over_a_stale_snapshot(
    db, test_user, monkeypatch
):
    """Nothing live (published_part_count == 0) → the edited post wins, and is re-frozen."""
    import app.tasks.publisher as publisher

    # Builds its own user/connection rather than using `thread_setup`, so it needs
    # its own balance — publishing costs a credit on Free.
    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(
        db,
        test_user,
        content="new copy",
        status="draft",
        social_connection_id=conn.id,
    )
    sp = make_scheduled_post(
        db,
        test_user,
        post,
        conn,
        scheduled_at=datetime.now(timezone.utc),
        status="publishing",
        resolved_parts=[{"text": "old copy", "media_ids": []}],
    )

    calls = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {"tweet_id": "id1", "permalink": "https://x.com/tester/status/id1"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)

    publisher.publish_scheduled_post.apply(args=[str(sp.id)])

    assert len(calls) == 1
    assert calls[0]["text"] == "new copy"

    db.expire_all()
    fresh = db.query(ScheduledPost).filter(ScheduledPost.id == sp.id).first()
    assert fresh.status == "published"
    assert fresh.resolved_parts == [{"text": "new copy", "media_ids": []}]


def test_publish_keeps_the_published_prefix_and_sends_the_edited_tail(
    db, thread_setup, monkeypatch
):
    """Part 1 live → its frozen text stays on record and is never re-posted, but
    the UNPUBLISHED tail comes from the post as it is now.

    The snapshot's job is to stop an edited tail being replied onto a live part
    under a shifted index — not to freeze the whole plan. Frozen end to end, a
    thread that died on part 2 re-sent the same rejected part 2 forever, however
    many times the user did what the failure alert asked and fixed it. The
    already-posted prefix is what keeps the chain numbered correctly.

    (A current version with no unpublished tail left settles as published without
    re-sending anything — see tests/test_publisher_delivery_recovery.py.)
    """
    import app.tasks.publisher as publisher

    frozen = [
        {"text": "Frozen one", "media_ids": []},
        {"text": "Frozen two", "media_ids": []},
    ]
    thread_setup.sp.published_part_count = 1
    thread_setup.sp.platform_post_ids = ["a"]
    thread_setup.sp.platform_post_id = "a"
    thread_setup.sp.resolved_parts = frozen
    db.flush()

    calls = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {
            "tweet_id": f"id{len(calls) + 1}",
            "permalink": "https://x.com/tester/status/id2",
        }

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)

    publisher.publish_scheduled_post.apply(args=[str(thread_setup.sp.id)])

    # The post's current parts 2 and 3, replying to the id that is really live.
    assert [c["text"] for c in calls] == ["part 2", "part 3"]
    assert calls[0]["reply_to"] == "a"

    db.expire_all()
    sp = db.query(ScheduledPost).filter(ScheduledPost.id == thread_setup.sp.id).first()
    assert sp.status == "published"
    # Part 1 on record is still what actually went out.
    assert [p["text"] for p in sp.resolved_parts] == [
        "Frozen one", "part 2", "part 3",
    ]
