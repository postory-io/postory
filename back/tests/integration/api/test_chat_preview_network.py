"""A Postory Agent chat for an account on a network in preview.

Instagram and Facebook were ``release = "preview"`` until Meta approved them;
these tests put them back (``meta_preview``): admins and app reviewers only
(``registry.network_available``). Every other entry point refuses the rest with
403 ``network_not_available``; a chat did not — a stale client or an API caller
could start one, or send a turn, written for an Instagram account and be charged.
``POST /api/sessions`` and ``POST /api/sessions/{id}/messages`` now refuse it
before anything is written or dispatched; a list holding one such account is
refused whole, as publishing refuses.
"""

from __future__ import annotations

import pytest

from app.services.networks.registry import NETWORK_NOT_AVAILABLE
from tests.factories import auth_headers, make_connection, make_user, make_x_connection
from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401  (fixture import)
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("meta_preview")]


def _funded(db, **kw):
    user = make_user(db, **kw)
    make_credit_purchase(db, user)
    return user


def _instagram(db, user):
    return make_connection(db, user, platform="instagram", platform_username="shop")


def _x(db, user):
    """Older than the Instagram row, so a one-slot plan keeps it active."""
    from datetime import datetime, timedelta, timezone

    return make_x_connection(db, user, created_at=datetime.now(timezone.utc) - timedelta(days=2))


@pytest.fixture()
def dispatched(monkeypatch):
    """Record the queued turns instead of pushing them to Redis."""
    from tests.support.turns import record_turns

    return record_turns(monkeypatch)


def _agent_requests(db, user) -> int:
    from app.models.agent_request import AgentRequest

    return db.query(AgentRequest).filter(AgentRequest.user_id == user.id).count()


def _refused(resp) -> None:
    assert resp.status_code == 403, resp.text
    body = resp.json()
    assert body["code"] == NETWORK_NOT_AVAILABLE and body["platform"] == "instagram"


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def _create(client, headers, **body):
    return client.post("/api/sessions", json={"message": "hello there", **body}, headers=headers)


def test_create_refuses_a_preview_account_to_a_plain_user_and_writes_nothing(client, db, fake_adk):
    owner = make_user(db)
    x = _x(db, owner)
    ig = _instagram(db, owner)
    headers = auth_headers(owner)

    _refused(_create(client, headers, social_connection_id=str(ig.id)))
    # One preview account in the list refuses the whole chat, never drops it quietly.
    _refused(_create(client, headers, social_connection_ids=[str(x.id), str(ig.id)]))
    assert fake_adk.session_ids(owner.id) == []

    allowed = _create(client, headers, social_connection_ids=[str(x.id)])
    assert allowed.status_code == 201, allowed.text
    assert fake_adk.session_ids(owner.id) == [allowed.json()["id"]]


@pytest.mark.parametrize("who", [{"is_app_reviewer": True}, {"is_admin": True}])
def test_create_keeps_a_preview_account_for_reviewers_and_admins(client, db, fake_adk, who):
    owner = make_user(db, **who)
    ig = _instagram(db, owner)

    resp = _create(client, auth_headers(owner), social_connection_ids=[str(ig.id)])

    assert resp.status_code == 201, resp.text
    assert fake_adk.raw_state(owner.id, resp.json()["id"])["social_connection_id"] == str(ig.id)


# --------------------------------------------------------------------------- #
# A turn
# --------------------------------------------------------------------------- #
def _send(client, headers, sid, **body):
    return client.post(f"/api/sessions/{sid}/messages", json={"message": "write a post", **body}, headers=headers)


def test_a_turn_refuses_a_preview_account_to_a_plain_user_and_charges_nothing(
    client, db, fake_adk, fake_redis, dispatched
):
    owner = _funded(db)
    x = _x(db, owner)
    ig = _instagram(db, owner)
    headers = auth_headers(owner)
    sid = fake_adk.seed(owner.id, state=make_session_state(session_name="kept"))
    before = fake_adk.raw_state(owner.id, sid)

    _refused(_send(client, headers, sid, social_connection_id=str(ig.id)))
    _refused(_send(client, headers, sid, social_connection_ids=[str(x.id), str(ig.id)]))

    assert fake_adk.raw_state(owner.id, sid) == before
    assert dispatched == []
    assert _agent_requests(db, owner) == 0

    ok = _send(client, headers, sid, social_connection_ids=[str(x.id)])
    assert ok.status_code == 200, ok.text
    assert fake_adk.raw_state(owner.id, sid)["social_connection_id"] == str(x.id)
    assert len(dispatched) == 1


def test_a_turn_in_a_chat_already_bound_to_a_preview_account_is_refused(
    client, db, fake_adk, fake_redis, dispatched
):
    """A chat made while the user was a reviewer (or by a stale client): a turn that
    names no account keeps the chat's, and that one is refused too."""
    owner = _funded(db)
    ig = _instagram(db, owner)
    sid = fake_adk.seed(owner.id, state=make_session_state(
        social_connection_id=str(ig.id), social_connection_ids=[str(ig.id)], social_connection_platform="instagram",
    ))

    _refused(_send(client, auth_headers(owner), sid))
    assert dispatched == []


def test_a_turn_keeps_a_preview_account_for_a_reviewer(client, db, fake_adk, fake_redis, dispatched):
    owner = _funded(db, is_app_reviewer=True)
    ig = _instagram(db, owner)
    sid = fake_adk.seed(owner.id, state=make_session_state())

    resp = _send(client, auth_headers(owner), sid, social_connection_ids=[str(ig.id)])

    assert resp.status_code == 200, resp.text
    assert fake_adk.raw_state(owner.id, sid)["social_connection_id"] == str(ig.id)
    assert len(dispatched) == 1
