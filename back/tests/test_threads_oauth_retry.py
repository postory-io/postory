"""The Threads OAuth handshake must survive an outbound connect blip.

Reproduces the prod 500 on POST /api/accounts/threads/callback:
``httpx.ConnectError: All connection attempts failed`` on the very first hop to
graph.threads.net. The auth code is single-use, so an unretried blip forced the
user through Meta's whole authorize flow again.
"""

import httpx
import pytest
from fastapi import HTTPException

from app.services.connectors import threads_oauth
from app.services.connectors import exchange_threads_token


class _FlakyClient:
    """Fails the first ``fail_times`` requests with a connect error."""

    def __init__(self, fail_times: int, responses: list[httpx.Response] | None = None):
        self.fail_times = fail_times
        self.responses = responses or []
        self.attempts = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def request(self, method, url, **kwargs):
        self.attempts += 1
        if self.attempts <= self.fail_times:
            raise httpx.ConnectError("All connection attempts failed")
        return self.responses.pop(0)


def _json_response(payload: dict) -> httpx.Response:
    return httpx.Response(
        200, json=payload, request=httpx.Request("POST", "https://graph.threads.net/")
    )


@pytest.fixture
def no_sleep(monkeypatch):
    async def _instant(_seconds):
        return None

    monkeypatch.setattr(threads_oauth.asyncio, "sleep", _instant)


@pytest.mark.asyncio
async def test_connect_blip_is_retried_and_the_handshake_completes(monkeypatch, no_sleep):
    client = _FlakyClient(
        fail_times=1,
        responses=[
            _json_response({"access_token": "short"}),
            _json_response({"access_token": "long", "expires_in": 5184000}),
            _json_response({"id": "1", "username": "postory"}),
        ],
    )
    monkeypatch.setattr(threads_oauth.httpx, "AsyncClient", lambda **kw: client)

    result = await exchange_threads_token("auth-code")

    assert result["access_token"] == "long"
    assert result["profile"]["username"] == "postory"
    assert client.attempts == 4  # 1 failed + 3 successful legs


@pytest.mark.asyncio
async def test_persistent_outage_returns_503_not_an_unhandled_500(monkeypatch, no_sleep):
    client = _FlakyClient(fail_times=99)
    monkeypatch.setattr(threads_oauth.httpx, "AsyncClient", lambda **kw: client)

    with pytest.raises(HTTPException) as exc:
        await exchange_threads_token("auth-code")

    assert exc.value.status_code == 503
    assert "try connecting again" in exc.value.detail
    assert client.attempts == 3  # bounded, not infinite


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body, code, kind",
    [
        ({"error": {"code": 10, "error_subcode": 77, "type": "OAuthException", "message": "m"}}, "code=10, subcode=77", "OAuthException"),
        ({"code": 400, "error_type": "OAuthException", "error_message": "m"}, "code=400, subcode=None", "OAuthException"),
        ("not an object", "code=None, subcode=None", "None"),
    ],
)
async def test_a_refused_exchange_logs_metas_code(monkeypatch, caplog, body, code, kind):
    """Meta's code is the only fact that says why it refused a profile."""
    refusal = httpx.Response(
        400, json=body, request=httpx.Request("POST", "https://graph.threads.net/")
    )
    client = _FlakyClient(fail_times=0, responses=[refusal])
    monkeypatch.setattr(threads_oauth.httpx, "AsyncClient", lambda **kw: client)

    with pytest.raises(HTTPException) as exc:
        await exchange_threads_token("auth-code")

    assert exc.value.status_code == 400
    assert f"status=400, {code}, type={kind}" in caplog.text
    assert "auth-code" not in caplog.text
