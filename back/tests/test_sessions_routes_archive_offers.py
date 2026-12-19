"""``POST /api/sessions/{id}/archive-offers/{offer_id}/dismiss`` — an archive offer's Cancel:
the chat's current offer is marked ``dismissed`` and served so, nothing is
archived, and a later click on it archives nothing (``archive_offer``). A foreign session is the
tenant sweep's (``test_sessions_routes_tasks``); an offer that is not the chat's current one is a 404."""

from __future__ import annotations

import pytest

from app.agents.shared.constants import ARCHIVE_OFFER_KEY
from tests.factories.adk_sessions import fake_adk  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _state(offer_id: str) -> dict:
    entry = {"session_post_id": None, "post_id": "d1", "preview": "Tea notes", "connection_ids": [],
             "status": "draft", "at": None}
    return {ARCHIVE_OFFER_KEY: {"offer_id": offer_id, "kind": "manage", "posts": [entry]}}


def test_cancel_marks_the_offer_dismissed(client, fake_adk, user, as_user, fake_redis):
    sid = fake_adk.seed(user.id, state=_state("o-1"))

    resp = client.post(f"/api/sessions/{sid}/archive-offers/o-1/dismiss", headers=as_user)

    assert resp.status_code == 200, resp.text
    assert resp.json()["archive_offer"]["dismissed"] is True
    offer = fake_adk.raw_state(user.id, sid)[ARCHIVE_OFFER_KEY]
    assert offer["dismissed"] is True and offer["posts"][0]["post_id"] == "d1"


def test_an_offer_that_is_not_the_current_one_is_a_404(client, fake_adk, user, as_user, fake_redis):
    sid = fake_adk.seed(user.id, state=_state("o-1"))

    resp = client.post(f"/api/sessions/{sid}/archive-offers/o-2/dismiss", headers=as_user)

    assert resp.status_code == 404
    assert "dismissed" not in fake_adk.raw_state(user.id, sid)[ARCHIVE_OFFER_KEY]
