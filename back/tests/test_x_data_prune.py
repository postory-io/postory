"""A refresh removes the posts the user deleted on X (``x_data/prune.py``).

A stored row whose numeric id lies inside the stretch a walk
actually saw, but which X did not return, is deleted on the first miss. The
harness is ``tests/support/x_data_walk.py``; ids here are numeric on purpose —
the walk tests' ``"a1"``-style ids are not snowflakes and never prune.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.x_import import XImportedPost
from app.models.x_received_reply import XReceivedReply, XReplyAnchor
from app.services.x_data import execute, ingest, pages, prune, read, runs
from app.services.x_data.pages import Page, WalkResult
from app.services.x_data.run_state import XDataRunCancelled
from tests.support.x_data_walk import (  # noqa: F401 — `ctx`, `posts_only` are fixtures
    ctx,
    install_pages,
    page,
    posts_only,
    refresh_run,
    tweet,
)

pytestmark = pytest.mark.usefixtures("posts_only")

_NOW = datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
async def _store_posts(db, connection, ids):
    await ingest.ingest_items(db, connection, stream="posts", items=[tweet(i) for i in ids])


def _post_ids(db, connection) -> set[str]:
    return {
        r.platform_post_id
        for r in db.query(XImportedPost.platform_post_id).filter_by(
            social_connection_id=connection.id
        )
    }


async def _refresh(db, user, connection):
    run = refresh_run(db, connection, user)
    await execute.run_x_data_run(db, run.id)
    db.refresh(run)
    return run


def _received(db, connection, pid: str, *, parent: str, **kw) -> XReceivedReply:
    row = XReceivedReply(
        user_id=connection.user_id, social_connection_id=connection.id,
        platform_post_id=pid, conversation_id=parent, parent_post_id=parent,
        parent_kind="post", root_is_mine=True, author_id="900",
        author_username="fan", text=f"reply {pid}", posted_at=_NOW - timedelta(hours=2),
        **kw,
    )
    db.add(row)
    db.commit()
    return row


def _anchor(db, connection, tweet_id: str, kind: str = "post") -> None:
    db.add(XReplyAnchor(
        user_id=connection.user_id, social_connection_id=connection.id,
        tweet_id=tweet_id, kind=kind, conversation_id=tweet_id,
    ))
    db.commit()


def _anchor_ids(db, connection) -> set[str]:
    return {
        r.tweet_id
        for r in db.query(XReplyAnchor.tweet_id).filter_by(social_connection_id=connection.id)
    }


# --------------------------------------------------------------------------- #
# The window
# --------------------------------------------------------------------------- #
async def test_an_unseen_row_inside_the_window_is_deleted_and_the_edges_are_kept(
    db, monkeypatch, ctx
):
    user, connection = ctx
    # 150 is inside [100, 300] and X no longer shows it. 50 sits below the
    # oldest id the walk saw, which a stalled cursor proves nothing about, and
    # a `upe:` stub is no snowflake at all: both stay. 1000 is above the newest id the walk saw but minted long before the
    # walk started: the walk read the head, so X would have shown it — it goes.
    await _store_posts(db, connection, ["300", "250", "150", "1000", "50", "upe:legacy1"])
    install_pages(monkeypatch, {"posts": [
        page(0, ["300", "250"], "c1"),
        page(1, ["200", "100"], None),
        WalkResult(pages=2, stop_reason="cursor_stalled"),
    ]})

    run = await _refresh(db, user, connection)

    assert run.status == "completed"
    assert _post_ids(db, connection) == {"300", "250", "200", "100", "50", "upe:legacy1"}
    assert run.result_json["posts"]["removed"] == 2
    listed = read.serialize_run(run)
    assert listed["removed_posts"] == 2 and listed["removed_replies"] == 0


async def test_a_deleted_newest_post_above_the_head_goes_and_a_fresh_one_stays(
    db, monkeypatch, ctx
):
    """The MCP test post deleted on X stayed in the archive: it was
    the newest row, above every id the walk saw. A tweet published inside
    ``HEAD_GRACE`` of the walk may not be on the timeline yet and stays."""
    user, connection = ctx
    now = datetime.now(timezone.utc)
    deleted = str(prune.snowflake_at(now - timedelta(hours=20)) + 7)
    fresh = str(prune.snowflake_at(now - timedelta(minutes=2)) + 7)
    shown = str(prune.snowflake_at(now - timedelta(days=4)) + 7)
    older = str(prune.snowflake_at(now - timedelta(days=9)) + 7)
    await _store_posts(db, connection, [fresh, deleted, shown, older])
    install_pages(monkeypatch, {"posts": [
        page(0, [shown, older], None),
        WalkResult(pages=1, stop_reason="no_cursor"),
    ]})

    run = await _refresh(db, user, connection)

    assert _post_ids(db, connection) == {fresh, shown, older}
    assert run.result_json["posts"]["removed"] == 1


async def test_a_feed_end_prunes_down_to_the_window_floor(db, monkeypatch, ctx):
    """X showed posts back to 12-05 and then an empty page; 22 rows the author
    deleted (11-06..11-11, imported and Postory-published) sat below the
    oldest post seen and stayed. A proven feed
    end reaches down to the refresh window's start; a row older than the
    window stays, and a walk that proved no floor prunes only its stretch."""
    user, connection = ctx
    monkeypatch.setattr(execute, "REFRESH_DAYS", 90)  # the harness reads 100 years
    now = datetime.now(timezone.utc)

    def sf(days: float) -> str:
        return str(prune.snowflake_at(now - timedelta(days=days)) + 7)

    def dated(pid: str, days: float) -> dict:
        return tweet(pid, timestamp=(now - timedelta(days=days)).isoformat())

    shown, deleted, ancient = sf(3), sf(30), sf(200)
    await ingest.ingest_items(db, connection, stream="posts", items=[
        dated(shown, 3), dated(deleted, 30), dated(ancient, 200),
    ])
    install_pages(monkeypatch, {"posts": [
        Page(index=0, items=[dated(shown, 3)], ids={shown}, next_cursor=None),
        WalkResult(pages=1, stop_reason="empty_page"),
    ]})

    run = await _refresh(db, user, connection)

    assert _post_ids(db, connection) == {shown, ancient}
    assert run.result_json["posts"]["removed"] == 1


async def test_a_capped_walk_keeps_rows_below_its_stretch(db, monkeypatch, ctx):
    user, connection = ctx
    now = datetime.now(timezone.utc)
    shown = str(prune.snowflake_at(now - timedelta(days=3)) + 7)
    older = str(prune.snowflake_at(now - timedelta(days=30)) + 7)
    await ingest.ingest_items(db, connection, stream="posts", items=[
        tweet(shown, timestamp=(now - timedelta(days=3)).isoformat()),
        tweet(older, timestamp=(now - timedelta(days=30)).isoformat()),
    ])
    install_pages(monkeypatch, {"posts": [
        Page(index=0, items=[tweet(shown, timestamp=(now - timedelta(days=3)).isoformat())], ids={shown},
             next_cursor="c1"),
        WalkResult(pages=1, status="partial", stop_reason="transport"),
    ]})

    await _refresh(db, user, connection)

    assert _post_ids(db, connection) == {shown, older}


async def test_the_pinned_post_counts_as_seen(db, monkeypatch, ctx):
    user, connection = ctx
    await _store_posts(db, connection, ["300", "150", "100"])
    pinned = Page(index=0, items=[tweet("300"), tweet("100")], ids={"300", "100"},
                  next_cursor=None, pinned_id="150")
    install_pages(monkeypatch, {"posts": [pinned, WalkResult(pages=1, stop_reason="no_cursor")]})

    run = await _refresh(db, user, connection)

    assert _post_ids(db, connection) == {"300", "150", "100"}
    assert run.result_json["posts"]["removed"] == 0


async def test_a_page_with_no_own_item_does_not_widen_the_window(db, monkeypatch, ctx):
    user, connection = ctx
    await _store_posts(db, connection, ["300", "250", "150"])
    install_pages(monkeypatch, {"posts": [
        page(0, ["300", "250"], "c1"),
        # A page of reposts only: nothing own, so `low` stays at 250.
        Page(index=1, items=[], ids={"901", "902"}, next_cursor=None),
        # A stalled cursor proves no floor (a feed end would: the test above).
        WalkResult(pages=2, stop_reason="cursor_stalled"),
    ]})

    run = await _refresh(db, user, connection)

    assert _post_ids(db, connection) == {"300", "250", "150"}
    assert run.result_json["posts"]["removed"] == 0


def test_the_entry_floor_keeps_rows_below_where_the_page_really_ends():
    """A self-thread root is shown as context of a module sorted by its newest
    tweet, so the page's oldest own id can sit far below the page's end."""
    window = prune.SeenWindow("posts")
    window.add_page(Page(index=0, items=[tweet("300"), tweet("200"), tweet("50")],
                         ids={"300", "200", "50", "310"}, next_cursor=None, floor_id=200))
    assert (window.low, window.high) == (200, 300)


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #
async def test_an_empty_seen_set_refuses(db, ctx):
    user, connection = ctx
    await _store_posts(db, connection, ["300", "150"])
    run = refresh_run(db, connection, user)
    window = prune.SeenWindow("posts", seen=set(), high=400, low=100)

    assert prune.remove_missing(db, connection, "posts", run, window) == 0
    assert _post_ids(db, connection) == {"300", "150"}


async def test_a_run_no_longer_active_under_the_fence_changes_nothing(db, ctx):
    user, connection = ctx
    await _store_posts(db, connection, ["300", "150", "100"])
    run = refresh_run(db, connection, user)
    runs.request_cancel(db, run)  # a pending run lands cancelled at once
    stamp = datetime(2026, 9, 1, tzinfo=timezone.utc)
    connection.voice_refreshed_at = stamp
    db.commit()
    window = prune.SeenWindow("posts")
    window.add_page(page(0, ["300", "100"], None))

    with pytest.raises(XDataRunCancelled):
        prune.remove_missing(db, connection, "posts", run, window)

    assert _post_ids(db, connection) == {"300", "150", "100"}
    db.refresh(connection)
    assert connection.voice_refreshed_at == stamp


async def test_a_cancelled_walk_prunes_nothing(db, monkeypatch, ctx):
    user, connection = ctx
    await _store_posts(db, connection, ["300", "150", "100"])
    holder: dict = {}

    def fake_iter(stream, user_id, *, cursor=None, max_requests=200, client=None, **_kw):
        async def gen():
            yield page(0, ["300", "100"], "c1")
            runs.request_cancel(db, holder["run"])
            yield page(1, ["90"], None)
            yield WalkResult(pages=2, stop_reason="no_cursor")

        return gen()

    monkeypatch.setattr(execute.pages, "iter_timeline_pages", fake_iter)
    run = refresh_run(db, connection, user)
    holder["run"] = run

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "cancelled"
    assert "150" in _post_ids(db, connection)
    assert "removed" not in (run.result_json or {}).get("posts", {})
    assert read.serialize_run(run)["removed_posts"] == 0


async def test_a_partial_walk_prunes_only_the_pages_it_saved(db, monkeypatch, ctx):
    user, connection = ctx
    # 260 is inside page 0's stretch; 150 would have been on the page that failed.
    await _store_posts(db, connection, ["300", "260", "250", "150"])
    install_pages(monkeypatch, {"posts": [
        page(0, ["300", "250"], "c1"),
        WalkResult(pages=1, status="partial", stop_reason="transport"),
    ]})

    run = await _refresh(db, user, connection)

    assert run.result_json["posts"]["status"] == "partial"
    assert _post_ids(db, connection) == {"300", "250", "150"}
    assert run.result_json["posts"]["removed"] == 1


# --------------------------------------------------------------------------- #
# Side effects
# --------------------------------------------------------------------------- #
async def test_removing_a_post_clears_what_points_at_it(db, monkeypatch, ctx):
    user, connection = ctx
    await _store_posts(db, connection, ["300", "150", "100"])
    connection.voice_refreshed_at = datetime(2026, 9, 1, tzinfo=timezone.utc)
    connection.last_posts = [{"id": "300", "text": "a"}, {"id": "150", "text": "b"}]
    db.commit()
    _anchor(db, connection, "150")
    _anchor(db, connection, "300")
    earlier = datetime(2026, 9, 2, tzinfo=timezone.utc)
    hanging = _received(db, connection, "7001", parent="150")
    already = _received(db, connection, "7002", parent="150", unavailable_at=earlier)
    elsewhere = _received(db, connection, "7003", parent="300")
    install_pages(monkeypatch, {"posts": [
        page(0, ["300", "100"], None), WalkResult(pages=1, stop_reason="no_cursor"),
    ]})

    run = await _refresh(db, user, connection)

    assert run.result_json["posts"]["removed"] == 1
    db.refresh(connection)
    assert connection.voice_refreshed_at is None
    assert [p["id"] for p in connection.last_posts] == ["300"]
    assert _anchor_ids(db, connection) == {"300"}
    for row in (hanging, already, elsewhere):
        db.refresh(row)
    assert hanging.unavailable_at is not None
    assert already.unavailable_at == earlier, "an earlier stamp is kept"
    assert elsewhere.unavailable_at is None


# --------------------------------------------------------------------------- #
# Surface
# --------------------------------------------------------------------------- #
def test_serialize_run_reads_removed_off_result_json(db, ctx):
    user, connection = ctx
    run = refresh_run(db, connection, user)
    run.result_json = {**(run.result_json or {}),
                       "posts": {"removed": 3}, "replies": {"removed": 2, "new": 1}}
    listed = read.serialize_run(run)
    assert (listed["removed_posts"], listed["removed_replies"]) == (3, 2)
    run.result_json = {"posts": {"new": 1}, "replies": "junk"}
    listed = read.serialize_run(run)
    assert (listed["removed_posts"], listed["removed_replies"]) == (0, 0)
