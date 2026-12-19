"""Webhook follow-ups.

* A delivery is enqueued only after the OUTERMOST commit: a SAVEPOINT's release
  (``_guarded`` → ``begin_nested``, as ``POST /api/v1/drafts/{id}/schedule``
  takes) enqueues nothing, a rolled-back savepoint or outer transaction drops
  its ids, and the plain path still enqueues once.
* A webhook that turns itself off after 3 days of failures writes ONE in-app
  notification for its owner, never a second for the same turn-off.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models.notification import Notification
from app.models.webhook import WebhookDelivery, WebhookEndpoint
from app.services.webhooks import deliver, events, signing
from app.utils.url_safety.post import PostResult
from tests.factories import make_user, make_x_connection

pytestmark = pytest.mark.db


@pytest.fixture()
def sent(monkeypatch, db):
    """Each enqueue, with whether a SAVEPOINT was still open when it happened."""
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        "app.tasks.webhooks.deliver_webhook.delay",
        lambda delivery_id: calls.append((delivery_id, db.get_nested_transaction() is not None)),
    )
    return calls


def _endpoint(db, user, *, events_=("post.published",), **kw) -> WebhookEndpoint:
    ep = WebhookEndpoint(
        id=uuid.uuid4(), user_id=user.id, name="n8n flow", url="https://hooks.example.com/in",
        secret=signing.new_secret(), events=list(events_), **kw,
    )
    db.add(ep)
    db.commit()
    return ep


def _emit(db, user) -> uuid.UUID:
    (delivery_id,) = events.emit(
        db, user_id=user.id, type="post.published", data={"n": 1}, dedupe_key=f"k:{uuid.uuid4()}",
    )
    return delivery_id


# --------------------------------------------------------------------------- #
# Enqueue after the outermost commit
# --------------------------------------------------------------------------- #
def test_an_emit_inside_a_savepoint_waits_for_the_outer_commit(db, sent):
    user = make_user(db)
    _endpoint(db, user)
    with db.begin_nested():
        delivery_id = _emit(db, user)
    assert sent == []  # the savepoint's release is no commit
    db.commit()
    assert sent == [(str(delivery_id), False)]
    db.commit()
    assert len(sent) == 1  # once


def test_a_rolled_back_savepoint_drops_only_its_own_deliveries(db, sent):
    user = make_user(db)
    _endpoint(db, user)
    kept = _emit(db, user)
    with pytest.raises(RuntimeError):
        with db.begin_nested():
            _emit(db, user)
            raise RuntimeError("the webhook rows roll back")
    with db.begin_nested():
        with db.begin_nested():
            inner = _emit(db, user)
    db.commit()
    assert sorted(s[0] for s in sent) == sorted([str(kept), str(inner)])
    assert db.query(WebhookDelivery).count() == 2


def test_an_outer_rollback_enqueues_nothing(db, sent):
    user = make_user(db)
    _endpoint(db, user)
    with db.begin_nested():
        _emit(db, user)
    _emit(db, user)
    db.rollback()
    db.commit()
    assert sent == []
    assert db.query(WebhookDelivery).count() == 0


def test_the_plain_path_enqueues_once_after_its_commit(db, sent):
    user = make_user(db)
    _endpoint(db, user)
    delivery_id = _emit(db, user)
    assert sent == []
    db.commit()
    assert sent == [(str(delivery_id), False)]


def test_post_scheduled_in_its_guard_enqueues_after_the_callers_commit(db, sent):
    """The schedule route's path: ``post_scheduled`` emits inside ``_guarded``'s
    SAVEPOINT, before the writer commits."""
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="71", platform_username="sched")
    _endpoint(db, user, events_=("post.scheduled",))
    row = SimpleNamespace(
        id=uuid.uuid4(), user_id=user.id, post_id=uuid.uuid4(), social_connection_id=conn.id,
        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=1), mode="auto", resolved_parts=None, created_via="api",
    )
    events.post_scheduled(db, [row])
    assert sent == [] and db.query(WebhookDelivery).count() == 1
    db.commit()
    (delivery,) = db.query(WebhookDelivery).all()
    assert sent == [(str(delivery.id), False)]


# --------------------------------------------------------------------------- #
# The turn-off notice
# --------------------------------------------------------------------------- #
@pytest.fixture()
def telegram(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a: calls.append(a))
    return calls


def _failing_endpoint(db, user) -> WebhookEndpoint:
    """Quiet 4 days and one failure short of the full ladder."""
    return _endpoint(
        db, user, created_at=datetime.now(timezone.utc) - timedelta(days=4),
        consecutive_failures=deliver.MAX_ATTEMPTS - 1,
    )


def _notices(db, user) -> list[Notification]:
    return db.query(Notification).filter_by(user_id=user.id, type=deliver.NOTIFICATION_TYPE).all()


def test_a_webhook_turning_itself_off_notifies_its_owner_once(db, sent, telegram, monkeypatch):
    user = make_user(db)
    ep = _failing_endpoint(db, user)
    first, second = _emit(db, user), _emit(db, user)
    db.commit()
    monkeypatch.setattr(deliver, "post_json_sync", lambda *a, **k: PostResult(503, 1))

    assert deliver.attempt(db, first).status == "abandoned"  # turned off: nothing more goes out
    db.refresh(ep)
    assert (ep.is_enabled, ep.disabled_reason) == (False, "failing")
    (notice,) = _notices(db, user)
    assert notice.title == "Webhook turned off: n8n flow"
    assert notice.data["i18n"] == {"key": "webhook_turned_off", "params": {"name": "n8n flow", "days": 3}}
    assert notice.data["cta"] == "/settings/webhooks" and notice.data["webhook_id"] == str(ep.id)
    assert [c[1] for c in telegram] == ["webhook_turned_off"]

    # A second attempt that was in flight when it turned off records its failure, nothing more.
    deliver._record(db, second, status_code=500, error=None, ms=1)
    db.refresh(ep)
    assert ep.consecutive_failures == deliver.MAX_ATTEMPTS + 1
    assert len(_notices(db, user)) == 1 and len(telegram) == 1
    # ... and stays abandoned: never back to pending ("Retrying") on an off webhook.
    row = db.get(WebhookDelivery, second)
    db.refresh(row)
    assert (row.status, row.next_attempt_at) == ("abandoned", None)


def test_an_attempt_in_flight_when_its_webhook_turns_off_is_abandoned(db, sent, telegram, monkeypatch):
    """Two attempts claimed at once (QA W1b): the one that turns the endpoint off
    abandons what is pending, and the other's own record does not re-pend it."""
    user = make_user(db)
    _failing_endpoint(db, user)
    first, second = _emit(db, user), _emit(db, user)
    db.commit()
    assert deliver._claim(db, second) is not None  # in flight: still pending, leased
    monkeypatch.setattr(deliver, "post_json_sync", lambda *a, **k: PostResult(503, 1))

    assert deliver.attempt(db, first).status == "abandoned"
    assert deliver._record(db, second, status_code=503, error=None, ms=1).status == "abandoned"
    row = db.get(WebhookDelivery, second)
    db.refresh(row)
    assert (row.status, row.next_attempt_at) == ("abandoned", None)


def test_the_same_turn_off_never_notifies_twice_but_a_later_one_does(db, telegram):
    user = make_user(db)
    ep = _endpoint(db, user)
    at = datetime.now(timezone.utc)
    deliver.notify_turned_off(db, ep, at)
    deliver.notify_turned_off(db, ep, at)  # a retried notice of the same turn-off
    assert len(_notices(db, user)) == 1
    deliver.notify_turned_off(db, ep, at + timedelta(days=5))  # re-enabled, failing again
    assert len(_notices(db, user)) == 2


def test_a_410_turns_off_without_the_failing_notice(db, sent, telegram, monkeypatch):
    user = make_user(db)
    _failing_endpoint(db, user)
    delivery_id = _emit(db, user)
    db.commit()
    monkeypatch.setattr(deliver, "post_json_sync", lambda *a, **k: PostResult(410, 1))
    deliver.attempt(db, delivery_id)
    assert _notices(db, user) == []
