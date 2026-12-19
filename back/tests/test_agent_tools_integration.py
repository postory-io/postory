"""Agent tools against the real DB: drafts, history, shadow posts.

Covers I1-I6 (``save_to_drafts_core``, ``get_my_posts_impl``) and I15/I16 (the
two shadow-DB contracts ``agent_runner`` completes after a run).

Every tool here opens its OWN ``SessionLocal()`` rather than receiving the
request's session, so these tests are the only place the real SQL those tools
emit is exercised. The ``db`` fixture re-points ``SessionLocal`` at the test's
transaction, so every row created below is rolled back — no table sweeps, no
cleanup code.

Siblings (same spec section, split for the 500-line cap):
``test_agent_tools_integration_kb.py`` and
``test_agent_tools_integration_graph.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.agents.tools.historical_posts_tools import get_my_posts_impl
from app.agents.tools.post_core import archive_all_posts_core, archive_post_core, thread_edit_part_core
from app.agents.tools.post_core_manage import (
    restore_last_archived_core,
    save_to_drafts_core,
)
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from tests.factories import (
    make_post,
    make_post_media,
    make_thread_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.factories.x_archive import make_x_imported_post
from tests.support.fakes.redis import fake_redis  # noqa: F401

UTC = timezone.utc


def _state(**kw):
    """Canonical session state: a `None` session id skips the in-progress store."""
    base = {
        "_session_id": None,
        "posts": [],
        "archived_posts": [],
        "selected_post_id": None,
    }
    base.update(kw)
    return base


def _session_post(**kw):
    now = datetime.now(UTC).isoformat()
    base = {
        "id": str(uuid.uuid4()),
        "post": "hello world",
        "parts": None,
        "is_thread": False,
        "created_at": now,
        "updated_at": now,
        "archived_at": None,
        "model": None,
    }
    base.update(kw)
    return base


def test_agent_single_archive_restore_keeps_card_position():
    a, b, c = (_session_post(post=pid) for pid in ("a", "b", "c"))
    state = _state(posts=[a, b, c])

    assert archive_post_core(state, b["id"])["success"]
    assert restore_last_archived_core(state)["success"]

    assert [p["id"] for p in state["posts"]] == [a["id"], b["id"], c["id"]]
    assert "restore_index" not in b and "restore_before_id" not in b


def test_agent_batch_archive_restore_still_appends_without_positions():
    a, b = (_session_post(post=pid) for pid in ("a", "b"))
    state = _state(posts=[a, b])

    assert archive_all_posts_core(state)["success"]
    newer = _session_post(post="newer")
    state["posts"] = [newer]
    assert restore_last_archived_core(state)["success"]

    assert [p["id"] for p in state["posts"]] == [newer["id"], a["id"], b["id"]]


# --------------------------------------------------------------------------- #
# save_to_drafts_core: the ONLY DB write any agent tool performs.
# --------------------------------------------------------------------------- #
async def test_save_to_drafts_writes_a_real_draft_row(db, user, x_connection):
    """The draft the user sees in /posts is built here, field by field.

    ``model`` is normalized to the family slug (the FE filters on families),
    the per-post connection wins over the session's, and ``is_ghost`` /
    ``topic_tag`` ride along — a dropped field is invisible in chat and only
    shows up as a mis-attributed post days later.
    """
    other_conn = make_x_connection(db, user)
    post = _session_post(
        post="drafted by the agent",
        model="grok-4-5",
        is_ghost=True,
        topic_tag="growth",
        social_connection_id=str(x_connection.id),
    )
    state = _state(
        _user_id=str(user.id),
        posts=[post],
        social_connection_id=str(other_conn.id),
    )

    result = await save_to_drafts_core(state, post_id=post["id"])

    # The accounts the draft is on, read from it: the post's own, not the chat's.
    assert result == {"success": True, "message": "Saved to drafts!", "connection_ids": [str(x_connection.id)]}
    rows = db.query(Post).filter(Post.user_id == user.id, Post.status == "draft").all()
    assert len(rows) == 1
    draft = rows[0]
    assert draft.content == "drafted by the agent"
    assert draft.model == "grok"
    assert draft.social_connection_id == x_connection.id  # per-post beats session
    assert draft.is_ghost is True
    assert draft.topic_tag == "growth"


async def test_save_to_drafts_attributes_the_row_to_the_state_user_only(
    db, user, second_user
):
    """``user_id`` comes from ``state["_user_id"]`` (server-seeded at session
    creation) while ``social_connection_id`` comes from the post dict, which an
    LLM-authored flow can carry over. The ROW is always the state user's, and
    since the one save path (``studio_drafts.save_session_post`` through
    ``create_post``) the account is ownership-scoped too: another tenant's
    connection id is dropped instead of labelling the draft.
    """
    victim_conn = make_x_connection(db, second_user)
    post = _session_post(post="tenant probe", social_connection_id=str(victim_conn.id))
    state = _state(_user_id=str(user.id), posts=[post])

    assert (await save_to_drafts_core(state, post_id=post["id"]))["success"] is True

    assert db.query(Post).filter(Post.user_id == second_user.id).count() == 0
    mine = db.query(Post).filter(Post.user_id == user.id).all()
    assert len(mine) == 1
    assert mine[0].social_connection_id is None


# --------------------------------------------------------------------------- #
# get_my_posts_impl against real archive rows (`x_imported_posts`).
# Since every archive network (X, Threads, Bluesky) reads the
# archive; no vector is needed for recent/by_date.
# --------------------------------------------------------------------------- #
def _warsaw(db, user):
    """The user's calendar zone is Europe/Warsaw (``calendar_timezone.user_zone``)."""
    user.calendar_preferences = {**(user.calendar_preferences or {}), "tz": "Europe/Warsaw"}
    db.flush()


def _archived(db, user, conn, text, *, posted_at=None, **extra):
    """An archive post with no vector; ``posted_at=None`` stays undated."""
    row = make_x_imported_post(
        db, user, conn, text=text, posted_at=posted_at, **extra
    )
    if posted_at is None:
        row.posted_at = None
        db.flush()
    return row


async def test_get_my_posts_recent_is_scoped_and_ordered(db, user, threads_connection):
    """`recent` orders by coalesce(posted_at, created_at) DESC, scoped to one account.

    A row without a publish date keeps its place by its fetch time instead of
    sorting to the bottom — and the peer tenant's rows must never appear.
    """
    peer = make_user(db)
    peer_conn = make_threads_connection(db, peer)
    _archived(db, peer, peer_conn, "peer one")
    _archived(db, peer, peer_conn, "peer two")

    _archived(db, user, threads_connection, "oldest", posted_at=datetime(2026, 7, 1, tzinfo=UTC))
    _archived(db, user, threads_connection, "newest", posted_at=datetime(2026, 7, 20, tzinfo=UTC))
    _archived(db, user, threads_connection, "undated", created_at=datetime(2026, 7, 10, tzinfo=UTC))

    result = await get_my_posts_impl(
        _state(_user_id=str(user.id), social_connection_id=str(threads_connection.id)),
        "recent",
    )

    assert result["success"] is True
    assert result["count"] == 3
    assert [p["post_text"] for p in result["posts"]] == ["newest", "undated", "oldest"]
    assert all("peer" not in p["post_text"] for p in result["posts"])


async def test_get_my_posts_recent_skips_posts_without_text(db, user, threads_connection):
    """A media-only post tells the model nothing; replies live in their own table."""
    _archived(db, user, threads_connection, "a real post")
    _archived(db, user, threads_connection, None)

    result = await get_my_posts_impl(
        _state(_user_id=str(user.id), social_connection_id=str(threads_connection.id)),
        "recent",
    )

    assert [p["post_text"] for p in result["posts"]] == ["a real post"]


async def test_get_my_posts_recent_blocks_another_users_connection(
    db, user, second_user
):
    """Defence in depth: the connection must belong to the caller.

    If a future change ever lets a foreign connection id reach state, this is
    the test that says the recent/by_date modes still refuse it (search's own:
    ``test_agent_tools_search_integration.py``).
    """
    victim_conn = make_threads_connection(db, second_user)
    _archived(db, second_user, victim_conn, "private post")

    result = await get_my_posts_impl(
        _state(_user_id=str(user.id), social_connection_id=str(victim_conn.id)),
        "recent",
    )

    assert result["success"] is True
    assert result["count"] == 0
    assert result["posts"] == []


async def test_get_my_posts_by_date_is_inclusive_on_both_ends(db, user, threads_connection):
    """A bare ``YYYY-MM-DD`` end bound must cover the WHOLE day.

    The LLM converts "last week" into bare dates, so ``date_to`` resolving to
    00:00 would silently drop everything published on the final day. Rows with
    no publish date are excluded here on purpose (they cannot be ranged).
    """
    _warsaw(db, user)  # bare dates are the user's local days
    _archived(db, user, threads_connection, "first day", posted_at=datetime(2026, 6, 30, 22, 0, tzinfo=UTC))
    _archived(db, user, threads_connection, "last minute", posted_at=datetime(2026, 7, 21, 21, 59, tzinfo=UTC))
    _archived(db, user, threads_connection, "undated", created_at=datetime(2026, 7, 10, tzinfo=UTC))

    result = await get_my_posts_impl(
        _state(_user_id=str(user.id), social_connection_id=str(threads_connection.id)),
        "by_date", date_from="2026-07-01", date_to="2026-07-21",
    )

    assert result["count"] == 2
    assert result["total_available"] == 2  # the undated row is not in the range
    assert [p["post_text"] for p in result["posts"]] == ["last minute", "first day"]
    assert result["date_from"] == "2026-07-01T00:00:00+02:00"
    assert result["date_to"] == "2026-07-21T23:59:59.999999+02:00"


async def test_get_my_posts_by_date_is_the_users_local_day(db, user, threads_connection):
    """Warsaw's 11-24 runs 11-23 23:00 to 11-24 23:00 UTC: just after local midnight
    is in, the local evening before is out (a UTC day read it the other way round)."""
    _warsaw(db, user)
    _archived(db, user, threads_connection, "after midnight", posted_at=datetime(2026, 11, 23, 23, 5, tzinfo=UTC))
    _archived(db, user, threads_connection, "day before", posted_at=datetime(2026, 11, 23, 22, 50, tzinfo=UTC))
    _archived(db, user, threads_connection, "late evening", posted_at=datetime(2026, 11, 24, 22, 30, tzinfo=UTC))

    result = await get_my_posts_impl(
        _state(_user_id=str(user.id), social_connection_id=str(threads_connection.id)),
        "by_date", date_from="2026-11-24", date_to="2026-11-24",
    )

    assert [p["post_text"] for p in result["posts"]] == ["late evening", "after midnight"]
    assert [p["posted_at"] for p in result["posts"]] == ["2026-11-24 23:30", "2026-11-24 00:05"]


async def test_get_my_posts_by_date_empty_range_succeeds_with_an_explanation(
    db, user, threads_connection
):
    """An empty range is success, not failure, and says so.

    ``create_dispatch_node`` aborts the whole turn on ``success: False``; a
    "no posts that week" answer must not kill the user's generation.
    """
    _archived(db, user, threads_connection, "outside", posted_at=datetime(2026, 1, 5, tzinfo=UTC))

    result = await get_my_posts_impl(
        _state(_user_id=str(user.id), social_connection_id=str(threads_connection.id)),
        "by_date", date_from="2026-07-01", date_to="2026-07-21",
    )

    assert result["success"] is True
    assert result["count"] == 0
    assert "date range" in result["message"]


# --------------------------------------------------------------------------- #
# the two shadow-DB contracts the runner completes after the run.
# --------------------------------------------------------------------------- #
def _stub_runner(monkeypatch, final_state: dict):
    """Drive ``agent_runner.run_agent`` with no ADK, no LLM, no session service.

    The post-run merge/cleanup blocks are inline in ``run_agent``, so the only
    way to exercise them is to run it with its collaborators replaced.
    """
    from app.services import agent_runner

    session = SimpleNamespace(state=final_state, events=[])

    class _Svc:
        async def get_session(self, **_kw):
            return session

    async def _update_session_state(
        _user_id, _session_id, delta, *, with_events=True, bypass_busy_queue=False
    ):
        final_state.update(delta)

    class _Runner:
        async def run_async(self, **_kw):
            for event in ():  # pragma: no cover - empty async generator
                yield event

    monkeypatch.setattr(agent_runner, "get_session_service", lambda: _Svc())
    monkeypatch.setattr(agent_runner, "get_runner", lambda **_kw: _Runner())
    monkeypatch.setattr(agent_runner, "update_session_state", _update_session_state)
    monkeypatch.setattr(agent_runner, "mark_session_busy", lambda *_a: None)
    monkeypatch.setattr(agent_runner, "mark_session_idle", lambda *_a: None)
    async def _no_queued_deltas(*_a):
        return None

    monkeypatch.setattr(agent_runner, "flush_queued_deltas_inline", _no_queued_deltas)
    r2_deletes: list[list[str]] = []
    monkeypatch.setattr(
        "app.services.media.delete_objects", lambda keys: r2_deletes.append(list(keys))
    )
    return agent_runner, r2_deletes


async def test_agent_archive_keeps_shadow_media(db, user, monkeypatch, fake_redis):
    """Archiving a chat post keeps its shadow and media: the agent never deletes forever."""
    mine = make_post(db, user, content="agent post", status="session_shadow")
    media = make_post_media(db, mine)
    session_post = _session_post(post="agent post", db_post_id=str(mine.id))
    state = _state(posts=[session_post], _user_id=str(user.id))

    assert archive_post_core(state, session_post["id"])["success"] is True
    assert state["archived_posts"][0]["id"] == session_post["id"]

    agent_runner, r2_deletes = _stub_runner(monkeypatch, state)
    await agent_runner.run_agent(str(uuid.uuid4()), user.id, "hi")

    assert db.query(Post).filter(Post.id == mine.id).first() is not None
    assert db.query(PostMedia).filter(PostMedia.id == media.id).first() is not None
    assert r2_deletes == []


async def test_agent_restore_keeps_owned_post_ids_and_clears_foreign_or_missing(
    db, user, second_user, monkeypatch, fake_redis
):
    owned = make_post(db, user, status="session_shadow")
    foreign = make_post(db, second_user, status="session_shadow")
    owned_draft = make_post(db, user, status="draft")
    owned_draft_media = make_post_media(db, owned_draft)
    foreign_draft = make_post(db, second_user, status="draft")
    stamp = "2026-01-01T00:00:00+00:00"
    archived = [
        _session_post(archived_at=stamp, db_post_id=post_id)
        for post_id in (str(owned.id), str(foreign.id), str(owned_draft.id),
                        str(foreign_draft.id), str(uuid.uuid4()))
    ]
    state = _state(archived_posts=archived, _user_id=str(user.id))

    assert restore_last_archived_core(state)["restored_count"] == 5
    assert len(state["_restored_shadow_check"]) == 5
    runner, r2_deletes = _stub_runner(monkeypatch, state)
    await runner.run_agent(str(uuid.uuid4()), user.id, "restore")

    assert [p.get("db_post_id") for p in state["posts"]] == [
        str(owned.id), None, str(owned_draft.id), None, None,
    ]
    assert db.query(Post).filter(Post.id == owned_draft.id).one().status == "draft"
    assert db.query(PostMedia).filter(PostMedia.id == owned_draft_media.id).first() is not None
    assert db.query(Post).filter(Post.id == foreign_draft.id).first() is not None
    assert state["_restored_shadow_check"] == []



async def test_thread_edit_syncs_the_shadow_segments_after_the_run(
    db, user, monkeypatch, fake_redis
):
    """Thread tools only mutate session state; the shadow is re-homed post-run.

    Schedule / publish / preview all read the shadow ``Post`` + ``PostSegment``
    rows, so a broken sync means the user publishes the text they just edited
    away — with no error anywhere.
    """
    shadow = make_thread_post(db, user, parts=["one", "two", "three"])
    session_post = _session_post(
        post="one", parts=["one", "two", "three"], is_thread=True,
        db_post_id=str(shadow.id),
    )
    state = _state(
        posts=[session_post], _user_id=str(user.id),
        social_connection_platform="x",
    )

    result = thread_edit_part_core(state, session_post["id"], 2, "two EDITED")
    assert result["success"] is True
    assert state["_thread_shadow_sync"] == [session_post["id"]]
    # The prior thread is snapshotted for undo before the mutation.
    snapshot = state["archived_posts"][-1]
    assert snapshot["parts"] == ["one", "two", "three"]
    assert snapshot["original_post_id"] == session_post["id"]

    agent_runner, _r2 = _stub_runner(monkeypatch, state)
    await agent_runner.run_agent(str(uuid.uuid4()), user.id, "hi")

    db.expire_all()
    refreshed = db.query(Post).filter(Post.id == shadow.id).one()
    segments = (
        db.query(PostSegment)
        .filter(PostSegment.post_id == shadow.id)
        .order_by(PostSegment.position)
        .all()
    )
    assert refreshed.content == "one"
    assert [s.content for s in segments] == ["two EDITED", "three"]
    assert state["_thread_shadow_sync"] == []


@pytest.mark.parametrize("repeats", [2, 3])
def test_repeated_thread_edits_do_not_duplicate_the_sync_entry(repeats):
    """``_thread_shadow_sync`` is a dedup list, not an append log.

    The runner walks it once per id; duplicates would re-run
    ``sync_shadow_thread_text`` on the same post, which re-parks and re-numbers
    segments for no reason.
    """
    session_post = _session_post(
        post="one", parts=["one", "two"], is_thread=True, db_post_id=str(uuid.uuid4()),
    )
    state = _state(posts=[session_post], social_connection_platform="x")

    for i in range(repeats):
        assert thread_edit_part_core(
            state, session_post["id"], 2, f"two v{i}"
        )["success"] is True

    assert state["_thread_shadow_sync"] == [session_post["id"]]
