"""The archive write-back: what Postory publishes lands in the archive at once.

Plan §12. Four invariants, and nothing here checks anything else:

* a published thread becomes ONE post row plus its self-thread reply rows, all
  flagged ``provisional`` — zero metrics, no vector, our own media links;
* the write-back path is **insert-only**. A second write-back, a repair, or a
  write-back that arrives after the provider already upgraded the row changes
  nothing at all, and never flips ``provisional`` in either direction;
* only PROVIDER ingestion upgrades a provisional row, in place, clearing the
  flag — and an upgrade is counted separately from ``new``;
* a refresh carries on past a head page of Postory-published rows.

The write-back never raises by contract (the ``charge_publish_credit`` rule: the
post is already live, so bookkeeping must never report it as failed), and the
last test is the one that pins that.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.models.x_import import XImportedPost, XImportedReply
from app.services.x_data import ingest, writeback
from app.services.x_data.pages import WalkResult
from tests.factories import make_user, make_x_connection
from tests.support.x_data_walk import (  # noqa: F401 — `ctx`, `posts_only` are fixtures
    EMBED_DIM,
    ctx,
    install_pages,
    page,
    posts_only,
    refresh_run,
    tweet,
)

WHEN = datetime(2026, 9, 12, 10, 0, tzinfo=timezone.utc)
THREAD = [("part one", None), ("part two", None), ("part three", None)]
IDS = ["t1", "t2", "t3"]
PERMALINK = "https://x.com/me_user/status/t1"


# --------------------------------------------------------------------------- #
# Harness
# --------------------------------------------------------------------------- #
@pytest.fixture()
def wb(db, monkeypatch):
    """A user, an X connection, a stubbed embedder and a stubbed follow-up task."""
    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="111222333", platform_username="me_user"
    )

    async def fake_aembed(inputs):
        return [[0.1] * EMBED_DIM for _ in inputs]

    from app.services import post_embeddings as pe_mod

    monkeypatch.setattr(pe_mod, "_aembed", fake_aembed)
    return SimpleNamespace(user=user, connection=connection)


def _write_thread(db, connection, *, post_id=None) -> int:
    return writeback.record_published_post(
        db,
        connection,
        post_id=post_id,
        parts=THREAD,
        tweet_ids=IDS,
        permalink=PERMALINK,
        published_at=WHEN,
    )


def _reply_item(tweet_id: str, parent_id: str, *, likes: int, text: str) -> dict:
    """A parser-shaped reply, as the provider's own pass would deliver it."""
    item = tweet(tweet_id, text=text, likes=likes)
    item["parent"] = {
        "id": parent_id,
        "text": "the parent's own words",
        "timestamp": "2026-09-12T10:00:00+00:00",
        "author_username": "me_user",
    }
    item["conversation_id"] = IDS[0]
    return item


async def _provider_pass(db, connection, *, likes: int) -> tuple:
    """The provider's version of the same three ids: real metrics, real vectors."""
    posts = await ingest.ingest_items(
        db, connection, stream="posts",
        items=[tweet(IDS[0], text="part one", likes=likes)],
    )
    replies = await ingest.ingest_items(
        db, connection, stream="replies",
        items=[
            _reply_item(IDS[1], IDS[0], likes=likes, text="part two"),
            _reply_item(IDS[2], IDS[1], likes=likes, text="part three"),
        ],
    )
    return posts, replies


def _rows(db, connection):
    post = (
        db.query(XImportedPost)
        .filter(XImportedPost.social_connection_id == connection.id)
        .one()
    )
    replies = (
        db.query(XImportedReply)
        .filter(XImportedReply.social_connection_id == connection.id)
        .order_by(XImportedReply.platform_post_id)
        .all()
    )
    return post, replies


# --------------------------------------------------------------------------- #
# The write
# --------------------------------------------------------------------------- #
async def test_a_published_thread_lands_as_a_post_and_two_self_thread_replies(db, wb):
    written = _write_thread(db, wb.connection)

    assert written == 3
    post, replies = _rows(db, wb.connection)
    assert post.platform_post_id == "t1"
    assert post.text == "part one"
    assert post.permalink == PERMALINK
    assert post.posted_at == WHEN
    assert post.provisional is True
    assert (post.likes, post.views, post.reposts) == (0, 0, 0), "no metrics exist yet"
    assert post.media_type == "TEXT"

    assert [r.platform_post_id for r in replies] == ["t2", "t3"]
    assert [r.parent_post_id for r in replies] == ["t1", "t2"]
    assert [r.text for r in replies] == ["part two", "part three"]
    assert all(r.provisional for r in replies)
    assert all(r.is_self_thread for r in replies), "a thread continuation, not a reply"
    assert all(r.parent_author_username == "me_user" for r in replies)
    assert [r.is_nested for r in replies] == [False, True], "part 3 answers a reply"


async def test_a_partial_thread_is_left_to_the_next_import(db, wb):
    """Two ids for three parts: half a thread's rows would read as a whole one."""
    written = writeback.record_published_post(
        db, wb.connection, post_id=None, parts=THREAD,
        tweet_ids=IDS[:2], permalink=PERMALINK, published_at=WHEN,
    )

    assert written == 0
    assert db.query(XImportedPost).count() == 0
    assert db.query(XImportedReply).count() == 0


async def test_a_non_x_connection_is_a_no_op(db, wb):
    wb.connection.platform = "threads"

    assert _write_thread(db, wb.connection) == 0
    assert db.query(XImportedPost).count() == 0


# --------------------------------------------------------------------------- #
# The provider upgrade
# --------------------------------------------------------------------------- #
async def test_the_provider_pass_upgrades_the_provisional_rows_and_bills_nothing(db, wb):
    _write_thread(db, wb.connection)

    posts, replies = await _provider_pass(db, wb.connection, likes=5)

    assert (posts.new, posts.upgraded) == (0, 1)
    assert (replies.new, replies.upgraded) == (0, 2)
    assert posts.new + replies.new == 0, "an upgrade is never billed — `new` is the meter"
    assert posts.upgraded + replies.upgraded == 3

    post, reply_rows = _rows(db, wb.connection)
    assert post.provisional is False
    assert post.likes == 5
    assert all(r.provisional is False and r.likes == 5 for r in reply_rows)
    assert all(r.parent_text == "the parent's own words" for r in reply_rows)
    assert db.query(XImportedPost).count() == 1, "upgraded in place, not duplicated"
    assert db.query(XImportedReply).count() == 2


async def test_a_non_provisional_row_is_untouched_with_rewrite_off(db, wb):
    """The guarantee a `DO UPDATE` had to keep: an import still never rewrites."""
    first = await ingest.ingest_items(
        db, wb.connection, stream="posts", items=[tweet(IDS[0], likes=5)]
    )
    assert (first.new, first.upgraded) == (1, 0)

    # Through the front door: the id is known now, so the row is never offered.
    again = await ingest.ingest_items(
        db, wb.connection, stream="posts", items=[tweet(IDS[0], likes=99)]
    )
    assert (again.new, again.upgraded) == (0, 0)

    # And through the back door, bypassing the known-id filter, so the statement
    # itself is what refuses: `ON CONFLICT DO UPDATE ... WHERE provisional`.
    counts = ingest._insert_batch(
        db, wb.connection, stream="posts",
        batch=ingest._rows_for("posts", [tweet(IDS[0], likes=99)], wb.connection),
        run_id=None, rewrite=False,
    )
    assert (counts.new, counts.upgraded) == (0, 0)
    post, _replies = _rows(db, wb.connection)
    assert post.likes == 5, "the provider's row stands"
    assert post.provisional is False


# --------------------------------------------------------------------------- #
# Insert-only
# --------------------------------------------------------------------------- #
async def test_a_second_write_back_of_the_same_thread_changes_nothing(db, wb):
    _write_thread(db, wb.connection)
    post, _replies = _rows(db, wb.connection)
    created_at = post.created_at

    assert _write_thread(db, wb.connection) == 0
    assert db.query(XImportedPost).count() == 1
    assert db.query(XImportedReply).count() == 2
    post, replies = _rows(db, wb.connection)
    assert post.created_at == created_at
    assert post.provisional is True
    assert all(r.provisional for r in replies)


async def test_a_write_back_after_the_provider_upgrade_leaves_the_row_intact(db, wb):
    """The R4-001 rule: insert-only, so a late write-back cannot un-upgrade a row."""
    _write_thread(db, wb.connection)
    await _provider_pass(db, wb.connection, likes=5)

    assert _write_thread(db, wb.connection) == 0

    post, replies = _rows(db, wb.connection)
    assert post.provisional is False, "only provider ingestion moves the flag"
    assert post.likes == 5
    assert all(r.provisional is False and r.likes == 5 for r in replies)


async def test_a_lost_reply_row_is_repaired_from_the_publish_task(db, wb):
    """The repair path: `record_from_task`, off the row's own snapshot and ids."""
    _write_thread(db, wb.connection)
    db.query(XImportedReply).filter(
        XImportedReply.platform_post_id == IDS[2]
    ).delete(synchronize_session=False)
    db.commit()
    assert db.query(XImportedReply).count() == 1

    publish_task = SimpleNamespace(
        id="pt-1",
        post_id=None,
        social_connection_id=wb.connection.id,
        platform="x",
        platform_post_url=PERMALINK,
        completed_at=WHEN,
        published_part_count=3,
        platform_post_ids=list(IDS),
        resolved_parts=[{"text": text, "media_ids": []} for text, _ in THREAD],
    )

    assert writeback.record_from_task(db, publish_task) == 1, "only the missing row"

    _post, replies = _rows(db, wb.connection)
    assert [r.platform_post_id for r in replies] == ["t2", "t3"]
    assert all(r.provisional for r in replies)

    # And the provider still upgrades all three, still billing nothing.
    posts, reply_counts = await _provider_pass(db, wb.connection, likes=7)
    assert (posts.new, reply_counts.new) == (0, 0)
    assert posts.upgraded + reply_counts.upgraded == 3
    _post, replies = _rows(db, wb.connection)
    assert all(r.provisional is False for r in replies)


async def test_a_raising_write_back_never_propagates(db, wb, monkeypatch):
    """The publish is already live: bookkeeping may fail, quietly and alone."""
    def boom(*args, **kwargs):
        raise RuntimeError("archive is on fire")

    monkeypatch.setattr(ingest, "_insert_batch", boom)

    assert _write_thread(db, wb.connection) == 0
    # The session was rolled back rather than left poisoned.
    assert db.query(XImportedPost).count() == 0


# --------------------------------------------------------------------------- #
# The walk
# --------------------------------------------------------------------------- #
async def test_a_refresh_walks_past_an_upgrade_only_page(db, monkeypatch, ctx, posts_only):
    """A head page of Postory-published rows is progress: the refresh reaches
    the older rows behind it and the posts the user published elsewhere."""
    user, connection = ctx
    writeback.record_published_post(
        db, connection, post_id=None,
        parts=[("part one", None), ("part two", None)],
        tweet_ids=["w1", "w2"], permalink=None, published_at=WHEN,
    )
    install_pages(
        monkeypatch,
        {
            "posts": [
                page(0, ["w1"], "c1"),   # the provisional row, now from X
                page(1, ["n2"], None),   # genuinely new, behind it
                WalkResult(pages=2, stop_reason="no_cursor"),
            ]
        },
    )
    run = refresh_run(db, connection, user)

    from app.services.x_data import execute

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.pages_posts == 2, "the upgrade page must not stop the walk"
    assert run.new_posts == 1, "only the row behind it is new"
    upgraded = (
        db.query(XImportedPost)
        .filter(
            XImportedPost.social_connection_id == connection.id,
            XImportedPost.platform_post_id == "w1",
        )
        .one()
    )
    assert upgraded.provisional is False


# --------------------------------------------------------------------------- #
# What a reader sees
# --------------------------------------------------------------------------- #
async def test_the_serialisers_flag_a_provisional_row_and_only_that_row(db, wb):
    """An agent reading the archive must know metrics and media are placeholders."""
    from app.services.x_data.read import serialize_post, serialize_reply

    _write_thread(db, wb.connection)
    post, replies = _rows(db, wb.connection)
    assert serialize_post(post)["provisional"] is True
    assert serialize_reply(replies[0])["provisional"] is True

    await _provider_pass(db, wb.connection, likes=5)
    post, replies = _rows(db, wb.connection)
    assert "provisional" not in serialize_post(post), "absent, never `false`"
    assert "provisional" not in serialize_reply(replies[0])


# --------------------------------------------------------------------------- #
# A first comment answers part 1, not the part before it
# --------------------------------------------------------------------------- #
async def test_a_first_comment_is_archived_as_a_reply_to_part_one(db, wb):
    from app.services.post_plan import PlannedPart

    parts = [
        PlannedPart("part one", None),
        PlannedPart("part two", None),
        PlannedPart("the comment", [], kind="comment", reply_to="root"),
    ]

    written = writeback.record_published_post(
        db, wb.connection, post_id=None, parts=parts, tweet_ids=IDS,
        permalink=PERMALINK, published_at=WHEN,
    )

    assert written == 3
    _post, replies = _rows(db, wb.connection)
    assert [r.platform_post_id for r in replies] == ["t2", "t3"]
    assert [r.parent_post_id for r in replies] == ["t1", "t1"]
    assert [r.parent_text for r in replies] == ["part one", "part one"]
    assert [r.is_nested for r in replies] == [False, False]


async def test_the_repair_path_keeps_the_comments_root_parent(db, wb):
    publish_task = SimpleNamespace(
        id="pt-2", post_id=None, social_connection_id=wb.connection.id, platform="x",
        platform_post_url=PERMALINK, completed_at=WHEN, published_part_count=3,
        platform_post_ids=list(IDS),
        resolved_parts=[
            {"text": "part one", "media_ids": []},
            {"text": "part two", "media_ids": []},
            {"text": "the comment", "media_ids": [], "kind": "comment", "reply_to": "root"},
        ],
    )

    assert writeback.record_from_task(db, publish_task) == 3

    _post, replies = _rows(db, wb.connection)
    assert [r.parent_post_id for r in replies] == ["t1", "t1"]
