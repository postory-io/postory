"""The refresh's windowed walk (``x_data/metrics_refresh.py``): counts, not content.

* a stored row keeps its text and gets the provider's counts, and its
  ``metrics_as_of`` moves to this run;
* a placeholder in the window is upgraded in full, as every walk upgrades it,
  and is not billed as a re-read;
* a row older than the window is left alone; only a page whose NEWEST item is
  past the window ends the walk — one old item beside new ones does not;
* an id met twice in one walk is counted once, and a row inserted or upgraded
  this walk is never also counted as re-read;
* a re-read is never billed: a refresh costs its flat price.

Harness: ``tests/support/x_data_walk.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.x_import import XImportedPost
from app.services.x_data import execute, metrics_refresh, pricing, runs
from app.services.x_data.pages import Page, WalkResult
from app.services.x_import_items import metrics_as_of
from tests.support.x_data_walk import (  # noqa: F401 — `ctx` is a fixture
    ctx,
    install_pages,
    posts_only,
    tweet,
)

pytestmark = pytest.mark.db


def _stored(db, connection, post_id, posted_at, *, text, provisional=False, **metrics):
    row = XImportedPost(
        user_id=connection.user_id,
        social_connection_id=connection.id,
        platform_post_id=post_id,
        text=text,
        posted_at=posted_at,
        permalink=f"https://x.com/me_user/status/{post_id}",
        provisional=provisional,
        created_at=posted_at + timedelta(minutes=5),
        **metrics,
    )
    db.add(row)
    db.flush()
    return row


def _page(index, items, cursor):
    return Page(index=index, items=items, ids={i["id"] for i in items}, next_cursor=cursor)


@pytest.fixture(autouse=True)
def _seven_day_window(monkeypatch, ctx, posts_only):
    """A refresh's window is ``execute.REFRESH_DAYS``; these fixtures are 7 days."""
    monkeypatch.setattr(execute, "REFRESH_DAYS", 7)


def _metrics_run(db, user, connection):
    return runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )


async def test_a_metrics_run_rewrites_counts_only_and_moves_metrics_as_of(
    db, monkeypatch, ctx
):
    user, connection = ctx
    now = datetime.now(timezone.utc)
    kept = _stored(db, connection, "m1", now - timedelta(days=2), text="original", likes=1, views=10)
    draft = _stored(db, connection, "m2", now - timedelta(days=1), text="as drafted", provisional=True)
    old = _stored(db, connection, "o1", now - timedelta(days=10), text="old", likes=3, views=30)
    before = metrics_as_of(db, [kept])[kept.id]

    def at(delta):
        return (now - delta).isoformat()

    install_pages(monkeypatch, {"posts": [
        _page(0, [
            tweet("n1", "brand new", timestamp=at(timedelta(hours=3))),
            tweet("m2", "as published", timestamp=at(timedelta(days=1)), likes=4, views=40),
            tweet("m1", "provider text", timestamp=at(timedelta(days=2)), likes=50, views=900),
        ], "c1"),
        _page(1, [tweet("o1", "old", timestamp=at(timedelta(days=10)), likes=99, views=999)], "c2"),
        WalkResult(pages=2, stop_reason="no_cursor"),
    ]})
    run = _metrics_run(db, user, connection)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    for row in (kept, draft, old):
        db.refresh(row)
    assert run.status == "completed"
    assert run.new_posts == 1
    # m1 only: the placeholder m2 is upgraded, not re-read, so it is not billed.
    assert run.result_json["posts"]["refreshed"] == 1
    assert run.result_json["posts"]["stop_reason"] == "window_end"
    assert (kept.text, kept.likes, kept.views) == ("original", 50, 900)
    assert kept.import_run_id == run.id
    assert metrics_as_of(db, [kept])[kept.id] > before
    # A placeholder is upgraded in full, exactly as any provider walk does.
    assert (draft.text, draft.provisional, draft.likes) == ("as published", False, 4)
    # Past the window: read on the last page, never written.
    assert (old.likes, old.import_run_id) == (3, None)
    # A delivered refresh is the flat price, whatever it re-read.
    assert Decimal(str(run.credits_charged)) == pricing.REFRESH_PRICE



async def test_one_old_item_beside_new_ones_does_not_end_the_walk(db, monkeypatch, ctx):
    user, connection = ctx
    now = datetime.now(timezone.utc)
    old = _stored(db, connection, "o1", now - timedelta(days=10), text="old", likes=3, views=30)

    def at(delta):
        return (now - delta).isoformat()

    # A conversation module puts a 10-day-old post on the first page.
    install_pages(monkeypatch, {"posts": [
        _page(0, [
            tweet("n1", "new", timestamp=at(timedelta(hours=3))),
            tweet("o1", "old", timestamp=at(timedelta(days=10)), likes=99, views=999),
        ], "c1"),
        _page(1, [tweet("n2", "also new", timestamp=at(timedelta(days=1)))], "c2"),
        WalkResult(pages=2, stop_reason="no_cursor"),
    ]})
    run = _metrics_run(db, user, connection)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    db.refresh(old)
    assert run.status == "completed"
    assert run.new_posts == 2  # page 1 was read
    assert run.result_json["posts"]["stop_reason"] == "no_cursor"
    assert run.result_json["posts"]["refreshed"] == 0
    assert (old.likes, old.import_run_id) == (3, None)


async def test_an_id_met_twice_is_counted_once(db, monkeypatch, ctx):
    user, connection = ctx
    now = datetime.now(timezone.utc)
    _stored(db, connection, "m1", now - timedelta(days=2), text="original", likes=1, views=10)

    def page_of(index, cursor):
        return _page(index, [
            tweet("n1", "new", timestamp=(now - timedelta(hours=3)).isoformat()),
            tweet("m1", "x", timestamp=(now - timedelta(days=2)).isoformat(), likes=5, views=50),
        ], cursor)

    install_pages(monkeypatch, {"posts": [
        page_of(0, "c1"), page_of(1, "c2"), WalkResult(pages=2, stop_reason="no_cursor"),
    ]})
    run = _metrics_run(db, user, connection)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.new_posts == 1
    # m1 once; n1, inserted on page 0, is not a re-read on page 1.
    assert run.result_json["posts"]["refreshed"] == 1



async def test_a_placeholder_upgraded_then_met_again_is_never_billed(db, monkeypatch, ctx):
    user, connection = ctx
    now = datetime.now(timezone.utc)
    draft = _stored(db, connection, "m2", now - timedelta(days=1), text="drafted", provisional=True)

    def page_of(index, cursor):
        return _page(index, [
            tweet("m2", "published", timestamp=(now - timedelta(days=1)).isoformat(), likes=4),
        ], cursor)

    # Page 0 upgrades it; on page 1 it is no longer a placeholder.
    install_pages(monkeypatch, {"posts": [
        page_of(0, "c1"), page_of(1, "c2"), WalkResult(pages=2, stop_reason="no_cursor"),
    ]})
    run = _metrics_run(db, user, connection)

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    db.refresh(draft)
    assert draft.provisional is False
    assert run.result_json["posts"].get("refreshed", 0) == 0


def test_a_re_read_is_never_billed():
    """The bill is the new rows, on a metrics run and on any other.

    Until 2026-09-25 a metrics run billed each re-read at the content rate,
    capped at the stream's update ceiling. Re-reads are free now — the window
    an update walks re-reads the same rows for nothing, and two prices for
    one re-read could not both be right.
    """
    landing = {"posts": {"new": 50, "refreshed": 500}}
    assert metrics_refresh.with_refreshed({"posts": 50}, {"metrics_days": 7}, landing) == {
        "posts": 50
    }
    assert metrics_refresh.with_refreshed({"posts": 50}, {}, landing) == {"posts": 50}


