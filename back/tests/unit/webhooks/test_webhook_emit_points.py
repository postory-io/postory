"""Webhook events fire at the real points, once per outcome.

The publisher runs for real (only the X connector is faked, as in the
part-chain suite): a thread whose parts wait reports ``post.published`` once,
when the last part is out, on both paths; a failed part reports ``post.failed``
once. ``post.scheduled`` comes from ``schedule_post``, ``reply.received`` from
the received-replies store of a refresh (or the chat's live read of one post),
``import.completed`` from the
run's landing. Deliveries are recorded, never sent.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.webhook import WebhookDelivery, WebhookEndpoint, WebhookEvent
from app.models.x_import import XImportRun
from app.services import publish_failure_codes as failure_codes
from app.services.webhooks import signing
from tests.factories import make_credit_purchase, make_post, make_threads_connection, make_user, make_x_connection
from tests.integration.tasks._chain_support import (  # noqa: F401  (fixture import)
    direct_row,
    fresh,
    make_due,
    plain_snapshot,
    run_direct,
    run_dispatched,
    run_scheduled,
    scheduled_row,
    thread_post,
    tick,
    x,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def recorded(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr("app.tasks.webhooks.deliver_webhook.delay", lambda delivery_id: sent.append(delivery_id))
    return sent


def _hook(db, user, *events_) -> WebhookEndpoint:
    ep = WebhookEndpoint(
        id=uuid.uuid4(), user_id=user.id, name="hook", url="https://hooks.example.com/in",
        secret=signing.new_secret(), events=list(events_),
    )
    db.add(ep)
    db.commit()
    return ep


def _events(db, user, type_=None) -> list[WebhookEvent]:
    db.expire_all()
    query = db.query(WebhookEvent).filter(WebhookEvent.user_id == user.id)
    if type_:
        query = query.filter(WebhookEvent.type == type_)
    return query.order_by(WebhookEvent.created_at).all()


def _continue(db, x, row) -> dict:
    make_due(db, row)
    before = len(x.dispatched)
    assert tick()["dispatched"] == 1
    kind, payload = x.dispatched[before]
    return run_dispatched(x, kind, payload)


# --------------------------------------------------------------------------- #
# post.published / post.failed
# --------------------------------------------------------------------------- #
def test_a_scheduled_part_chain_reports_published_once_at_the_end(db, x):
    _hook(db, x.user, "post.published", "post.failed")
    post = thread_post(db, x, delays=(60,), comment=None)
    row = scheduled_row(db, x, post)

    assert run_scheduled(row)["status"] == "waiting"
    assert _events(db, x.user) == []  # part 1 out, the chain is not finished

    assert run_scheduled(row)["status"] == "waiting"  # a duplicate task meanwhile
    assert _continue(db, x, row)["status"] == "published"
    assert run_scheduled(fresh(db, row))["status"] != "waiting"  # a late duplicate after the end

    (event,) = _events(db, x.user)
    assert event.type == "post.published"
    data = event.payload["data"]
    assert data["delivery"] == {"id": str(row.id), "kind": "scheduled"}
    assert data["published_parts"] == 2 and data["post_id"] == str(post.id)
    assert data["account"]["platform"] == "x" and data["account"]["handle"] == "owner"
    # An alert reads without a second call: which post, and where it is.
    assert data["post_text"] and data["post_url"].endswith(f"focus={post.id}")
    assert db.query(WebhookDelivery).filter(WebhookDelivery.event_id == event.id).count() == 1


def test_a_direct_part_chain_reports_published_once_at_the_end(db, x):
    _hook(db, x.user, "post.published")
    post = thread_post(db, x, delays=(90,), comment=None)
    row = direct_row(db, x, post, plain_snapshot("part 1", "part 2", delays=[None, 90]))

    assert run_direct(x, post, row)["status"] == "waiting"
    assert run_direct(x, post, row)["status"] == "waiting"  # a broker redelivery
    assert _events(db, x.user) == []
    assert _continue(db, x, row)["status"] == "completed"

    (event,) = _events(db, x.user)
    assert event.type == "post.published"
    assert event.payload["data"]["delivery"] == {"id": str(row.id), "kind": "now"}
    assert event.payload["data"]["published_parts"] == 2
    assert event.payload["data"]["post_text"] == "part 1"  # what went out, not the draft as it is now


def test_a_part_that_fails_after_a_wait_reports_failed_once(db, x, monkeypatch):
    _hook(db, x.user, "post.published", "post.failed")
    post = thread_post(db, x, delays=(60,), comment=None)
    row = direct_row(db, x, post, plain_snapshot("part 1", "part 2", delays=[None, 60]))
    run_direct(x, post, row)

    async def refused(**kwargs):
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="refused")

    monkeypatch.setattr("app.services.x_connector.publish_to_x", refused)
    _continue(db, x, row)
    assert fresh(db, row).status == "failed"
    (event,) = _events(db, x.user)
    assert event.type == "post.failed" and event.payload["data"]["published_parts"] == 1


class _WorkerLost(BaseException):
    """A worker killed right after a commit (SIGKILL, OOM): nothing after it runs."""


def test_an_outcome_event_commits_with_its_status_so_a_worker_lost_after_it_keeps_it(db, x, monkeypatch):
    """P1-003: the event is written in the terminal status's own commit."""
    from app.tasks.publisher import settlement

    _hook(db, x.user, "post.published")
    post = thread_post(db, x, delays=(), comment=None)
    row = direct_row(db, x, post, plain_snapshot("only part"))

    def lost(*args, **kwargs):
        raise _WorkerLost()

    monkeypatch.setattr(settlement, "charge_publish_credit", lost)  # the first step past the commit
    with pytest.raises(_WorkerLost):
        settlement.record_publish_task_outcome(db, row.id, "success")

    assert fresh(db, row).status == "success"
    (event,) = _events(db, x.user)
    assert event.type == "post.published" and event.payload["data"]["delivery"]["id"] == str(row.id)


def test_a_scheduled_outcome_rolled_back_with_its_status_leaves_no_event(db, x):
    from app.services.webhooks import events

    _hook(db, x.user, "post.failed")
    post = thread_post(db, x, delays=(), comment=None)
    row = scheduled_row(db, x, post)
    row.status = "failed"
    row.failure_code = failure_codes.CLIENT_ERROR
    events.post_outcome_for_scheduled(db, row, success=False)
    db.rollback()  # the status write never committed

    assert fresh(db, row).status == "publishing"
    assert _events(db, x.user) == []


def test_a_failing_event_write_never_rolls_back_the_status(db, x, monkeypatch):
    from app.services.webhooks import events
    from app.tasks.publisher.outcomes import commit_scheduled_outcome

    _hook(db, x.user, "post.failed")
    post = thread_post(db, x, delays=(), comment=None)
    row = scheduled_row(db, x, post)

    def broken(*args, **kwargs):
        raise RuntimeError("event insert failed")

    monkeypatch.setattr(events, "emit", broken)
    row.status = "failed"
    row.failure_code = failure_codes.CLIENT_ERROR
    commit_scheduled_outcome(db, row, success=False)

    assert fresh(db, row).status == "failed"
    assert _events(db, x.user) == []


def test_a_scheduled_failure_reports_failed_in_its_commit(db, x):
    from app.tasks.publisher.outcomes import commit_scheduled_outcome

    _hook(db, x.user, "post.failed")
    post = thread_post(db, x, delays=(), comment=None)
    row = scheduled_row(db, x, post)
    row.status = "failed"
    row.failure_code = failure_codes.CLIENT_ERROR
    commit_scheduled_outcome(db, row, success=False)

    (event,) = _events(db, x.user)
    assert event.type == "post.failed" and event.payload["data"]["failure_code"] == failure_codes.CLIENT_ERROR
    message = event.payload["data"]["failure_message"]
    assert message and failure_codes.CLIENT_ERROR not in message
    assert event.payload["data"]["delivery"] == {"id": str(row.id), "kind": "scheduled"}


def test_an_unsubscribed_outcome_writes_nothing(db, x):
    _hook(db, x.user, "post.scheduled")
    post = thread_post(db, x, delays=(), comment=None)
    row = direct_row(db, x, post, plain_snapshot("only part"))
    assert run_direct(x, post, row)["status"] == "completed"
    assert _events(db, x.user) == []


# --------------------------------------------------------------------------- #
# post.scheduled
# --------------------------------------------------------------------------- #
def test_scheduling_a_draft_reports_post_scheduled_once_per_row(db, fake_redis, recorded):
    from app.services.publish.schedule import schedule_entry, schedule_post

    user = make_user(db)
    make_credit_purchase(db, user, credits=10)
    conn = make_x_connection(db, user, platform_user_id="9", platform_username="sched")
    _hook(db, user, "post.scheduled")
    post = make_post(db, user, content="later")
    at = datetime.now(timezone.utc) + timedelta(hours=2)

    result = schedule_post(db, user, post, [schedule_entry(conn.id, at)], mode="auto", created_via="web")

    (event,) = _events(db, user, "post.scheduled")
    (row,) = result.created
    data = event.payload["data"]
    assert data["post_id"] == str(post.id) and data["mode"] == "auto" and data["created_via"] == "web"
    assert data["post_text"] == "later" and data["post_url"].endswith(f"focus={post.id}")
    assert abs(datetime.fromisoformat(data["scheduled_at"]) - at) < timedelta(seconds=1)
    assert data["delivery"] == {"id": str(row.id), "kind": "scheduled"}
    (delivery,) = db.query(WebhookDelivery).filter(WebhookDelivery.event_id == event.id).all()
    assert recorded == [str(delivery.id)]  # enqueued once, after schedule_post's commit


# --------------------------------------------------------------------------- #
# reply.received / import.completed
# --------------------------------------------------------------------------- #
def _run(db, user, conn, *, mode="update", trigger="auto", status="running", kind="update") -> XImportRun:
    run = XImportRun(
        user_id=user.id, social_connection_id=conn.id, requested_posts=0, requested_replies=0,
        kind=kind, trigger=trigger, mode=mode, status=status,
    )
    db.add(run)
    db.commit()
    return run


def _reply(pid: str, posted_at: datetime) -> dict:
    return {
        "platform_post_id": pid, "parent_post_id": "p1", "posted_at": posted_at, "text": f"reply {pid}",
        "author_username": "fan", "author_display_name": "Fan", "permalink": f"https://www.threads.com/@fan/post/{pid}",
    }


def test_an_update_walk_reports_each_new_recent_reply_once(db):
    from app.services.x_data.received_store import upsert_received

    user = make_user(db)
    conn = make_threads_connection(db, user)
    _hook(db, user, "reply.received")
    run = _run(db, user, conn)
    now = datetime.now(timezone.utc)

    inserted = upsert_received(db, conn, run.id, [_reply("r1", now - timedelta(hours=1)), _reply("old", now - timedelta(days=5))])
    assert inserted == {"r1", "old"}
    upsert_received(db, conn, run.id, [_reply("r1", now - timedelta(hours=1))])  # seen again: an update, no event

    (event,) = _events(db, user, "reply.received")
    data = event.payload["data"]
    assert (data["reply_id"], data["text"], data["author"]["username"]) == ("r1", "reply r1", "fan")
    assert data["account"]["connection_id"] == str(conn.id) and data["parent_post_id"] == "p1"


def test_an_initial_import_pages_nobody(db):
    from app.services.x_data.received_store import upsert_received

    user = make_user(db)
    conn = make_threads_connection(db, user)
    _hook(db, user, "reply.received")
    run = _run(db, user, conn, mode="new")
    upsert_received(db, conn, run.id, [_reply("r2", datetime.now(timezone.utc))])
    assert _events(db, user) == []


def _landed_read(db, user, conn) -> XImportRun:
    """The account's connect refresh, landed: its first read, the baseline."""
    return _run(db, user, conn, kind="refresh", mode=None, trigger="connect", status="completed")


def test_a_refresh_reports_each_new_recent_reply_once(db):
    """A refresh run has no mode; it pages by its kind."""
    from app.services.x_data.received_store import upsert_received

    user = make_user(db)
    conn = make_threads_connection(db, user)
    _hook(db, user, "reply.received")
    _landed_read(db, user, conn)
    run = _run(db, user, conn, kind="refresh", mode=None, trigger="user")
    now = datetime.now(timezone.utc)

    upsert_received(db, conn, run.id, [_reply("r1", now - timedelta(hours=1)), _reply("old", now - timedelta(days=5))])
    upsert_received(db, conn, run.id, [_reply("r1", now - timedelta(hours=1))])  # seen again: no event

    (event,) = _events(db, user, "reply.received")
    assert event.payload["data"]["reply_id"] == "r1"


def test_a_refresh_with_no_new_reply_pages_nobody(db):
    from app.services.x_data.received_store import upsert_received

    user = make_user(db)
    conn = make_threads_connection(db, user)
    now = datetime.now(timezone.utc)
    first = _run(db, user, conn, kind="refresh", mode=None, trigger="connect")
    upsert_received(db, conn, first.id, [_reply("r1", now - timedelta(hours=1))])  # stored before any hook
    first.status = "completed"
    db.commit()
    _hook(db, user, "reply.received")
    run = _run(db, user, conn, kind="refresh", mode=None, trigger="chat")

    assert upsert_received(db, conn, run.id, [_reply("r1", now - timedelta(hours=1))]) == set()
    assert _events(db, user) == []


def test_the_accounts_first_read_pages_nobody(db):
    """The connect refresh reads up to 48 h of comments the user has seen —
    history, as an initial import's were."""
    from app.services.x_data.received_store import upsert_received

    user = make_user(db)
    conn = make_threads_connection(db, user)
    _hook(db, user, "reply.received")
    run = _run(db, user, conn, kind="refresh", mode=None, trigger="connect")
    upsert_received(db, conn, run.id, [_reply("r1", datetime.now(timezone.utc))])
    assert _events(db, user) == []


def test_the_chats_live_read_of_a_post_pages_a_new_comment_once(db):
    """``received_live`` stores with no run; a comment it saved first still
    pages, and the next refresh that sees it does not page again."""
    from app.services.x_data.received_store import upsert_received

    user = make_user(db)
    conn = make_threads_connection(db, user)
    _hook(db, user, "reply.received")
    _landed_read(db, user, conn)
    now = datetime.now(timezone.utc)

    upsert_received(db, conn, None, [_reply("r1", now - timedelta(minutes=2))])
    run = _run(db, user, conn, kind="refresh", mode=None, trigger="user")
    upsert_received(db, conn, run.id, [_reply("r1", now - timedelta(minutes=2))])

    (event,) = _events(db, user, "reply.received")
    assert event.payload["data"]["reply_id"] == "r1"


def test_every_landed_refresh_reports_import_completed_once(db):
    """A refresh run of any trigger — the user's, an AI app's, a read's own —
    reports once."""
    from app.services.x_data.run_state import finalize_run

    user = make_user(db)
    conn = make_threads_connection(db, user)
    _hook(db, user, "import.completed")
    run = _run(db, user, conn, trigger="user", kind="refresh")
    other = make_threads_connection(db, user, platform_user_id="t2", platform_username="second")
    mcp = _run(db, user, other, trigger="mcp", kind="refresh")  # one live run per account

    assert finalize_run(db, run.id, status="completed", reconcile=False) is True
    assert finalize_run(db, run.id, status="completed", reconcile=False) is False  # already landed
    assert finalize_run(db, mcp.id, status="completed", reconcile=False) is True

    events = sorted(_events(db, user), key=lambda e: e.payload["data"]["run_id"] == str(mcp.id))
    assert [e.type for e in events] == ["import.completed", "import.completed"]
    assert [e.payload["data"]["run_id"] for e in events] == [str(run.id), str(mcp.id)]
    assert all(e.payload["data"]["status"] == "completed" for e in events)
