"""A removed Auto-plug never sends (finding 1).

Right before each send, under the run's row lock, the engine re-reads the
post's plug and the grant that set it (``plugs.check._gate``): a plug removed
or an action unset → that action is dropped; the grant revoked, its publish
scope gone, AI publishing off or paused → nothing goes, the run says why. A
grant's revoke or publish-scope removal also drops a firing run's unsent
actions in its own transition (``runs.remove_grant_plugs``); an action already
``sending`` stays with its worker.

The network is stubbed at ``plugs.fire``, as ``test_auto_plug.py`` does;
the rows, the claim, the revoke and the scope change are real.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ
from app.models.mcp_oauth import McpOAuthGrant
from app.models.notification import Notification
from app.models.post_plug_run import (
    ACTION_DONE, ACTION_FAILED, ACTION_NONE, ACTION_PENDING, ACTION_SENDING,
    CANCELED, FAILED, FIRED, FIRING, WATCHING, PostPlugRun,
)
from app.schemas.auto_plug import AutoPlugInput
from app.services.plugs import check, codes, fire, runs
from tests.factories import make_post, make_scheduled_post, make_x_connection
from tests.unit.mcp._caller import connect_client

pytestmark = pytest.mark.integration


def _now() -> datetime:
    return datetime.now(timezone.utc)


class _Net:
    def __init__(self, monkeypatch, likes=12):
        self.likes, self.replies, self.reposts = likes, [], []
        self.reply_errors: list = []
        self.repost_errors: list = []

        async def read(db, connection, platform, root):
            return self.likes, "cid-1"

        async def reply(db, **kw):
            self.replies.append(kw)
            if self.reply_errors:
                raise self.reply_errors.pop(0)
            return "r-1", "https://x.com/u/status/r-1"

        async def repost(db, connection, **kw):
            self.reposts.append(kw)
            if self.repost_errors:
                raise self.repost_errors.pop(0)
            return "rp-1"

        monkeypatch.setattr(fire, "read_likes", read)
        monkeypatch.setattr(fire, "send_reply", reply)
        monkeypatch.setattr(fire, "send_repost", repost)
        monkeypatch.setattr("app.services.publish.reply_pacing.reply_send_floor", lambda *a, **kw: None)


def _granted_post(db, user, conn, *, grant_id, reply="More here", repost=True):
    return make_post(
        db, user, status="published", social_connection_id=conn.id,
        plug_min_likes=10, plug_window_minutes=60, plug_reply=reply, plug_repost=repost,
        plug_mcp_grant_id=grant_id,
    )


def _run(db, user, post, conn, root="111") -> PostPlugRun:
    row = make_scheduled_post(
        db, user, post, conn, status="published", platform_post_id=root,
        platform_post_ids=[root], published_part_count=1, published_at=_now(),
    )
    runs.start_for_delivery(db, row)
    db.commit()
    return db.query(PostPlugRun).filter(PostPlugRun.scheduled_post_id == row.id).one()


def _firing(db, run, *, reply=ACTION_PENDING, repost=ACTION_PENDING) -> PostPlugRun:
    """The run past its threshold with its actions as given (a retry's pending too)."""
    run.status, run.reply_status, run.repost_status = FIRING, reply, repost
    run.likes_at_fire, run.threshold_reached_at = 12, _now()
    run.next_check_at = _now() + timedelta(minutes=2)
    db.commit()
    return run


def _turn(db, run) -> PostPlugRun:
    run.next_check_at = _now() - timedelta(seconds=1)
    db.commit()
    token, ids = check.claim_due(db)
    assert run.id in ids
    asyncio.run(check.process(db, run.id, token))
    db.refresh(run)
    return run


@pytest.fixture()
def granted(db, user):
    conn = make_x_connection(db, user)
    _client, grant_id, _scopes = connect_client(db, user)
    db.commit()
    return conn, grant_id


# --- qa's path: Disconnect while the repost is still pending -----------------


def test_disconnect_drops_a_pending_repost_and_the_worker_sends_nothing(db, user, monkeypatch, granted):
    from app.services.mcp_grants import revoke_grant

    net = _Net(monkeypatch)
    conn, grant_id = granted
    post = _granted_post(db, user, conn, grant_id=grant_id, reply="")
    run = _firing(db, _run(db, user, post, conn), reply=ACTION_NONE)

    revoke_grant(db, user, grant_id)  # the Settings Disconnect
    db.refresh(run)
    assert (run.status, run.repost_status, run.error_code) == (CANCELED, ACTION_NONE, codes.PLUG_REMOVED)
    assert run.next_check_at is None

    # Even when the beat still holds it (claimed before the revoke), nothing goes.
    run.status, run.repost_status, run.error_code = FIRING, ACTION_PENDING, None
    db.commit()
    run = _turn(db, run)
    assert net.reposts == [] and net.replies == []
    assert (run.status, run.repost_status, run.error_code) == (CANCELED, ACTION_NONE, codes.PLUG_REMOVED)


def test_a_sent_reply_stays_and_its_pending_repost_is_dropped(db, user, monkeypatch, granted):
    from app.services.mcp_grants import revoke_grant

    net = _Net(monkeypatch)
    conn, grant_id = granted
    run = _firing(db, _run(db, user, _granted_post(db, user, conn, grant_id=grant_id), conn), reply=ACTION_DONE)
    revoke_grant(db, user, grant_id)
    db.refresh(run)
    assert (run.status, run.reply_status, run.repost_status) == (FIRED, ACTION_DONE, ACTION_NONE)
    assert run.error_code == codes.PLUG_REMOVED and net.reposts == []


def test_a_sending_action_is_left_to_its_worker_and_its_sibling_never_goes(db, user, monkeypatch, granted):
    from app.services.mcp_grants import revoke_grant

    net = _Net(monkeypatch)
    conn, grant_id = granted
    run = _firing(db, _run(db, user, _granted_post(db, user, conn, grant_id=grant_id), conn), reply=ACTION_SENDING)
    revoke_grant(db, user, grant_id)
    db.refresh(run)
    assert (run.status, run.reply_status, run.repost_status) == (FIRING, ACTION_SENDING, ACTION_NONE)
    # Its worker records the reply that went out, and the run settles fired.
    run.reply_status = ACTION_DONE
    db.commit()
    check._finish(db, run)
    db.refresh(run)
    assert run.status == FIRED and net.reposts == []


def test_a_failed_action_and_a_dropped_one_settle_failed_with_one_bell(db, user, monkeypatch, granted):
    from app.services.mcp_grants import revoke_grant

    net = _Net(monkeypatch)
    conn, grant_id = granted
    run = _run(db, user, _granted_post(db, user, conn, grant_id=grant_id), conn)
    run = _firing(db, run, reply=ACTION_FAILED)
    run.error_code = codes.REFUSED
    db.commit()
    revoke_grant(db, user, grant_id)
    db.refresh(run)
    assert run.repost_status == ACTION_NONE and run.next_check_at is not None
    run = _turn(db, run)
    assert (run.status, run.error_code) == (FAILED, codes.REFUSED) and net.reposts == []
    assert db.query(Notification).filter(Notification.dedup_key == f"auto_plug:{run.id}").count() == 1


def test_publish_scope_removal_drops_the_pending_actions(db, user, monkeypatch, granted):
    from app.services.mcp_grants import update_grant_scopes

    net = _Net(monkeypatch)
    conn, grant_id = granted
    run = _firing(db, _run(db, user, _granted_post(db, user, conn, grant_id=grant_id), conn))
    update_grant_scopes(db, user, grant_id, [SCOPE_READ, SCOPE_DRAFTS])
    db.refresh(run)
    assert (run.status, run.reply_status, run.repost_status) == (CANCELED, ACTION_NONE, ACTION_NONE)
    assert net.replies == [] and net.reposts == []


# --- the send-time gate ------------------------------------------------------


def test_the_user_removing_the_plug_while_another_run_watches_stops_the_firing_one(db, user, monkeypatch):
    net = _Net(monkeypatch)
    conn = make_x_connection(db, user)
    other = make_x_connection(db, user, platform_user_id="2", platform_username="other")
    post = make_post(db, user, status="published", social_connection_id=conn.id,
                     plug_min_likes=10, plug_window_minutes=60, plug_reply="More", plug_repost=True)
    firing = _firing(db, _run(db, user, post, conn))
    watching = _run(db, user, post, other, root="222")
    runs.save_plug(db, post, AutoPlugInput(plug_min_likes=None))  # the web app's Remove
    db.refresh(watching)
    assert watching.status == CANCELED
    firing = _turn(db, firing)
    assert net.replies == [] and net.reposts == []
    assert (firing.status, firing.error_code) == (CANCELED, codes.PLUG_REMOVED)


def test_an_action_unset_after_the_threshold_is_not_sent(db, user, monkeypatch):
    net = _Net(monkeypatch)
    conn = make_x_connection(db, user)
    other = make_x_connection(db, user, platform_user_id="2", platform_username="other")
    post = make_post(db, user, status="published", social_connection_id=conn.id,
                     plug_min_likes=10, plug_window_minutes=60, plug_reply="More", plug_repost=True)
    firing = _firing(db, _run(db, user, post, conn))
    _run(db, user, post, other, root="222")
    runs.save_plug(db, post, AutoPlugInput(plug_repost=False))
    firing = _turn(db, firing)
    assert len(net.replies) == 1 and net.reposts == []
    assert (firing.status, firing.reply_status, firing.repost_status) == (FIRED, ACTION_DONE, ACTION_NONE)


@pytest.mark.parametrize("change, code", [
    ("app_paused", codes.APP_PAUSED),
    ("account_paused", codes.APP_PAUSED),
    ("revoked_outside_the_lifecycle", codes.APP_DENIED),
    ("ai_publishing_off", codes.APP_DENIED),
])
def test_a_grant_unfit_to_deliver_sends_nothing(db, user, monkeypatch, granted, change, code):
    net = _Net(monkeypatch)
    conn, grant_id = granted
    run = _firing(db, _run(db, user, _granted_post(db, user, conn, grant_id=grant_id), conn))
    grant = db.get(McpOAuthGrant, grant_id)
    if change == "app_paused":
        grant.paused_at = _now()
    elif change == "account_paused":
        user.mcp_access_paused_at = _now()
    elif change == "revoked_outside_the_lifecycle":
        grant.revoked_at = _now()
    else:
        monkeypatch.setattr("app.config.settings.mcp_publish_enabled", False)
    db.commit()
    run = _turn(db, run)
    assert net.replies == [] and net.reposts == []
    assert (run.status, run.reply_status, run.repost_status, run.error_code) == (
        CANCELED, ACTION_NONE, ACTION_NONE, code)
    assert runs.summary(run, None)["reason"] == codes.REASON_TEXT[code]


def test_a_healthy_grants_plug_fires(db, user, monkeypatch, granted):
    net = _Net(monkeypatch)
    conn, grant_id = granted
    run = _run(db, user, _granted_post(db, user, conn, grant_id=grant_id), conn)
    assert run.status == WATCHING
    run = _turn(db, run)  # likes 12 ≥ 10: fires in the same turn
    assert (run.status, run.reply_status, run.repost_status) == (FIRED, ACTION_DONE, ACTION_DONE)
    assert len(net.replies) == 1 and len(net.reposts) == 1 and run.error_code is None
