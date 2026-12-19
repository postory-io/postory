"""A grant's stop and the writes beside it, on two real backends.

The grant-stop path (Disconnect, ``mcp_grants.revoke_grant`` → ``revoke_row`` →
``mcp_cancel.cancel_grant_deliveries``) undoes what an AI app set: its repeat
series, its Auto-plugs and their runs. Each of its writes is conditional on the
state at write time, never on ids or a grant read earlier:

* a Disconnect that waits while the user saves a plug of their own by hand
  keeps the user's new plug and its runs (qa round 2: it cleared both);
* a repeat copy made while its plug's grant is being revoked is not made with
  that plug (the spawn holds the grant; the stop waits or the spawn skips);
* the copy's delivery rows are written only under the live grant: a revoke
  that lands between the copy and its rows leaves the copy unqueued;
* a send never goes while the plug's grant row is held by its revoke.

Sequenced without sleeps: one side holds its lock, the other runs until
Postgres shows it waiting (``pg_locks``), then the first goes on.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.mcp.oauth_provider import MCP_SCOPES
from app.models.mcp_oauth import McpOAuthGrant
from app.models.post import Post
from app.models.post_plug_run import ACTION_PENDING, CANCELED, FIRING, WATCHING, PostPlugRun
from app.models.user import User
from tests.factories import make_post, make_scheduled_post, make_x_connection
from tests.support.concurrency import RACE_MARKS, committed_user, real_session_local, second_session

pytestmark = RACE_MARKS


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _grant(s, user) -> uuid.UUID:
    grant = McpOAuthGrant(
        user_id=user.id, client_id=f"race-{uuid.uuid4().hex[:8]}",
        scopes=list(MCP_SCOPES), token_version=user.token_version or 0,
    )
    s.add(grant)
    s.flush()
    return grant.id


def _wait_until_blocked(probe, pid, timeout=10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        waiting = probe.execute(
            text("SELECT count(*) FROM pg_locks WHERE pid = :pid AND NOT granted"), {"pid": pid}
        ).scalar()
        probe.rollback()
        if waiting:
            return
        time.sleep(0.02)
    raise AssertionError("the other session never waited on a lock")


def _disconnect_in_thread(user_id, grant_id, outcome) -> threading.Thread:
    """``DELETE /api/mcp/grants/{id}``'s service call on its own backend."""
    started = threading.Event()

    def run():
        from app.services.mcp_grants import revoke_grant

        with second_session() as s:
            outcome["pid"] = s.execute(text("SELECT pg_backend_pid()")).scalar()
            started.set()
            try:
                revoke_grant(s, s.get(User, user_id), grant_id)
            except Exception as exc:  # noqa: BLE001 — asserted by the test
                outcome["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert started.wait(10)
    return thread


def test_a_disconnect_keeps_the_plug_the_user_saved_by_hand_while_it_waited():
    from app.schemas.auto_plug import AutoPlugInput
    from app.services import posts as posts_service
    from app.services.plugs import runs as plug_runs

    with real_session_local(), committed_user(fund=True) as user:
        with second_session() as seed:
            owner = seed.get(User, user.id)
            conn = make_x_connection(seed, owner, platform_user_id="1", platform_username="me")
            grant_id = _grant(seed, owner)
            post = make_post(
                seed, owner, status="published", social_connection_id=conn.id, content="Launch",
                plug_min_likes=10, plug_window_minutes=60, plug_repost=True, plug_mcp_grant_id=grant_id,
            )
            row = make_scheduled_post(
                seed, owner, post, conn, status="published", platform_post_id="111",
                platform_post_ids=["111"], published_part_count=1, published_at=_now(),
            )
            plug_runs.start_for_delivery(seed, row)
            seed.commit()
            post_id = post.id

        outcome: dict = {}
        with second_session() as web, second_session() as probe:
            # The user's manual save in the web app holds the post (``routes/posts``).
            held, _conn = posts_service.get_post(web, web.get(User, user.id), post_id, for_update=True)
            thread = _disconnect_in_thread(user.id, grant_id, outcome)
            _wait_until_blocked(probe, outcome["pid"])  # the Disconnect waits on the post
            plug_runs.save_plug(web, held, AutoPlugInput(plug_min_likes=25, plug_repost=True))
            thread.join(20)
            assert not thread.is_alive(), "the Disconnect never finished"
        assert "error" not in outcome, outcome.get("error")

        with second_session() as check:
            kept = check.get(Post, post_id)
            assert (kept.plug_min_likes, kept.plug_repost, kept.plug_mcp_grant_id) == (25, True, None)
            run = check.query(PostPlugRun).filter(PostPlugRun.post_id == post_id).one()
            assert (run.status, run.error_code) == (WATCHING, None)
            assert check.get(McpOAuthGrant, grant_id).revoked_at is not None


def test_a_disconnect_after_the_save_of_the_same_values_still_removes_the_apps_plug():
    """The other order of the same pair: a resend keeps the app's plug its owner, so the
    Disconnect that follows removes it and cancels its run."""
    from app.schemas.auto_plug import AutoPlugInput
    from app.services import posts as posts_service
    from app.services.plugs import runs as plug_runs

    with real_session_local(), committed_user(fund=True) as user:
        with second_session() as seed:
            owner = seed.get(User, user.id)
            conn = make_x_connection(seed, owner, platform_user_id="1", platform_username="me")
            grant_id = _grant(seed, owner)
            post = make_post(
                seed, owner, status="published", social_connection_id=conn.id, content="Launch",
                plug_min_likes=10, plug_window_minutes=60, plug_repost=True, plug_mcp_grant_id=grant_id,
            )
            row = make_scheduled_post(
                seed, owner, post, conn, status="published", platform_post_id="111",
                platform_post_ids=["111"], published_part_count=1, published_at=_now(),
            )
            plug_runs.start_for_delivery(seed, row)
            seed.commit()
            post_id = post.id

        outcome: dict = {}
        with second_session() as web, second_session() as probe:
            held, _conn = posts_service.get_post(web, web.get(User, user.id), post_id, for_update=True)
            thread = _disconnect_in_thread(user.id, grant_id, outcome)
            _wait_until_blocked(probe, outcome["pid"])
            plug_runs.save_plug(web, held, AutoPlugInput(plug_min_likes=10, plug_repost=True))
            thread.join(20)
        assert "error" not in outcome, outcome.get("error")
        with second_session() as check:
            gone = check.get(Post, post_id)
            assert (gone.plug_min_likes, gone.plug_mcp_grant_id) == (None, None)
            run = check.query(PostPlugRun).filter(PostPlugRun.post_id == post_id).one()
            assert (run.status, run.error_code) == (CANCELED, "plug_removed")


def test_a_repeat_copy_made_while_its_plugs_grant_is_revoked_does_not_carry_that_plug(monkeypatch):
    from app.services.posts import repeat

    with real_session_local(), committed_user(fund=True) as user:
        with second_session() as seed:
            owner = seed.get(User, user.id)
            conn = make_x_connection(seed, owner, platform_user_id="1", platform_username="me")
            grant_id = _grant(seed, owner)
            anchor = (_now() - timedelta(hours=1)).replace(microsecond=0)
            origin = make_post(
                seed, owner, status="published", social_connection_id=conn.id, content="Weekly tip",
                repeat_interval="1d", plug_min_likes=10, plug_window_minutes=60, plug_repost=True,
                plug_mcp_grant_id=grant_id,
            )
            make_scheduled_post(
                seed, owner, origin, conn, status="published", scheduled_at=anchor,
                platform_post_id="111", platform_post_ids=["111"], published_part_count=1, published_at=anchor,
            )
            seed.commit()
            origin_id = origin.id

        outcome: dict = {}
        probe_cm = second_session()
        probe = probe_cm.__enter__()
        paused = repeat._paused

        def revoke_while_the_origin_is_held(db, held_origin):
            # The spawn holds the origin here; the Disconnect starts and waits on it.
            outcome["thread"] = _disconnect_in_thread(user.id, grant_id, outcome)
            _wait_until_blocked(probe, outcome["pid"])
            return paused(db, held_origin)

        monkeypatch.setattr(repeat, "_paused", revoke_while_the_origin_is_held)
        try:
            with second_session() as tick:
                made = repeat.spawn_one(tick, origin_id, now=_now())
            outcome["thread"].join(20)
            assert not outcome["thread"].is_alive(), "the Disconnect never finished"
        finally:
            probe_cm.__exit__(None, None, None)
        assert "error" not in outcome, outcome.get("error")

        with second_session() as check:
            copies = check.query(Post).filter(Post.repeat_source_id == origin_id).all()
            # Either no copy this tick (the stop was in flight), or one without the revoked app's plug.
            assert all(c.plug_mcp_grant_id is None and c.plug_min_likes is None for c in copies), [
                (c.plug_mcp_grant_id, c.plug_min_likes) for c in copies
            ]
            assert made is None or made in {c.id for c in copies}
            stopped = check.get(Post, origin_id)
            assert (stopped.plug_min_likes, stopped.plug_mcp_grant_id) == (None, None)
            assert stopped.repeat_interval == "1d"  # the user's own series goes on


def test_a_send_waits_while_the_plugs_grant_is_held_by_its_revoke(monkeypatch):
    from app.services.plugs import check, fire
    from app.services.plugs import runs as plug_runs

    sent: list = []

    async def read(db, connection, platform, root):
        return 12, "cid-1"

    async def repost(db, connection, **kw):
        sent.append(kw)
        return "rp-1"

    monkeypatch.setattr(fire, "read_likes", read)
    monkeypatch.setattr(fire, "send_repost", repost)

    with real_session_local(), committed_user(fund=True) as user:
        with second_session() as seed:
            owner = seed.get(User, user.id)
            conn = make_x_connection(seed, owner, platform_user_id="1", platform_username="me")
            grant_id = _grant(seed, owner)
            post = make_post(
                seed, owner, status="published", social_connection_id=conn.id, content="Launch",
                plug_min_likes=10, plug_window_minutes=60, plug_repost=True, plug_mcp_grant_id=grant_id,
            )
            row = make_scheduled_post(
                seed, owner, post, conn, status="published", platform_post_id="111",
                platform_post_ids=["111"], published_part_count=1, published_at=_now(),
            )
            plug_runs.start_for_delivery(seed, row)
            seed.commit()
            run = seed.query(PostPlugRun).filter(PostPlugRun.scheduled_post_id == row.id).one()
            run.status, run.repost_status, run.likes_at_fire = FIRING, ACTION_PENDING, 12
            run.threshold_reached_at, run.next_check_at = _now(), _now() - timedelta(seconds=1)
            seed.commit()
            run_id = run.id

        with second_session() as revoke, second_session() as worker:
            # A revoke's first step: the grant row, held (``revoke_grant``).
            revoke.query(McpOAuthGrant).filter(McpOAuthGrant.id == grant_id).with_for_update().one()
            token, ids = check.claim_due(worker)
            assert run_id in ids
            asyncio.run(check.process(worker, run_id, token))
            assert sent == []
            revoke.rollback()
        with second_session() as look:
            later = look.get(PostPlugRun, run_id)
            assert (later.status, later.repost_status) == (FIRING, ACTION_PENDING)
            assert later.next_check_at > _now()  # asked again soon
