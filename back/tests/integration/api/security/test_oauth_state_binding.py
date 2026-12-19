"""Every OAuth callback must be bound to the Postory user who started the flow.

(+ L33). None of the live connect flows tied the authorization callback
to its initiator: Threads shipped no ``state`` at all, X's state was only a Redis
pointer to a PKCE verifier, and Bluesky's was only a pointer to the PAR blob — so
a state minted by ANY authenticated user completed for ANY other.

The attack these tests close, in the order it happens:

1. The attacker registers a Postory account and starts a connect flow, completing
   the provider's consent screen with the ATTACKER's own social account.
2. The provider redirects to ``postory.io/accounts/<platform>/callback?code=…``.
   The attacker stops the page from running, so the code stays unconsumed.
3. The attacker sends the victim that exact URL.
4. The logged-in victim opens it. The protected callback page reads the code,
   attaches the VICTIM's JWT and POSTs it. The server links the ATTACKER's social
   account into the VICTIM's Postory account — the victim's scheduled posts then
   publish to the attacker's profile, the connect-time analyzer trains the
   victim's writer profile on the attacker's content, and one of the victim's
   plan account slots is silently consumed.

Bearer auth is not a mitigation: step 4 is a top-level navigation to postory.io,
so the victim's own first-party JS supplies the Authorization header.

Boundary: real router, real DB, real Redis-backed state store. Only the provider
token exchange is faked — and in the tests that matter it must never be reached,
because spending the authorization code at all is already the bug.
"""

from __future__ import annotations

import pytest

from app.models.social_connection import SocialConnection
from tests.factories import auth_headers, make_user
from tests.support.fakes.http import mock_threads_graph

THREADS_AUTH_URL = "/api/accounts/threads/auth-url"
THREADS_CALLBACK = "/api/accounts/threads/callback"
X_AUTH_URL = "/api/accounts/x/auth-url"
X_CALLBACK = "/api/accounts/x/callback"


@pytest.fixture()
def _no_bg_analysis(monkeypatch):
    """Neutralise the post-response background analysis (own session + httpx)."""

    async def _fake(user_id, connection_id, **kw):
        return None

    monkeypatch.setattr("app.services.connectors.lifecycle.run_threads_background_analysis", _fake)
    monkeypatch.setattr("app.services.x_connector.run_connect_ingestion_task", _fake)


@pytest.fixture()
def _x_app(monkeypatch):
    """An X app is set up: the server's own client id and secret, never the stack's .env."""
    from app.config import settings

    monkeypatch.setattr(settings, "x_client_id", "x-client")
    monkeypatch.setattr(settings, "x_client_secret", "x-secret")
    monkeypatch.setattr(settings, "x_redirect_uri", "https://postory.test/accounts/x/callback")


def _mock_threads_exchange(router):
    """Fake the three exchange legs; returns the code-for-token route, whose
    `.called` is the proof a code was (or was not) spent. A route registered
    after these for the same endpoint is shadowed by them — respx answers with
    the first match — so asserting on one would pass vacuously."""
    exchange = mock_threads_graph(
        router, "/oauth/access_token", {"access_token": "short"}, method="POST"
    )
    mock_threads_graph(router, "/access_token", {"access_token": "long", "expires_in": 5184000})
    mock_threads_graph(
        router, "/v1.0/me", {"id": "attacker-threads-id", "username": "attacker", "name": "A"}
    )
    return exchange


# ─── Threads ────────────────────────────────────────────────────────────────


def test_threads_auth_url_issues_a_state(client, db):
    """The authorize URL must carry a state at all — it used to carry none."""
    user = make_user(db, plan="free")
    body = client.get(THREADS_AUTH_URL, headers=auth_headers(user)).json()

    assert body["state"]
    assert f"state={body['state']}" in body["auth_url"]


def test_threads_auth_url_uses_the_current_host_and_the_ios_weblink_escape(client, db):
    """Meta documents threads.com now (threads.net 301s there); www saves the hop.
    `#weblink` keeps iOS from handing the authorize page to the Threads app, and
    it must come after the query — a fragment before it would swallow the params."""
    user = make_user(db, plan="free")
    url = client.get(THREADS_AUTH_URL, headers=auth_headers(user)).json()["auth_url"]

    assert url.startswith("https://www.threads.com/oauth/authorize?")
    assert url.endswith("#weblink")
    assert url.count("#") == 1


def test_threads_callback_accepts_its_own_state(client, db, mock_http, _no_bg_analysis):
    """Present and valid: the state the FE now forwards completes the connect."""
    user = make_user(db, plan="free")
    state = client.get(THREADS_AUTH_URL, headers=auth_headers(user)).json()["state"]
    _mock_threads_exchange(mock_http)

    resp = client.post(
        THREADS_CALLBACK, json={"code": "c", "state": state}, headers=auth_headers(user)
    )

    assert resp.status_code == 200
    assert db.query(SocialConnection).filter(SocialConnection.user_id == user.id).count() == 1


def test_threads_foreign_state_never_falls_back_to_the_pending_marker(
    client, db, mock_http, _no_bg_analysis
):
    """Present and foreign, from a user who DOES have a flow of their own in
    progress: the marker fallback is only for a request with no state at all, so
    a supplied state that is not theirs still 400s and the code is never spent."""
    attacker = make_user(db, plan="free")
    victim = make_user(db, plan="free")
    attacker_state = client.get(THREADS_AUTH_URL, headers=auth_headers(attacker)).json()["state"]
    client.get(THREADS_AUTH_URL, headers=auth_headers(victim))  # victim's own marker is live
    exchange = _mock_threads_exchange(mock_http)

    resp = client.post(
        THREADS_CALLBACK,
        json={"code": "attacker-code", "state": attacker_state},
        headers=auth_headers(victim),
    )

    assert resp.status_code == 400
    assert exchange.called is False
    assert db.query(SocialConnection).filter(SocialConnection.user_id == victim.id).count() == 0


def test_threads_callback_rejects_a_state_from_another_user(client, db, mock_http, _no_bg_analysis):
    """The attack, end to end. The attacker's state must not complete for the
    victim: 400, no connection row, and the token exchange never happens — the
    authorization code must not even be spent."""
    attacker = make_user(db, plan="free")
    victim = make_user(db, plan="free")
    attacker_state = client.get(THREADS_AUTH_URL, headers=auth_headers(attacker)).json()["state"]
    exchange = _mock_threads_exchange(mock_http)

    resp = client.post(
        THREADS_CALLBACK,
        json={"code": "attacker-code", "state": attacker_state},
        headers=auth_headers(victim),
    )

    assert resp.status_code == 400
    assert exchange.called is False
    assert db.query(SocialConnection).filter(SocialConnection.user_id == victim.id).count() == 0


def test_threads_callback_without_a_started_flow_is_rejected(
    client, db, mock_http, _no_bg_analysis
):
    """A bare `code` with no state is refused (the request does not validate), so an
    attacker-supplied code is never spent on a victim's account."""
    victim = make_user(db, plan="free")
    exchange = _mock_threads_exchange(mock_http)

    resp = client.post(
        THREADS_CALLBACK, json={"code": "attacker-code"}, headers=auth_headers(victim)
    )

    assert resp.status_code == 422
    assert exchange.called is False
    assert db.query(SocialConnection).filter(SocialConnection.user_id == victim.id).count() == 0


def test_threads_state_is_single_use(client, db, mock_http, _no_bg_analysis):
    """A replayed callback must not connect twice — the state is burned on use."""
    user = make_user(db, plan="free")
    state = client.get(THREADS_AUTH_URL, headers=auth_headers(user)).json()["state"]
    _mock_threads_exchange(mock_http)

    first = client.post(
        THREADS_CALLBACK, json={"code": "c", "state": state}, headers=auth_headers(user)
    )
    second = client.post(
        THREADS_CALLBACK, json={"code": "c", "state": state}, headers=auth_headers(user)
    )

    assert first.status_code == 200
    assert second.status_code == 400


# ─── X ──────────────────────────────────────────────────────────────────────


def test_x_callback_rejects_a_state_from_another_user(client, db, mock_http, _no_bg_analysis, _x_app):
    """Same attack on X. Tighter window (codes expire in ~30s) but the same
    outcome, and the same fix: the state carries its initiator."""
    attacker = make_user(db, plan="free")
    victim = make_user(db, plan="free")
    attacker_state = client.get(X_AUTH_URL, headers=auth_headers(attacker)).json()["state"]
    token_route = mock_http.post("https://api.x.com/2/oauth2/token")

    resp = client.post(
        X_CALLBACK,
        json={"code": "attacker-code", "state": attacker_state},
        headers=auth_headers(victim),
    )

    assert resp.status_code == 400
    assert token_route.called is False
    assert db.query(SocialConnection).filter(SocialConnection.user_id == victim.id).count() == 0


def test_x_auth_url_state_is_accepted_for_its_own_user(client, db, mock_http, _no_bg_analysis, _x_app):
    """The owner's own state still completes — the guard must not break connect."""
    user = make_user(db, plan="free")
    state = client.get(X_AUTH_URL, headers=auth_headers(user)).json()["state"]
    mock_http.post("https://api.x.com/2/oauth2/token").respond(
        json={"access_token": "AT", "refresh_token": "RT", "expires_in": 7200}
    )
    mock_http.get("https://api.x.com/2/users/me").respond(
        json={"data": {"id": "x-1", "username": "owner", "name": "Owner"}}
    )

    resp = client.post(
        X_CALLBACK, json={"code": "c", "state": state}, headers=auth_headers(user)
    )

    assert resp.status_code == 200
    assert db.query(SocialConnection).filter(SocialConnection.user_id == user.id).count() == 1
