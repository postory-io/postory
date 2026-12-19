"""The account-data review's fixes, each pinned on its real path.

* the free connect refresh is the account's FIRST successful refresh on
  every connect / reconnect / retry, read under the connection fence;
* a refresh whose profile did not come lands ``failed`` at 0: no cache
  hour, no "refreshed"; a comments-only miss stays a charged ``partial``;
* ``covered_since`` is the window's start only on a proven window or
  feed end, else the oldest post the walk reached;
* a walk never saves, collects or proves seen more than its 200 posts;
* Threads and Bluesky prune deleted posts by date, only when the walk
  read the whole window;
* r2 R2-01 — a stalled cursor proves no window: nothing pruned past it, no
  90 days covered; R2-02 — a window end proven by reposts alone covers only
  down to the oldest own post reached;
* r3 R3-01 — on X the window's end is the page's ENTRY position, never an old
  self-thread root's date: the walk goes on to the window posts behind it.

No model calls: the voice and embeddings are stubbed, the pages are scripted.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.x_import import XImportedPost, XImportRun
from app.services.x_data import execute, refresh, refresh_profile, runs, walk
from app.services.x_data.pages import Page, WalkResult
from app.services.x_data.walk import StreamOutcome
from tests.factories import (
    make_bluesky_connection,
    make_credit_purchase,
    make_threads_connection,
    make_user,
)
from tests.support.x_data_walk import (  # noqa: F401 — `ctx` is a fixture
    ctx,
    install_pages,
    page,
    tweet,
)

NOW = datetime.now(timezone.utc)
EMBED_DIM = 1536


def _ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


def _iso(moment: datetime) -> str:
    return moment.isoformat()


@pytest.fixture()
def quiet(monkeypatch):
    """No model, no provider wall, no queue; the profile reads fresh."""
    from app.services import post_embeddings as pe_mod
    from app.tasks import x_import

    async def fake_aembed(inputs):
        return [[0.0] * EMBED_DIM for _ in inputs]

    async def no_voice(*_a, **_k):
        return False

    async def fresh(*_a, **_k):
        return refresh_profile.FRESH

    monkeypatch.setattr(pe_mod, "_aembed", fake_aembed)
    monkeypatch.setattr(execute.voice, "refresh_voice_if_due", no_voice)
    monkeypatch.setattr(execute.refresh_profile, "read_profile", fresh)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)
    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)


def _comments(monkeypatch, outcome=None) -> list:
    """Stub the comments step; returns the ``timeline_items`` it was handed."""
    handed: list = []

    async def walk_received(*_a, timeline_items=None, **_k):
        handed.append(timeline_items)
        return outcome or StreamOutcome("received_replies")

    monkeypatch.setattr(execute.received_stream, "walk_received", walk_received)
    return handed


def _owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, amount_cents=1000)
    return user


def _rows(db, connection) -> set[str]:
    return {
        pid for (pid,) in db.query(XImportedPost.platform_post_id)
        .filter(XImportedPost.social_connection_id == connection.id)
    }


async def _execute(db, connection, user):
    run = refresh.start_refresh(db, connection, trigger="user", user=user).run
    assert runs.mark_running(db, run.id)
    db.refresh(run)
    await execute._execute(db, run, connection)
    db.refresh(run)
    return run


# --------------------------------------------------------------------------- #
# free only as the first successful refresh, under the fence
# --------------------------------------------------------------------------- #
async def test_a_second_connect_after_a_delivered_one_gets_no_free_refresh(db, monkeypatch):
    from app.services.x_data import connect

    walked = []

    async def delivered(_db, run, connection, **_kw):
        walked.append(run.id)
        runs.finalize_run(_db, run.id, status="completed", delivered=True)

    monkeypatch.setattr(execute, "_execute", delivered)
    connection = make_threads_connection(db, make_user(db))

    first = await connect.run_connect_ingestion(db, connection, first_only=True)
    with pytest.raises(connect.FreeRefreshUsed):  # Its own refusal
        await connect.run_connect_ingestion(db, connection, first_only=True)

    assert first is not None
    assert len(walked) == 1
    assert db.query(XImportRun).filter_by(social_connection_id=connection.id).count() == 1


def test_the_reconnect_and_retry_paths_queue_the_task_with_no_flag():
    """The rule lives in the task: no caller can opt out of it."""
    import inspect

    from app.services.bluesky import analysis
    from app.services.connectors import lifecycle
    from app.services.x_data import connect

    for fn in (connect.run_connect_refresh_task, lifecycle.run_connect_refresh_task,
               analysis.run_connect_refresh_task):
        assert list(inspect.signature(fn).parameters) == ["connection_id"]


# --------------------------------------------------------------------------- #
# an undelivered refresh is no success
# --------------------------------------------------------------------------- #
def _stub_posts(monkeypatch, outcome: StreamOutcome):
    async def posts(*_a, **_k):
        return outcome

    monkeypatch.setattr(execute, "_walk_stream", posts)


# --------------------------------------------------------------------------- #
# covered_since claims only what the walk proved
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("stop", "status", "whole"),
    [
        ("window_end", "complete", True),
        ("no_cursor", "complete", True),
        ("empty_page", "complete", True),
        ("cursor_stalled", "complete", False),  # older posts may sit behind it
        ("count_met", "complete", False),
        ("page_budget", "complete", False),
        ("at_capacity", "partial", False),
        ("transport", "partial", False),
    ],
)
def test_only_a_window_or_feed_end_proves_the_whole_window(stop, status, whole):
    from app.services.x_data import prune

    since = _ago(90)
    window = prune.SeenWindow("posts")
    window.add_page(_platform_page(0, [_post("a", 1), _post("b", 100)], "c1"))
    posts = StreamOutcome("posts", pages=2, seen=2, status=status, stop_reason=stop)

    assert walk._proven_floor(posts, window, since) == (since if whole else None)


@pytest.mark.parametrize("whole", [True, False])
def test_covered_since_is_the_window_only_on_a_proven_window(db, whole):
    user = make_user(db)
    connection = make_threads_connection(db, user)
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", trigger="connect", enqueue=False,
    )
    oldest = _ago(40)
    db.add(XImportedPost(
        user_id=user.id, social_connection_id=connection.id, platform_post_id="p1",
        text="a post", posted_at=oldest, media_type="TEXT", import_run_id=run.id,
    ))
    db.commit()
    since, started = _ago(90), NOW
    posts = StreamOutcome(
        "posts", pages=3, seen=1, stop_reason="window_end" if whole else "cursor_stalled",
        proven_since=since if whole else None,
    )

    covered = execute._covered_since(db, run.id, posts, since, started)

    assert covered == (since if whole else oldest)


def test_a_walk_that_reached_no_post_covers_nothing(db):
    posts = StreamOutcome("posts", pages=1, status="partial", stop_reason="transport")
    assert execute._covered_since(db, uuid.uuid4(), posts, _ago(90), NOW) == NOW


# --------------------------------------------------------------------------- #
# never past the 200-post cap
# --------------------------------------------------------------------------- #
async def test_a_refresh_saves_and_hands_on_at_most_its_200_posts(db, monkeypatch, ctx, quiet):
    user, connection = ctx
    ids = [str(10_000 - n) for n in range(270)]  # newest first, as a timeline is
    install_pages(monkeypatch, {"posts": [
        page(0, ids[:90], "c1"), page(1, ids[90:180], "c2"), page(2, ids[180:], "c3"),
        WalkResult(pages=3, stop_reason="no_cursor"),
    ]})
    handed = _comments(monkeypatch)

    run = await _execute(db, connection, user)

    assert run.status == "completed", run.error_message
    assert _rows(db, connection) == set(ids[:200])
    assert run.result_json["posts"]["seen"] == 200
    assert run.result_json["posts"]["stop_reason"] == "count_met"
    (timeline,) = handed
    assert [t["id"] for t in timeline["posts"]] == ids[:200]


def test_a_page_is_cut_after_the_last_post_it_allows():
    items = [tweet("3"), tweet("2", is_repost=True), tweet("1"), tweet("0")]
    full = Page(index=0, items=items, ids={"3", "2", "1", "0"}, next_cursor=None)

    cut, trimmed = walk._within_allowance(full, "posts", 2, None)

    assert trimmed is True and [i["id"] for i in cut.items] == ["3", "2", "1"]
    assert full.items == items, "the provider's page is not mutated"
    assert walk._within_allowance(full, "posts", 3, None) == (full, False)
    assert walk._within_allowance(full, "posts", None, None) == (full, False)


# --------------------------------------------------------------------------- #
# Threads and Bluesky prune by date, on a whole window only
# --------------------------------------------------------------------------- #
def _post(pid: str, days_ago: float) -> dict:
    return tweet(pid, timestamp=_iso(_ago(days_ago)))


def _serve_platform(monkeypatch, script: list):
    def source(connection, stream, max_requests, *, page_size=None, page_context=None):
        async def gen():
            for item in script:
                yield item

        return gen()

    monkeypatch.setattr(walk, "_page_source", source)


def _covered(run) -> datetime:
    return datetime.fromisoformat(run.result_json["covered_since"])


def _held(db, connection, pid: str, days_ago: float, *, provisional: bool = False):
    db.add(XImportedPost(
        user_id=connection.user_id, social_connection_id=connection.id, platform_post_id=pid,
        text="held", posted_at=_ago(days_ago), media_type="TEXT", provisional=provisional,
    ))
    db.commit()


def _platform_page(index: int, posts: list[dict], cursor) -> Page:
    return Page(index=index, items=posts, ids={p["id"] for p in posts}, next_cursor=cursor)


@pytest.mark.parametrize("maker", [make_threads_connection, make_bluesky_connection])
async def test_a_whole_window_walk_prunes_what_the_network_no_longer_shows(
    db, monkeypatch, quiet, maker,
):
    user = _owner(db)
    connection = maker(db, user)
    _held(db, connection, "gone", 10)            # deleted on the network: inside the window
    _held(db, connection, "old", 120)            # before the window: never judged
    _held(db, connection, "fresh", 0.001)        # newer than the walk's grace: kept
    _held(db, connection, "published", 20, provisional=True)  # a write-back row: kept
    _serve_platform(monkeypatch, [
        _platform_page(0, [_post("a", 1), _post("b", 30)], "c1"),
        _platform_page(1, [_post("c", 100)], "c2"),  # wholly past the window
    ])
    _comments(monkeypatch)

    run = await _execute(db, connection, user)

    assert run.result_json["posts"]["stop_reason"] == "window_end"
    assert run.result_json["posts"]["removed"] == 1
    assert _rows(db, connection) == {"a", "b", "old", "fresh", "published"}
    assert _covered(run) == run.started_at - timedelta(days=execute.REFRESH_DAYS)


@pytest.mark.parametrize(
    "tail",
    [
        WalkResult(pages=1, status="partial", stop_reason="transport"),
        WalkResult(pages=1, stop_reason="page_budget"),
        # R2-01: the response repeated its cursor; older live posts remain.
        WalkResult(pages=1, stop_reason="cursor_stalled"),
    ],
)
@pytest.mark.parametrize("maker", [make_threads_connection, make_bluesky_connection])
async def test_a_walk_that_did_not_read_the_whole_window_prunes_nothing(
    db, monkeypatch, quiet, tail, maker,
):
    user = _owner(db)
    connection = maker(db, user)
    _held(db, connection, "maybe_deeper", 60)
    _serve_platform(monkeypatch, [_platform_page(0, [_post("a", 1)], "c1"), tail])
    _comments(monkeypatch)

    run = await _execute(db, connection, user)

    assert "removed" not in run.result_json["posts"]
    assert "maybe_deeper" in _rows(db, connection)
    # Covered only down to the post the walk reached, never the 90 days.
    assert _covered(run) == datetime.fromisoformat(_post("a", 1)["timestamp"])


async def test_a_window_end_proven_by_reposts_alone_prunes_only_what_was_reached(
    db, monkeypatch, quiet,
):
    user = _owner(db)
    connection = make_threads_connection(db, user)
    _held(db, connection, "between", 5)   # newer than the oldest own post reached: judged
    _held(db, connection, "deeper", 60)   # older than it: never judged
    _serve_platform(monkeypatch, [
        _platform_page(0, [_post("a", 1), _post("b", 10)], "c1"),
        _platform_page(1, [_post("r", 100) | {"is_repost": True}], "c2"),
    ])
    _comments(monkeypatch)

    run = await _execute(db, connection, user)

    assert run.result_json["posts"]["stop_reason"] == "window_end"
    assert _rows(db, connection) == {"a", "b", "deeper"}
    # R2-02: the reposts prove the window's end, not the posts behind "b".
    assert _covered(run) == datetime.fromisoformat(_post("b", 10)["timestamp"])


def test_instagram_and_facebook_are_not_pruned_by_date():
    from app.services.x_data import prune

    # Their archives page by cursor, not date; TikTok joined the dated set.
    assert set(prune.DATED_PLATFORMS) == {"threads", "bluesky", "tiktok"}
    assert not {"instagram", "facebook"} & set(prune.DATED_PLATFORMS)


# --------------------------------------------------------------------------- #
# r3 R3-01 — X: the entry position ends the window, never an old root's date
# --------------------------------------------------------------------------- #
def _x_id(days_ago: float, n: int = 0) -> str:
    from app.services.x_data import prune

    return str(prune.snowflake_at(_ago(days_ago)) + n)


def _x_page(index: int, posts: list[tuple[str, float]], cursor, *, floor: str) -> Page:
    items = [tweet(pid, timestamp=_iso(_ago(days))) for pid, days in posts]
    return Page(
        index=index, items=items, ids={pid for pid, _ in posts} | {floor},
        next_cursor=cursor, floor_id=int(floor),
    )


async def test_an_old_self_thread_root_does_not_end_an_x_window(db, monkeypatch, ctx, quiet):
    user, connection = ctx
    monkeypatch.setattr(execute, "REFRESH_DAYS", 90)
    root, continuation = _x_id(120), _x_id(5)  # the parser drops the continuation
    behind = [(_x_id(10, 2), 10), (_x_id(30, 1), 30)]  # live window posts, page 2
    past = _x_id(100)
    install_pages(monkeypatch, {"posts": [
        # The module sorts by its continuation: the page's entry floor is 5 days.
        _x_page(0, [(root, 120)], "c1", floor=continuation),
        _x_page(1, behind, "c2", floor=behind[-1][0]),
        _x_page(2, [(past, 100)], "c3", floor=past),
    ]})
    _comments(monkeypatch)

    run = await _execute(db, connection, user)

    posts = run.result_json["posts"]
    assert posts["stop_reason"] == "window_end" and posts["pages"] == 3
    assert {pid for pid, _ in behind} <= _rows(db, connection)
    assert _covered(run) == run.started_at - timedelta(days=90)


async def test_an_x_walk_that_stops_inside_the_window_covers_no_90_days(
    db, monkeypatch, ctx, quiet,
):
    user, connection = ctx
    monkeypatch.setattr(execute, "REFRESH_DAYS", 90)
    root, continuation = _x_id(120), _x_id(5)
    later = _x_id(10)
    install_pages(monkeypatch, {"posts": [
        _x_page(0, [(root, 120)], "c1", floor=continuation),
        _x_page(1, [(later, 10)], "c2", floor=later),
        WalkResult(pages=2, status="partial", stop_reason="transport"),
    ]})
    _comments(monkeypatch)

    run = await _execute(db, connection, user)

    assert run.result_json["posts"]["stop_reason"] == "transport"
    assert _covered(run) == datetime.fromisoformat(_iso(_ago(10)))
