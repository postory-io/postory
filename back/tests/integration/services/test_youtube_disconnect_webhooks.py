"""A YouTube Disconnect keeps no event about the channel in the webhook log
(privacy §14k; they carry no handle or video link, older
ones did): its events go with their deliveries, sent or
pending, in the Disconnect's own transaction; other accounts' events stay. An
attempt already in flight when its delivery went records nothing."""

from __future__ import annotations

import json
import uuid

import pytest

from app.models.webhook import WebhookDelivery, WebhookEndpoint, WebhookEvent
from app.services.connectors.lifecycle import disconnect_connection
from app.services.webhooks import deliver, events, signing
from tests.factories import make_connection, make_user, make_x_connection
from tests.integration.api.test_connectors_disconnect import _sessions_table  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def _no_enqueue(monkeypatch):
    monkeypatch.setattr("app.tasks.webhooks.deliver_webhook.delay", lambda delivery_id: None)


def _hook(db, user) -> WebhookEndpoint:
    ep = WebhookEndpoint(
        id=uuid.uuid4(), user_id=user.id, name="hook", url="https://hooks.example.com/in",
        secret=signing.new_secret(), events=list(events.EVENT_TYPES),
    )
    db.add(ep)
    db.commit()
    return ep


def _published(db, user, conn, permalink: str) -> None:
    events.post_outcome(
        db, user_id=user.id, post_id=uuid.uuid4(), connection_id=conn.id, platform=conn.platform,
        delivery_id=uuid.uuid4(), kind="now", success=True, permalink=permalink,
    )
    db.commit()


def _events_of(db, conn_id) -> list[WebhookEvent]:
    db.expire_all()
    return [
        e for e in db.query(WebhookEvent).all()
        if ((e.payload.get("data") or {}).get("account") or {}).get("connection_id") == str(conn_id)
    ]


async def test_a_youtube_disconnect_drops_its_webhook_events_and_deliveries(db, _sessions_table):  # noqa: F811
    user = make_user(db)
    yt = make_connection(db, user, platform="youtube", platform_username="@my_channel",
                         platform_auth_meta=json.dumps({"consent": "g-1"}))
    other = make_x_connection(db, user)
    _hook(db, user)
    _published(db, user, yt, "https://youtu.be/vid-unlisted")
    _published(db, user, yt, "https://youtu.be/vid-public")
    _published(db, user, other, "https://x.com/me/status/1")
    yt_events = _events_of(db, yt.id)
    assert len(yt_events) == 2 and yt_events[0].payload["data"]["account"]["handle"] is None
    # One already sent, one still pending: both go.
    sent = db.query(WebhookDelivery).filter(WebhookDelivery.event_id == yt_events[0].id).one()
    sent.status = "succeeded"
    db.commit()
    yt_id, other_id = yt.id, other.id
    yt_event_ids = [e.id for e in yt_events]

    await disconnect_connection(db, user.id, yt_id, None, revoke=False)

    assert _events_of(db, yt_id) == []
    assert db.query(WebhookDelivery).filter(WebhookDelivery.event_id.in_(yt_event_ids)).count() == 0
    kept = _events_of(db, other_id)
    assert len(kept) == 1
    assert db.query(WebhookDelivery).filter(WebhookDelivery.event_id == kept[0].id,
                                            WebhookDelivery.status == "pending").count() == 1


async def test_another_platforms_disconnect_keeps_its_webhook_log(db, _sessions_table):  # noqa: F811
    user = make_user(db)
    other = make_x_connection(db, user)
    _hook(db, user)
    _published(db, user, other, "https://x.com/me/status/2")
    other_id = other.id

    await disconnect_connection(db, user.id, other_id, None, revoke=False)

    assert len(_events_of(db, other_id)) == 1


def test_an_attempt_whose_delivery_went_in_flight_records_nothing(db):
    user = make_user(db)
    yt = make_connection(db, user, platform="youtube", platform_username="@my_channel")
    _hook(db, user)
    _published(db, user, yt, "https://youtu.be/vid")
    delivery_id = db.query(WebhookDelivery.id).scalar()
    assert deliver._claim(db, delivery_id) is not None
    events.drop_connection_events(db, user.id, yt.id)
    db.commit()

    outcome = deliver._record(db, delivery_id, status_code=200, error=None, ms=5)

    assert outcome.status == "dropped"
