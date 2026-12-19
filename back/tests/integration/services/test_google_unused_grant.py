"""A Google answer that connects nothing (no refresh token, a declined scope): its grant is revoked
at Google, durably (``GoogleConnect.exchange_code``), never a live one of the same account."""

from __future__ import annotations

import base64
import contextlib
import json

import httpx
import pytest

from app.services.connectors import google_business, youtube
from app.services.connectors.google_oauth import REVOKE_URL, TOKEN_URL
from app.services.coded_http_error import CodedHTTPException
from app.tasks.connector_revoke import revoke_connection_task
from tests.factories import make_connection, make_user

pytestmark = pytest.mark.db


def _id_token(sub: str) -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode()).decode().rstrip("=")
    return f"h.{claims}.s"


@pytest.fixture(params=[youtube.GOOGLE, google_business.GOOGLE], ids=["youtube", "google_business"])
def google(request, db, monkeypatch):
    from app.config import settings

    # Each connect's OAuth client is set up on this server (unset: it answers not_configured first).
    for name in ("youtube_client_id", "youtube_client_secret", "google_business_client_id",
                 "google_business_client_secret"):
        monkeypatch.setattr(settings, name, f"test-{name}")
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: revoke_connection_task.run(*args))
    return request.param


async def _exchange(google, mock_http, **answer):
    mock_http.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "at-unused", "expires_in": 3599, "scope": " ".join(google.scopes), **answer}))
    async with httpx.AsyncClient() as client:
        with pytest.raises(CodedHTTPException) as refused:
            await google.exchange_code(client, "code")
    assert refused.value.fields == {"provider_code": "no_refresh_token"}


async def test_its_access_token_is_revoked(db, google, mock_http):
    revoke = mock_http.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    await _exchange(google, mock_http, id_token=_id_token("g-new"))
    assert [call.request.content for call in revoke.calls] == [b"token=at-unused"]


async def test_a_live_grant_of_that_account_is_not_ended(db, google, mock_http):
    make_connection(db, make_user(db), platform=google.platform, access_token="at", refresh_token="rt",
                    platform_auth_meta=json.dumps({"consent": "g-live"}))
    db.commit()
    revoke = mock_http.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    await _exchange(google, mock_http, id_token=_id_token("g-live"))
    assert not revoke.called


async def test_an_answer_naming_no_account_is_left_alone(db, google, mock_http):
    revoke = mock_http.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    await _exchange(google, mock_http)
    assert not revoke.called


async def _decline(google, mock_http, **answer):
    mock_http.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "at-partial", "refresh_token": "rt-partial", "expires_in": 3599, "scope": "openid", **answer}))
    async with httpx.AsyncClient() as client:
        with pytest.raises(CodedHTTPException) as refused:
            await google.exchange_code(client, "code")
    assert refused.value.code == google.declined([]).code


@pytest.mark.parametrize("answer", [{"id_token": _id_token("g-new")}, {}], ids=["account", "no-account"])
async def test_a_declined_grant_is_revoked_until_google_answers(db, google, mock_http, monkeypatch, answer):
    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: revoke_connection_task.apply(args=args))
    revoke = mock_http.post(REVOKE_URL)
    revoke.side_effect = [httpx.Response(503), httpx.ConnectError("down"), httpx.Response(200)]
    await _decline(google, mock_http, **answer)
    assert [call.request.content for call in revoke.calls] == [b"token=rt-partial"] * 3


async def test_a_declined_grant_of_a_connected_account_is_left_alone(db, google, mock_http):
    make_connection(db, make_user(db), platform=google.platform, access_token="at", refresh_token="rt",
                    platform_auth_meta=json.dumps({"consent": "g-live"}))
    db.commit()
    revoke = mock_http.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    await _decline(google, mock_http, id_token=_id_token("g-live"))
    assert not revoke.called
