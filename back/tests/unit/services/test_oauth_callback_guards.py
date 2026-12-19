"""OAuth callback guards for Bluesky and LinkedIn.

Both callbacks are reachable by anyone who can make a browser hit our redirect URI, so
the checks that bind a callback to the flow *we* started must be unconditional. Bluesky
only starts OAuth with servers that advertise the RFC 9207 ``iss`` response parameter,
so an absent ``iss`` is a forged callback, not an excusable omission. LinkedIn issues a
``state`` and must refuse any callback that does not present it back, single-use.

Both flows additionally bind the ``state`` to the Postory user who started it (audit
M27/L33): presenting back *a* state we issued is not enough, it has to be *yours*, or an
attacker can get a logged-in victim to complete the attacker's authorization and end up
with the attacker's social account linked into the victim's Postory account.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.schemas.connectors import LinkedInPublishRequest
from app.services import linkedin_connector as lc
from app.services.bluesky import connect_flow, oauth

ISS = "https://bsky.social"
DID = "did:plc:abcdefghijklmnopqrstuvwx"


USER = uuid4()


class _FakeRedis:
    """Just enough Redis for the state lookup: one ``getdel``-able key."""

    def __init__(self, payload: dict):
        self._raw: str | None = json.dumps(payload)

    def getdel(self, key: str) -> str | None:
        raw, self._raw = self._raw, None
        return raw


def _auth_request(**overrides) -> dict:
    """The blob stashed at PAR time, keyed by state."""
    return {
        "authserver_iss": ISS,
        "did": DID,
        "handle": "me.bsky.social",
        "pds_url": "https://pds.example.com",
        "pkce_verifier": "verifier",
        "scope": "atproto",
        "dpop_authserver_nonce": "n",
        "dpop_private_jwk": "{}",
        "user_id": str(USER),
        **overrides,
    }


@pytest.fixture
def bluesky_token_calls(monkeypatch, request) -> list:
    """Stub the Redis lookup + token exchange; return the token-request call log.

    Parametrise with ``@pytest.mark.parametrize("bluesky_token_calls", [{...}],
    indirect=True)`` to override keys in the stored auth request.
    """
    redis_payload = getattr(request, "param", None)
    calls: list = []

    def _token(*args, **kwargs):
        calls.append(args)
        return {"access_token": "at", "refresh_token": "rt", "sub": DID, "expires_in": 3600}, "nonce"

    redis = _FakeRedis(_auth_request(**(redis_payload or {})))
    monkeypatch.setattr("app.services.task_redis.get_redis", lambda: redis)
    monkeypatch.setattr(
        connect_flow, "_client_id_and_redirect", lambda: ("cid", "https://postory.io/cb")
    )
    monkeypatch.setattr(connect_flow, "_client_secret_jwk", lambda: None)
    monkeypatch.setattr(oauth, "initial_token_request", _token)
    return calls


# ── Bluesky: the iss response parameter ────────────────────────────────────────


async def test_bluesky_callback_rejects_a_missing_iss(bluesky_token_calls):
    """No `iss` at all must fail exactly like a wrong one — an optional check is none."""
    with pytest.raises(HTTPException) as exc:
        await connect_flow.exchange_bluesky_token("code", "state", None, USER)

    assert exc.value.status_code == 400
    assert "authorization server" in exc.value.detail.lower()
    assert bluesky_token_calls == []  # never exchanges the code


async def test_bluesky_callback_rejects_a_wrong_iss(bluesky_token_calls):
    with pytest.raises(HTTPException) as exc:
        await connect_flow.exchange_bluesky_token("code", "state", "https://evil.example", USER)

    assert exc.value.status_code == 400
    assert bluesky_token_calls == []


async def test_bluesky_callback_accepts_the_issuing_authserver(bluesky_token_calls):
    data = await connect_flow.exchange_bluesky_token("code", "state", ISS, USER)

    assert data["did"] == DID
    assert data["authserver_iss"] == ISS
    assert data["client_id"] == "cid"  # the issuing client, kept in auth meta
    assert len(bluesky_token_calls) == 1


# ── Bluesky: the state belongs to the user who started the flow ───────────────


async def test_bluesky_callback_rejects_a_state_issued_to_another_user(bluesky_token_calls):
    """The stored PAR blob used to hold no user id, so any state
    completed for any caller — the attacker's Bluesky account could be linked
    into a victim's Postory account. Refused before the code is exchanged."""
    with pytest.raises(HTTPException) as exc:
        await connect_flow.exchange_bluesky_token("code", "state", ISS, uuid4())

    assert exc.value.status_code == 400
    assert "expired authorization" in exc.value.detail.lower()
    assert bluesky_token_calls == []


@pytest.mark.parametrize("bluesky_token_calls", [{"user_id": None}], indirect=True)
async def test_bluesky_callback_completes_a_pre_binding_payload(bluesky_token_calls):
    """Rollover: a PAR blob written by the previous deploy carries no user id.
    It must still complete for its remaining ≤10-minute TTL rather than strand a
    user who was mid-consent when the deploy landed."""
    data = await connect_flow.exchange_bluesky_token("code", "state", ISS, uuid4())

    assert data["did"] == DID
    assert len(bluesky_token_calls) == 1


# ── LinkedIn: the state we issued ──────────────────────────────────────────────


@pytest.fixture
def linkedin_exchange_calls(monkeypatch) -> list:
    """Stub the token exchange; return its call log so we can prove it stays unreached."""
    calls: list = []

    async def _exchange(code: str) -> dict:
        calls.append(code)
        raise RuntimeError("reached the token exchange")

    monkeypatch.setattr(lc, "exchange_linkedin_token", _exchange)
    return calls


@pytest.mark.parametrize("state", [None, "", "forged-state"])
async def test_linkedin_callback_rejects_a_state_we_never_issued(state, linkedin_exchange_calls):
    with pytest.raises(HTTPException) as exc:
        await lc.connect_linkedin(None, uuid4(), "code", state)

    assert exc.value.status_code == 400
    assert "expired authorization" in exc.value.detail.lower()
    assert linkedin_exchange_calls == []


async def test_linkedin_issued_state_passes_once_then_is_burned(monkeypatch, linkedin_exchange_calls):
    monkeypatch.setattr(lc.settings, "linkedin_client_id", "cid")
    monkeypatch.setattr(lc.settings, "linkedin_redirect_uri", "https://postory.io/cb")
    user_id = uuid4()
    state = lc.get_linkedin_auth_url(user_id)["state"]

    # First use clears the guard (the stub then marks that we got that far)...
    with pytest.raises(RuntimeError, match="token exchange"):
        await lc.connect_linkedin(None, user_id, "code", state)
    assert linkedin_exchange_calls == ["code"]

    # ...and a replay of the same callback no longer does.
    with pytest.raises(HTTPException) as exc:
        await lc.connect_linkedin(None, user_id, "code", state)
    assert exc.value.status_code == 400
    assert linkedin_exchange_calls == ["code"]


async def test_linkedin_state_is_bound_to_the_issuing_user(monkeypatch, linkedin_exchange_calls):
    """The state used to be recorded in a module dict nothing read, so
    ANY user's state completed ANY other user's callback. It must now be refused
    for a different user — and burned, so the real owner cannot be raced either."""
    monkeypatch.setattr(lc.settings, "linkedin_client_id", "cid")
    monkeypatch.setattr(lc.settings, "linkedin_redirect_uri", "https://postory.io/cb")
    attacker, victim = uuid4(), uuid4()
    state = lc.get_linkedin_auth_url(attacker)["state"]

    with pytest.raises(HTTPException) as exc:
        await lc.connect_linkedin(None, victim, "code", state)

    assert exc.value.status_code == 400
    assert linkedin_exchange_calls == []
    with pytest.raises(HTTPException):
        await lc.connect_linkedin(None, attacker, "code", state)


# NOTE: a pause of LinkedIn connects (removed with) must never gate
# publishing: it would strand every connection that still exists.
# tests/integration/api/test_connectors_publish.py::
# test_linkedin_publish_writes_linkedin_meter_row guards that.
