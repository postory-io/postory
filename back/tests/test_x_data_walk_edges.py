"""The walk's edges: a cancel mid-walk, connect, one run at a time.

Split out of ``test_x_data_walk.py`` at the 500-line cap,
on the seam that file's own section rules drew:
the walk's SEMANTICS stayed there, what happens at its boundaries came here. The
shared harness is ``tests/support/x_data_walk.py``.

* a cancel mid-walk keeps what crossed the write fence and charges nothing, and
  a cancel on a pending run charges nothing;
* connect executes its (free) refresh INLINE and must not queue a second executor;
* one active run per connection, and an idempotency key replays instead of
  charging twice;
* the head's own edges — a page of pure reposts is not an overlap, and the
  provider wall mid-walk ends the RUN rather than one stream.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.x_import import XImportRun, XImportedPost
from app.services.x_data import execute, runs
from app.services.x_data.pages import Page, WalkResult
from tests.support.x_data_walk import (  # noqa: F401 — `ctx` is a fixture
    ctx,
    install_pages,
    page,
    posts_only,
    tweet,
)

# Every refresh here walks posts only; its comments step has no provider behind it.
pytestmark = pytest.mark.usefixtures("posts_only")


# --------------------------------------------------------------------------- #
# Cancel
# --------------------------------------------------------------------------- #
async def test_cancel_mid_walk_settles_the_items_already_imported(db, monkeypatch, ctx):
    user, connection = ctx
    run_holder: dict = {}

    def fake_iter(stream, user_id, *, cursor=None, max_requests=200, client=None, **_kw):
        async def gen():
            yield page(0, ["a1"], "c1")
            # The user hits Cancel while page 1 is in flight.
            runs.request_cancel(db, run_holder["run"])
            yield page(1, ["a2"], "c2")
            yield page(2, ["a3"], None)
            yield WalkResult(pages=3, stop_reason="no_cursor")

        return gen()

    monkeypatch.setattr(execute.pages, "iter_timeline_pages", fake_iter)
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )
    run_holder["run"] = run

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "cancelled"
    assert run.error_code == "cancelled"
    # Both fetched pages count toward provider work. Only page 0 crossed the
    # archive write fence before cancellation; page 1's post must never appear.
    assert run.pages_posts == 2
    assert run.new_posts == 1
    saved = db.query(XImportedPost.platform_post_id).filter_by(social_connection_id=connection.id).all()
    assert [row.platform_post_id for row in saved] == ["a1"]
    # A cancelled refresh delivered nothing: it costs nothing (flat pricing).
    assert run.credits_charged == 0


async def test_cancelling_a_pending_run_charges_nothing(db, ctx):
    user, connection = ctx
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )
    runs.request_cancel(db, run)
    db.refresh(run)
    assert run.status == "cancelled"
    assert run.credits_charged == 0


# --------------------------------------------------------------------------- #
# Connect
# --------------------------------------------------------------------------- #
async def test_connect_runs_inline_and_never_queues_a_second_executor(
    db, monkeypatch, ctx
):
    """The connect BackgroundTask executes the run itself.

    Enqueuing ``run_x_import_task`` as well put two executors on one row: they
    raced ``mark_running``, the loser returned a still-pending run object, and
    the caller reported a successful connect as ``connection_analysis_failed``
    while ``last_posts`` was never written.
    """
    _user, connection = ctx
    install_pages(
        monkeypatch,
        {
            "posts": [page(0, ["c1"], None), WalkResult(pages=1, stop_reason="no_cursor")],
            "replies": [WalkResult(stop_reason="no_cursor")],
        },
    )

    run = await execute.run_connect_ingestion(db, connection)

    assert run is not None
    assert run.celery_task_id is None, "no worker was queued — this task IS the worker"
    assert run.status == "completed"
    db.refresh(connection)
    assert connection.processing_status == "completed"
    assert connection.last_posts, "the detail page's mirror is written"


async def test_a_refused_connect_run_lands_the_connection_in_error(db, monkeypatch, ctx):
    """`processing_status` used to stay "processing" until the 15-minute reaper
    whenever `create_run` refused — the wizard just span."""
    from app.services.guest_guard_core import AtCapacity

    _user, connection = ctx
    monkeypatch.setattr(
        runs.x_read_capacity,
        "ensure_available",
        lambda *a, **k: (_ for _ in ()).throw(AtCapacity("spent")),
    )

    with pytest.raises(execute.ConnectIngestionFailed):
        await execute.run_connect_ingestion(db, connection)

    db.refresh(connection)
    assert connection.processing_status == "error"
    assert connection.processing_error
    assert connection.processing_error_code == "connect_at_capacity"


# --------------------------------------------------------------------------- #
# One at a time
# --------------------------------------------------------------------------- #
async def test_a_second_run_conflicts_while_one_is_live(db, ctx):
    user, connection = ctx
    runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )
    with pytest.raises(runs.ActiveRunConflict):
        runs.create_run(
            db, connection=connection, actor=user, kind="refresh", enqueue=False,
        )


async def test_an_idempotency_key_replays_instead_of_charging_twice(db, ctx):
    user, connection = ctx
    key = uuid.uuid4()
    first = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", idempotency_key=key, enqueue=False,
    )
    second = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", idempotency_key=key, enqueue=False,
    )
    assert first.id == second.id


# --------------------------------------------------------------------------- #
# The provider budget — a free walk buys ONE page per stream
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Disconnect — the other cross-flow collision
# --------------------------------------------------------------------------- #
def _sessions_table(db) -> None:
    """``disconnect_connection`` -> ``_cleanup_session_state`` runs
    unconditionally, and the ADK ``sessions`` table is created by google-adk at
    runtime rather than by Alembic (same helper as
    ``test_connector_disconnect_reconcile.py``)."""
    from sqlalchemy import text

    db.execute(
        text(
            "CREATE TABLE IF NOT EXISTS sessions ("
            "app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
            "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, "
            "create_time TIMESTAMP NOT NULL, update_time TIMESTAMP NOT NULL, "
            "PRIMARY KEY (app_name, user_id, id))"
        )
    )
    db.flush()



async def test_disconnecting_mid_walk_cancels_the_run_instead_of_breaking_it(
    db, monkeypatch, ctx
):
    """Disconnect cancelled ``ProfileAuditRun`` rows and nothing else.

    A running walk kept paying for provider pages after the connection row was
    gone, then broke on the archive insert's foreign key — which left the
    session in a failed transaction, so the except handler's own
    ``finalize_run`` was refused too and the row sat ``running`` until the
    five-minute reaper.
    """
    from fastapi import BackgroundTasks

    from app.services.connectors import disconnect_connection

    user, connection = ctx
    user_id, connection_id = user.id, connection.id
    _sessions_table(db)

    def fake_iter(stream, _user_id, *, cursor=None, max_requests=200, client=None, **_kw):
        async def gen():
            yield page(0, ["d1"], "c1")
            await disconnect_connection(db, user_id, connection_id, BackgroundTasks())
            yield page(1, ["d2"], "c2")
            yield WalkResult(pages=2, stop_reason="no_cursor")

        return gen()

    monkeypatch.setattr(execute.pages, "iter_timeline_pages", fake_iter)
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "cancelled", "the disconnect raised the cancel flag"
    assert run.social_connection_id is None, "the FK set it null when the row went"
    assert run.pages_posts == 2, "both returned pages remain fetch evidence"
    assert run.new_posts == 1, "only d1 crossed the write fence before disconnect"
    assert db.query(XImportedPost).filter(
        XImportedPost.user_id == user_id,
        XImportedPost.platform_post_id == "d2",
    ).count() == 0, "the post returned after disconnect was never archived"
    # The session remains usable after the cancelled landing.
    assert (
        db.query(XImportRun).filter(XImportRun.id == run.id).one_or_none() is not None
    )


async def test_disconnecting_with_a_pending_run_cancels_it_for_nothing(db, ctx):
    from fastapi import BackgroundTasks

    from app.services.connectors import disconnect_connection

    user, connection = ctx
    _sessions_table(db)
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )

    await disconnect_connection(db, user.id, connection.id, BackgroundTasks())

    db.refresh(run)
    assert run.status == "cancelled"
    assert run.credits_charged == 0, "nothing was ever asked of X"


# --------------------------------------------------------------------------- #
# Reconnect / "Try again" while an import is running
# --------------------------------------------------------------------------- #
async def test_a_connect_refused_by_a_live_import_releases_the_connection(db, ctx):
    """``upsert_x_connection``'s unhealthy branch and ``retry_x_analysis`` both
    set ``processing_status = "processing"`` and then schedule this ingestion.
    With an import already running, ``create_run`` refuses,
    ``run_connect_ingestion`` returns None — and nothing reset the status, so
    the wizard and the connector card sat on "Learning your voice" until the
    stale cutoff."""
    user, connection = ctx
    runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )
    connection.processing_status = "processing"
    connection.processing_stage = "fetching_posts"
    db.commit()

    assert await execute.run_connect_ingestion(db, connection) is None

    db.refresh(connection)
    assert connection.processing_status == "error", "empty archive: nothing to show"
    assert connection.processing_error
    assert connection.processing_error_code == "connect_import_running"
    assert connection.processing_stage is None


async def test_a_refused_connect_completes_when_the_archive_already_holds_posts(
    db, ctx
):
    """Same refusal, different truth: the account's posts are already there, so
    the connection is usable now and whatever is running only adds to it."""
    from app.services.x_data import ingest
    from tests.support.x_data_walk import tweet

    user, connection = ctx
    await ingest.ingest_items(db, connection, stream="posts", items=[tweet("a1")])
    runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )
    connection.processing_status = "processing"
    db.commit()

    assert await execute.run_connect_ingestion(db, connection) is None

    db.refresh(connection)
    assert connection.processing_status == "completed"
    assert connection.processing_error is None
    assert connection.processing_error_code is None


# --------------------------------------------------------------------------- #
# The provider wall, mid-walk
# --------------------------------------------------------------------------- #
async def test_a_long_walk_re_asks_the_provider_wall_and_lands_partial(
    db, monkeypatch, ctx
):
    """The wall is checked at create and at dequeue and nowhere in between, so a
    100-page import could run on long after X began limiting reads. Every tenth page re-asks; hitting it lands the stream ``partial``,
    keeping and settling every row already archived."""
    from app.services.guest_guard_core import AtCapacity

    user, connection = ctx
    wall = {"closed": False}

    def ensure(*_a, **_k):
        if wall["closed"]:
            raise AtCapacity("spent")

    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", ensure)
    calls = install_pages(
        monkeypatch,
        {
            "posts": [page(i, [f"w{i}"], f"c{i}") for i in range(12)]
            + [WalkResult(pages=12, stop_reason="no_cursor")],
            "replies": [page(0, ["r0"], None), WalkResult(pages=1, stop_reason="no_cursor")],
        },
    )
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )
    wall["closed"] = True

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.pages_posts == 10, "it stops at the tenth page, not the hundredth"
    assert run.new_posts == 10, "every row it did fetch is kept"
    assert run.status == "partial"
    assert (run.result_json or {})["posts"]["stop_reason"] == "at_capacity"
    # The wall belongs to the RUN. Walking replies next would buy pages against a
    # wall already known closed — and bill the owner for their 429s.
    assert [c["stream"] for c in calls] == ["posts"]
    assert "replies" not in (run.result_json or {})


# --------------------------------------------------------------------------- #
# The head's own edge: nothing kept is not the same as nothing new
# --------------------------------------------------------------------------- #
async def test_a_page_of_pure_reposts_is_not_an_overlap(db, monkeypatch, ctx):
    """``new == 0`` is only an overlap when something was LOOKED AT.

    Reposts and id-less entries are dropped by ``classify_post`` before the
    walker sees them, so a repost-heavy head yields a page with zero kept items
    and zero new rows — which the stop rule read as "we already hold this".
    A reposter's "New only", every autoupdate tick and their very first connect
    therefore stopped on page one, imported nothing and billed the 1-credit
    floor, for ever. The overlap stop now needs ``seen > 0`` as well.
    """
    user, connection = ctx
    reposts = Page(
        index=0,
        items=[tweet("rp1", is_repost=True), tweet("rp2", is_repost=True)],
        ids={"rp1", "rp2"},
        next_cursor="c1",
    )
    install_pages(
        monkeypatch,
        {
            "posts": [
                reposts,
                page(1, ["n1", "n2"], None),
                WalkResult(pages=2, stop_reason="no_cursor"),
            ]
        },
    )
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", enqueue=False,
    )

    await execute.run_x_data_run(db, run.id)

    db.refresh(run)
    assert run.status == "completed"
    assert run.pages_posts == 2, "the walk must push past a page of pure reposts"
    assert run.new_posts == 2
    assert (run.result_json or {})["posts"]["stop_reason"] != "known_overlap"


# --------------------------------------------------------------------------- #
# What a connect leaves behind: `last_posts`, and the wizard's ladder
# --------------------------------------------------------------------------- #
async def test_a_connect_keeps_the_raw_post_dicts_and_walks_the_stage_ladder(
    db, monkeypatch, ctx
):
    """Two defects in one connect, because one walk is where both are observable.

    `last_posts` was rebuilt by re-serialising the archive rows, and the archive
    keeps only the columns the Data page needs — so `views_available`,
    `is_repost`, `author_username`, `author_display_name`, `is_thread_reply`,
    `platform_label` and `possibly_sensitive` were dropped, and
    `profile_audit/fetchers/x.py:normalize_post` read every connect-time post as
    view-less and unlabelled.

    The wizard's ladder is read off the CONNECTION. Since the refresh
    a connect walks no replies timeline: the posts walk is its one stage.
    """
    _user, connection = ctx
    calls = install_pages(
        monkeypatch,
        {
            "posts": [page(0, ["p1", "p2"], None), WalkResult(pages=1, stop_reason="no_cursor")],
        },
        watch=connection,
    )

    run = await execute.run_connect_ingestion(db, connection)

    assert run is not None
    db.refresh(connection)
    assert [c["stage"] for c in calls] == ["fetching_posts"]

    first = (connection.last_posts or [])[0]
    assert first["id"] == "p1", "newest-first, the order the walk fetched them in"
    assert first["views_available"] is True
    assert first["is_repost"] is False
    assert first["author_display_name"] == "Me"
    assert "possibly_sensitive" in first


async def test_last_posts_falls_back_to_the_archive_when_the_walk_brought_nothing(
    db, monkeypatch, ctx
):
    """A connect whose posts stream fetched nothing still has to leave the detail
    page something, so the archive query stays as the fallback."""
    user, connection = ctx
    from app.services.x_data import ingest

    await ingest.ingest_items(db, connection, stream="posts", items=[tweet("old1")])
    install_pages(monkeypatch, {"posts": [WalkResult(stop_reason="no_cursor")]})

    run = await execute.run_connect_ingestion(db, connection)

    assert run is not None
    db.refresh(connection)
    assert [p["id"] for p in connection.last_posts or []] == ["old1"]
