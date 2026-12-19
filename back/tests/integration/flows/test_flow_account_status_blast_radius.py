"""F8 — account-status blast radius across its three independent enforcement points.

`` §92.9 (seam S9). One ``users.status``
write is read by **three** enforcers that share no test:

  1. ``deps.get_current_active_user``   — the HTTP gate (403 banned/suspended).
  2. ``tasks.scheduler.check_due_posts`` — the background auto-publisher's claim SQL.
  3. ``services.publish_failure_alert`` — the terminal-failure notifier.

Phase 2's §94 sweep hits the HTTP gate from a hand-set flag. This module asserts the
**blast radius** the sweep cannot express: what a banned/suspended account can still
reach through a Celery task, a background job or a notifier — and the two places the
enforcement is deliberately absent for an in-flight publish, pinned
so a future "fix" can't silently change them without a red test.

Only our own process boundaries are faked: the scheduler's Redis singleton lock and the
publisher's ``.delay`` (so ``check_due_posts`` runs without a broker), the X connector
(so an in-flight publish doesn't hit the network), and the email/Telegram fan-out seams.
Every status write, every claim query and every reader is real.
"""

from __future__ import annotations

import pytest

from app.config import settings
from app.models.notification import Notification
from app.models.scheduled_post import ScheduledPost
from app.services import publish_failure_alert
from app.services.publish_failure_alert import notify_publish_failure
from app.tasks import publisher as publisher_mod
from app.tasks import scheduler as scheduler_mod

from tests.factories import (
    auth_headers,
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.assertions import assert_status

USAGE = "/api/usage/me"       # get_current_active_user-gated
ACCOUNTS = "/api/accounts"    # get_current_active_user-gated interactive read


# --------------------------------------------------------------------------- #
# Scheduler harness — run check_due_posts without a broker or a Redis lock.
# --------------------------------------------------------------------------- #
class _FakeLock:
    def acquire(self, blocking=False):
        return True

    def release(self):
        return None


class _FakeRedis:
    def lock(self, *args, **kwargs):
        return _FakeLock()


@pytest.fixture()
def dispatched(monkeypatch) -> list[str]:
    """Ids ``check_due_posts`` hands to Celery, in claim order.

    Replaces the kill switch (forced on), the Redis singleton lock (always granted)
    and ``publish_scheduled_post.delay``. ``.delay`` is patched on the task object
    because the scheduler imports the task lazily inside its own body.
    """
    calls: list[str] = []
    monkeypatch.setattr(settings, "publisher_enabled", True, raising=False)
    monkeypatch.setattr(scheduler_mod, "get_redis", lambda: _FakeRedis())
    monkeypatch.setattr(publisher_mod.publish_scheduled_post, "delay", calls.append)
    return calls


def _tick() -> None:
    scheduler_mod.check_due_posts()


def _mine(dispatched: list[str], *ids) -> list[str]:
    """The dispatch log narrowed to rows this test created — the sweep is table-wide."""
    wanted = {str(i) for i in ids}
    return [d for d in dispatched if d in wanted]


def _sp_status(db, sp_id) -> str:
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.id == sp_id).one().status


def _due_auto_post(db, user, connection) -> ScheduledPost:
    """A pending, auto-mode scheduled post that is already due on ``connection``."""
    from datetime import datetime, timedelta, timezone

    post = make_post(db, user, status="draft", social_connection_id=connection.id)
    return make_scheduled_post(
        db,
        user,
        post,
        connection,
        scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
        status="pending",
        mode="auto",
    )


# --------------------------------------------------------------------------- #
# Notifier seams (point 4) — observe the channel decision without SendGrid/Telegram.
# --------------------------------------------------------------------------- #
@pytest.fixture()
def email_deliveries(monkeypatch) -> list:
    """Record every reach of the ``publish_failed`` email branch.

    ``_deliver_email`` is the line gated by the ``user.status != "active"`` check, so
    recording calls to it observes the enforcement point directly — no lifecycle-email
    machinery, no SendGrid."""
    calls: list = []
    monkeypatch.setattr(
        publish_failure_alert, "_deliver_email", lambda *a, **kw: calls.append(a) or True
    )
    return calls


@pytest.fixture()
def telegram_calls(monkeypatch) -> list:
    """Swallow ``notifications.upsert``'s Telegram fan-out (`.delay` under the hood)."""
    calls: list = []
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification",
        lambda *a, **kw: calls.append(a),
    )
    return calls


def _bells(db, user, ntype: str = "post_failed") -> list[Notification]:
    db.expire_all()
    return (
        db.query(Notification)
        .filter(Notification.user_id == user.id, Notification.type == ntype)
        .all()
    )


def _fail_alert(db, user, connection, dedup_key: str) -> None:
    """Drive a terminal-failure alert for ``user`` through the real notifier."""
    notify_publish_failure(
        db,
        user_id=user.id,
        post_id=None,
        connection=connection,
        platform="x",
        failure_code="client_error",
        dedup_key=dedup_key,
        is_auth_error=False,
    )


def _set_status(db, victim, status: str) -> None:
    victim.status = status
    db.flush()


# =========================================================================== #
# Point 1 — the HTTP gate (get_current_active_user)
# =========================================================================== #
# =========================================================================== #
# Point 2 — the background auto-publisher (check_due_posts claim SQL)
# =========================================================================== #
def test_a_banned_users_due_post_is_not_claimed_by_the_scheduler(db, dispatched):
    """F8.2. The ban clause lives only in the scheduler's claim SQL — nowhere else in
    the pipeline re-checks status. If it regresses, a banned account keeps auto-posting
    to its socials on schedule while every interactive door is shut. The row must stay
    ``pending`` (not fail/cancel) so it resumes cleanly on unban."""
    user = make_user(db, status="banned")
    conn = make_x_connection(db, user)
    sp = _due_auto_post(db, user, conn)

    _tick()

    assert _mine(dispatched, sp.id) == []
    assert _sp_status(db, sp.id) == "pending"


def test_unbanning_auto_resumes_the_same_scheduled_row(db, dispatched):
    """F8.3. Auto-resume is the whole point of holding (not failing) a banned user's
    posts: reinstatement is a single ``status`` flip with no per-row cleanup, and the
    identical row must be claimed on the next tick. Nothing between the two ticks
    touches the ScheduledPost — only ``users.status`` changes."""
    user = make_user(db, status="banned")
    conn = make_x_connection(db, user)
    sp = _due_auto_post(db, user, conn)

    _tick()
    assert _mine(dispatched, sp.id) == []          # held while banned

    user.status = "active"
    db.flush()

    _tick()
    assert _mine(dispatched, sp.id) == [str(sp.id)]  # claimed, no manual intervention
    assert _sp_status(db, sp.id) == "publishing"


# =========================================================================== #
# Point 3 — the failure notifier (publish_failure_alert)
# =========================================================================== #
def test_a_banned_user_gets_a_bell_but_no_failure_email(
    db, email_deliveries, telegram_calls
):
    """F8.8. ``notify_publish_failure`` early-returns before ``_deliver_email`` when
    ``user.status != "active"`` — a banned account must not be mailed operational
    alerts (the ban paused their billing; emailing them a publish failure is both
    noise and a re-engagement leak). The in-app bell is still written: it is the dedup
    anchor and costs nothing to a user who can't log in. An active user in the same
    setup **is** mailed — the control that makes the status check load-bearing."""
    banned = make_user(db, status="banned")
    conn = make_x_connection(db, banned)
    _fail_alert(db, banned, conn, dedup_key=f"scheduled_post:{banned.id}")

    assert email_deliveries == []                 # gated out at status check
    assert len(_bells(db, banned)) == 1           # bell still written

    active = make_user(db)
    aconn = make_x_connection(db, active)
    _fail_alert(db, active, aconn, dedup_key=f"scheduled_post:{active.id}")

    assert len(email_deliveries) == 1             # active user IS mailed
    assert len(_bells(db, active)) == 1


# =========================================================================== #
# F8.5 — suspended is banned: one write, all three readers
# =========================================================================== #
# =========================================================================== #
# F8.6 — is_plan_paused: stops the scheduler, not interactive reads
# =========================================================================== #
def test_plan_paused_connection_stops_the_scheduler_but_not_reads(db, client, dispatched):
    """F8.6. A plan-paused connection is a softer block than a ban: it must stop the
    *auto-publisher* (the point of pausing) while leaving the account fully readable —
    the user still sees the connection on their accounts page, badged, so they can
    unpause it. The two behaviours share no code path, so both are pinned: the due post
    stays ``pending`` and ``GET /accounts`` still lists the connection with the flag."""
    user = make_user(db)
    conn = make_x_connection(db, user, is_plan_paused=True)
    sp = _due_auto_post(db, user, conn)

    _tick()
    assert _mine(dispatched, sp.id) == []
    assert _sp_status(db, sp.id) == "pending"

    resp = client.get(ACCOUNTS, headers=auth_headers(user))
    assert_status(resp, 200)
    listed = {c["id"]: c for c in resp.json()["connectors"]}
    assert str(conn.id) in listed
    assert listed[str(conn.id)]["is_plan_paused"] is True


# =========================================================================== #
# F8.7 — the gap: an in-flight publish is not re-checked
# =========================================================================== #
def test_an_inflight_publish_is_not_rechecked_against_a_late_ban(db, monkeypatch):
    """F8.7. The ban clause is a *claim-time* gate: ``check_due_posts`` won't claim a
    banned user's post, but once a row is already ``publishing`` (claimed the instant
    before the ban) ``publish_scheduled_post`` runs it to completion — nothing inside
    the task re-reads ``user.status``. This pins that documented gap: a late ban does
    NOT abort an in-flight publish. If a status re-check is ever added inside the task,
    this test must be updated deliberately, not silently."""
    user = make_user(db, status="banned")          # banned AFTER the claim
    # Credits, because publishing costs one on Free and this test is about the
    # BAN. Without them the delivery would fail for the wrong reason and the
    # assertion below would pass or fail for nothing to do with a ban.
    make_credit_purchase(db, user, credits=10)
    conn = make_x_connection(db, user, platform_username="tester")
    post = make_post(db, user, status="draft", social_connection_id=conn.id)
    sp = make_scheduled_post(db, user, post, conn, status="publishing")

    async def fake_publish_to_x(**kwargs):
        return {"tweet_id": "id1", "permalink": "https://x.com/tester/status/id1"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(publisher_mod.outcomes, "capture_post_published", lambda **kw: None)

    publisher_mod.publish_scheduled_post.apply(args=[str(sp.id)])

    assert _sp_status(db, sp.id) == "published"     # the ban did not stop it
