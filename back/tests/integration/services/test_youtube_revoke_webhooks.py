"""A grant Google reports dead (``forget_revoked``, the invalid_grant path) keeps
no copy of the channel handle or a video link in the webhook log (privacy §14k
"Data retention and deletion" item 3): its events go with their deliveries, sent
or pending, in the revoke's own transaction; another network's events stay."""

from __future__ import annotations

import json

import pytest

from app.models.webhook import WebhookDelivery
from app.services.connectors.youtube_data import forget_revoked
from tests.factories import make_connection, make_user, make_x_connection
from tests.integration.services.test_youtube_disconnect_webhooks import (  # noqa: F401  (fixture import)
    _events_of,
    _hook,
    _no_enqueue,
    _published,
)

pytestmark = pytest.mark.db


def test_a_revoked_grant_drops_its_webhook_events_and_deliveries(db):
    user = make_user(db)
    yt = make_connection(db, user, platform="youtube", platform_username="@my_channel",
                         platform_auth_meta=json.dumps({"consent": "g-1"}))
    other = make_x_connection(db, user)
    _hook(db, user)
    _published(db, user, yt, "https://youtu.be/vid-unlisted")
    _published(db, user, yt, "https://youtu.be/vid-public")
    _published(db, user, other, "https://x.com/me/status/1")
    yt_events = _events_of(db, yt.id)
    assert len(yt_events) == 2
    sent = db.query(WebhookDelivery).filter(WebhookDelivery.event_id == yt_events[0].id).one()
    sent.status = "succeeded"
    db.commit()
    yt_event_ids = [e.id for e in yt_events]

    forget_revoked(db, [yt])
    db.commit()

    assert _events_of(db, yt.id) == []
    assert db.query(WebhookDelivery).filter(WebhookDelivery.event_id.in_(yt_event_ids)).count() == 0
    assert db.query(WebhookDelivery).filter(WebhookDelivery.status == "pending").count() == 1
    kept = _events_of(db, other.id)
    assert len(kept) == 1
    assert db.query(WebhookDelivery).filter(WebhookDelivery.event_id == kept[0].id,
                                            WebhookDelivery.status == "pending").count() == 1
    assert yt.platform_username == "@my_channel" and yt.refresh_token is None
