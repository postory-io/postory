"""``POST /api/sessions/{id}/reply-offers/{offer_id}/dismiss`` — a reply card's
Cancel: the offer leaves the chat's store, its card is marked
``dismissed``, nothing is sent. A foreign session is the tenant sweep's
(``test_sessions_routes_tasks``); an offer the chat never showed is a 404."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.services import studio_replies
from tests.factories.adk_sessions import fake_adk  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _state(offer_id: str) -> dict:
    expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    offer = {"offer_id": offer_id, "connection_id": None, "expires_at": expires, "token": None,
             "replies": [{"reply_to": "5001", "post_id": None, "draft": "thanks!"}]}
    card = {"kind": "reply_offer", "offer_id": offer_id, "dismissed": False, "replies": []}
    return {
        studio_replies.REPLY_OFFER_KEY: {offer_id: offer},
        ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": [card]}],
    }


def test_cancel_marks_the_card_and_drops_the_offer(client, fake_adk, user, as_user, fake_redis):
    sid = fake_adk.seed(user.id, state=_state("o-1"))

    resp = client.post(f"/api/sessions/{sid}/reply-offers/o-1/dismiss", headers=as_user)

    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    assert state[studio_replies.REPLY_OFFER_KEY] == {}
    assert state[ACTION_CARDS_LOG_KEY][0]["cards"][0]["dismissed"] is True


def test_an_offer_the_chat_never_showed_is_a_404(client, fake_adk, user, as_user, fake_redis):
    sid = fake_adk.seed(user.id, state=_state("o-1"))

    resp = client.post(f"/api/sessions/{sid}/reply-offers/o-2/dismiss", headers=as_user)

    assert resp.status_code == 404
    assert fake_adk.raw_state(user.id, sid)[studio_replies.REPLY_OFFER_KEY].keys() == {"o-1"}
