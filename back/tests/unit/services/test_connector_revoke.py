"""Provider-side token revocation on disconnect / account deletion.

+ L12. Deleting the ``social_connections`` row stops Postory from using
the token; it does nothing at the provider. Until this existed, a refresh token
Postory issued to itself stayed valid for its full natural lifetime after the
user hit Disconnect — indefinitely on X — so any pre-disconnect DB dump plus
``TOKEN_ENCRYPTION_KEY`` still yielded working credentials for an account the
user believed they had severed. The privacy policy also claims disconnect
revokes.

Two properties are load-bearing and pull in opposite directions, so both are
pinned here:

* the revoke call actually goes out, with the credential that matters (the
  refresh token — the one that mints new access tokens forever);
* it is best-effort to a fault. A provider that 500s, times out, or is
  unreachable must never surface as an exception, because the caller has already
  committed the disconnect. A raise here would 500 a disconnect that succeeded.

Boundary: the real ``httpx`` client, respx at the transport. Threads / LinkedIn /
Google have no revocation endpoint to call (see ``connector_revoke``'s module
docstring); the tests below assert we make NO request for them rather than
firing something that would 4xx on every disconnect.
"""

from __future__ import annotations

import base64
import json
import logging
from urllib.parse import parse_qs

import httpx
import pytest

from app.config import settings
from app.services.connector_revoke import (
    X_OAUTH2_REVOKE_URL,
    RevokeTarget,
    revoke_connection,
    snapshot_connection,
)


def _target(**kw) -> RevokeTarget:
    base = {
        "connection_id": "conn-1",
        "platform": "x",
        "auth_version": "oauth2",
        "access_token": "AT",
        "refresh_token": "RT",
        "platform_auth_meta": None,
    }
    base.update(kw)
    return RevokeTarget(**base)


@pytest.fixture()
def x_creds(monkeypatch):
    monkeypatch.setattr(settings, "x_client_id", "cid")
    monkeypatch.setattr(settings, "x_client_secret", "sec")
    return "Basic " + base64.b64encode(b"cid:sec").decode()


# ─── X ──────────────────────────────────────────────────────────────────────


def test_x_revoke_posts_both_tokens_with_confidential_client_auth(mock_http, x_creds):
    """RFC 7009 against X: the refresh token first (it is the credential that
    outlives everything), then the access token, both as a confidential client.
    Dropping the Basic header or the refresh-token leg leaves the grant alive."""
    route = mock_http.post(X_OAUTH2_REVOKE_URL).respond(json={"revoked": True})

    revoke_connection(_target())

    assert route.call_count == 2
    bodies = [parse_qs(c.request.content.decode()) for c in route.calls]
    assert bodies[0]["token"] == ["RT"]
    assert bodies[0]["token_type_hint"] == ["refresh_token"]
    assert bodies[1]["token"] == ["AT"]
    assert bodies[1]["token_type_hint"] == ["access_token"]
    assert all(c.request.headers["Authorization"] == x_creds for c in route.calls)


def test_x_revoke_skips_the_leg_it_has_no_token_for(mock_http, x_creds):
    """A connection with no refresh token (offline.access not granted) must still
    revoke the access token, not skip revocation entirely."""
    route = mock_http.post(X_OAUTH2_REVOKE_URL).respond(json={})

    revoke_connection(_target(refresh_token=None))

    assert route.call_count == 1
    assert parse_qs(route.calls.last.request.content.decode())["token_type_hint"] == [
        "access_token"
    ]


def test_x_revoke_skips_legacy_oauth1_rows(mock_http, x_creds):
    """OAuth 1.0a rows can only be invalidated through a request-signed
    /1.1/oauth/invalidate_token, and that signing code no longer exists. Skip
    deliberately rather than fire a call that always fails."""
    route = mock_http.post(X_OAUTH2_REVOKE_URL)

    revoke_connection(_target(auth_version="oauth1"))
    revoke_connection(_target(auth_version=None))

    assert route.called is False


def test_x_revoke_skips_when_client_credentials_are_unset(mock_http, monkeypatch):
    """Without client credentials the endpoint would 401 every time; a local/dev
    box with X unconfigured must not spray failing requests on every disconnect."""
    monkeypatch.setattr(settings, "x_client_id", None)
    route = mock_http.post(X_OAUTH2_REVOKE_URL)

    revoke_connection(_target())

    assert route.called is False


@pytest.mark.parametrize("status_code", [400, 401, 500])
def test_x_revoke_error_is_logged_not_raised(mock_http, x_creds, caplog, status_code):
    """The disconnect is already committed when this runs — a provider error must
    be an error-tracking event, never an exception the caller has to handle."""
    mock_http.post(X_OAUTH2_REVOKE_URL).respond(status_code, json={"error": "nope"})

    with caplog.at_level(logging.ERROR, logger="app.services.connector_revoke"):
        revoke_connection(_target())  # must not raise

    assert [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_revoke_survives_a_transport_failure(mock_http, x_creds, caplog):
    """Provider unreachable (DNS, TLS, timeout) is the most likely failure and the
    one that would otherwise propagate out of httpx as a bare exception."""
    mock_http.post(X_OAUTH2_REVOKE_URL).mock(side_effect=httpx.ConnectError("down"))

    with caplog.at_level(logging.ERROR, logger="app.services.connector_revoke"):
        revoke_connection(_target())  # must not raise

    assert [r for r in caplog.records if r.levelno >= logging.ERROR]


# ─── providers with no revocation endpoint ──────────────────────────────────


@pytest.mark.parametrize("platform", ["threads", "linkedin", "google", "mastodon"])
def test_no_request_is_made_for_providers_without_a_revoke_endpoint(mock_http, platform):
    """`mock_http` has assert_all_mocked=True, so ANY outbound request here fails
    the test naming the URL. That is the assertion: Threads' Graph surface
    documents no permission-delete, LinkedIn's 3-legged OAuth documents no
    revocation endpoint, and Google is sign-in only with no stored token."""
    revoke_connection(_target(platform=platform, auth_version="oauth2"))


# ─── snapshot ───────────────────────────────────────────────────────────────


def test_snapshot_reads_the_fields_revocation_needs(db):
    """The snapshot is taken BEFORE the row is deleted precisely because reading
    these attributes off an expired instance afterwards re-queries a dead row."""
    from tests.factories import make_bluesky_connection, make_user

    user = make_user(db, plan="free")
    conn = make_bluesky_connection(db, user, access_token="AT", refresh_token="RT")

    snap = snapshot_connection(conn)

    assert snap.connection_id == str(conn.id)
    assert snap.platform == "bluesky"
    assert snap.auth_version == "atproto_oauth"
    assert (snap.access_token, snap.refresh_token) == ("AT", "RT")
    assert json.loads(snap.platform_auth_meta)["authserver_iss"] == "https://bsky.social"


# ─── Bluesky ────────────────────────────────────────────────────────────────


def _bluesky_target(**meta_overrides) -> RevokeTarget:
    meta = {
        "authserver_iss": "https://bsky.social",
        "dpop_private_jwk": {"kty": "EC", "crv": "P-256", "d": "d", "x": "x", "y": "y"},
        "dpop_authserver_nonce": "",
    }
    meta.update(meta_overrides)
    return _target(
        platform="bluesky",
        auth_version="atproto_oauth",
        platform_auth_meta=json.dumps(meta),
    )


def test_bluesky_revoke_is_skipped_without_a_stored_dpop_session(mock_http):
    """Revocation needs the connection's own DPoP key; a plain POST is rejected.
    A row without one (pre-OAuth migration, corrupted meta) is skipped, not
    attempted — `assert_all_mocked` fails this test if any request goes out."""
    revoke_connection(_bluesky_target(dpop_private_jwk=None))
    revoke_connection(_target(platform="bluesky", platform_auth_meta="not json"))


def test_bluesky_revoke_is_skipped_when_the_server_advertises_none(mock_http, monkeypatch):
    """RFC 7009 revocation is OPTIONAL in atproto OAuth. A PDS that advertises no
    revocation_endpoint simply cannot be revoked — that is not an error and must
    not produce a request to a guessed URL."""
    monkeypatch.setattr(
        "app.services.bluesky.oauth.fetch_authserver_meta",
        lambda url: {"issuer": url},
    )
    posted: list = []
    monkeypatch.setattr(
        "app.services.bluesky.oauth.auth_server_post",
        lambda **kw: posted.append(kw) or ("", httpx.Response(200)),
    )

    revoke_connection(_bluesky_target())

    assert posted == []


def test_bluesky_revoke_posts_the_refresh_token_to_the_advertised_endpoint(
    mock_http, monkeypatch
):
    """When the server does advertise one, the refresh token goes to exactly that
    endpoint, through the DPoP + client-assertion helper (a bare POST is refused
    by the auth server)."""
    monkeypatch.setattr(
        "app.services.bluesky.oauth.fetch_authserver_meta",
        lambda url: {"issuer": url, "revocation_endpoint": "https://bsky.social/oauth/revoke"},
    )
    monkeypatch.setattr(
        "app.services.bluesky.core._client_secret_jwk", lambda: "secret-jwk"
    )
    monkeypatch.setattr(
        "app.services.bluesky.core._client_id_and_redirect",
        lambda: ("https://postory.io/client", "https://postory.io/cb"),
    )
    posted: list = []

    def _post(**kw):
        posted.append(kw)
        return "", httpx.Response(200)

    monkeypatch.setattr("app.services.bluesky.oauth.auth_server_post", _post)

    revoke_connection(_bluesky_target())

    assert len(posted) == 1
    assert posted[0]["post_url"] == "https://bsky.social/oauth/revoke"
    assert posted[0]["post_data"] == {"token": "RT", "token_type_hint": "refresh_token"}
    assert posted[0]["client_id"] == "https://postory.io/client"


# ─── the durable revoke ────────────────────────────────────


def _youtube_target() -> RevokeTarget:
    # No consent key: ``revoke_if_last`` goes straight to Google (no sibling rows to read).
    return _target(platform="youtube", auth_version="oauth2", access_token="AT-yt", refresh_token="RT-yt")


def test_the_broker_carries_the_snapshot_sealed(monkeypatch):
    """A disconnect queues its revoke; the queued argument is ciphertext, never the token."""
    from app.services.connector_revoke import enqueue_revoke, unseal
    from app.tasks.connector_revoke import revoke_connection_task

    queued = []
    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: queued.append(args))
    enqueue_revoke(_youtube_target())
    [[sealed]] = queued
    assert "RT-yt" not in sealed and "AT-yt" not in sealed
    assert unseal(sealed) == _youtube_target()


def test_a_broker_that_refuses_falls_back_to_one_attempt_after_the_response(monkeypatch):
    from fastapi import BackgroundTasks

    from app.services.connector_revoke import enqueue_revoke
    from app.tasks.connector_revoke import revoke_connection_task

    def refuse(args):
        raise ConnectionError("redis down")

    monkeypatch.setattr(revoke_connection_task, "apply_async", refuse)
    tasks = BackgroundTasks()
    enqueue_revoke(_youtube_target(), tasks)
    assert [(t.func, t.args) for t in tasks.tasks] == [(revoke_connection, (_youtube_target(),))]


def test_the_task_retries_a_failed_revoke_then_logs_the_last_failure(mock_http, caplog):
    """Google down: every attempt is made (1 + MAX_RETRIES), the last one is an error."""
    from app.services.connector_revoke import seal
    from app.services.connectors import youtube
    from app.tasks.connector_revoke import MAX_RETRIES, revoke_connection_task

    route = mock_http.post(youtube.REVOKE_URL).respond(503)
    with caplog.at_level(logging.ERROR, logger="app.tasks.connector_revoke"):
        revoke_connection_task.apply(args=[seal(_youtube_target())])
    assert route.call_count == MAX_RETRIES + 1
    assert parse_qs(route.calls.last.request.content.decode()) == {"token": ["RT-yt"]}
    assert [r for r in caplog.records if r.levelno >= logging.ERROR and "after" in r.getMessage()]


def test_the_retries_span_a_day_and_each_stays_under_the_brokers_visibility_timeout():
    """An hour's outage, then a day's, never costs the revoke; a countdown
    of an hour or more would be delivered twice."""
    from app.celery_app import celery_app
    from app.tasks.connector_revoke import MAX_RETRIES, retry_delay, revoke_connection_task

    delays = [retry_delay(n) for n in range(MAX_RETRIES)]
    assert delays[:7] == [60, 120, 240, 480, 960, 1920, 1800]
    visibility = (celery_app.conf.broker_transport_options or {}).get("visibility_timeout", 3600)
    assert max(delays) < visibility
    assert 23.5 * 3600 <= sum(delays) <= 25 * 3600
    assert revoke_connection_task.max_retries == MAX_RETRIES


def test_a_late_retry_stops_once_the_account_is_connected_again(db, mock_http, tiktok_creds, monkeypatch):
    """TikTok's revoke ends the whole authorization: a retry hours later must not end
    the reconnect's."""
    import contextlib

    from app.services.connector_revoke import seal
    from app.services.connectors import tiktok
    from app.tasks.connector_revoke import revoke_connection_task
    from tests.factories import make_connection, make_user

    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    route = mock_http.post(f"{tiktok.API}/oauth/revoke/")
    user = make_user(db)

    def reconnects_meanwhile(request):
        make_connection(db, user, platform="tiktok", platform_user_id="open-1")
        db.flush()
        return httpx.Response(503)

    route.side_effect = reconnects_meanwhile
    target = _target(platform="tiktok", auth_version=None, refresh_token="RT-tt", access_token="AT-tt",
                     platform_auth_meta=json.dumps({"sandbox": False}), platform_user_id="open-1")
    revoke_connection_task.apply(args=[seal(target)])
    assert route.call_count == 1


@pytest.mark.parametrize("broker", [True, False], ids=["task", "broker-fallback"])
@pytest.mark.parametrize("platform", ["tiktok", "mastodon"])
def test_a_first_attempt_too_spares_a_reconnect(db, mock_http, tiktok_creds, monkeypatch, platform, broker):
    """Reconnected before a busy worker (or the fallback) came to the first attempt: their revoke
    would end the reconnect's grant."""
    import contextlib

    from app.services.connector_revoke import enqueue_revoke
    from app.tasks.connector_revoke import revoke_connection_task
    from tests.factories import make_connection, make_user

    def queued(args):
        if not broker:
            raise ConnectionError("no broker")
        revoke_connection_task.apply(args=args)

    called = []
    monkeypatch.setattr(revoke_connection_task, "apply_async", queued)
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    monkeypatch.setattr("app.services.mastodon.oauth.revoke", lambda *args: called.append(args))
    route = mock_http.post("https://open.tiktokapis.com/v2/oauth/revoke/").mock(return_value=httpx.Response(200))
    target = _target(platform=platform, auth_version=None, platform_auth_meta=json.dumps({"sandbox": False}),
                     platform_user_id="open-2")
    row = make_connection(db, make_user(db), platform=platform, platform_user_id="open-2")
    db.flush()
    enqueue_revoke(target)
    assert not route.called and not called
    db.delete(row)
    db.flush()
    enqueue_revoke(target)  # gone again: revoked
    assert route.called or called


def test_the_task_stops_once_google_takes_the_revoke(mock_http):
    from app.services.connector_revoke import seal
    from app.services.connectors import youtube
    from app.tasks.connector_revoke import revoke_connection_task

    route = mock_http.post(youtube.REVOKE_URL)
    route.side_effect = [httpx.Response(503), httpx.Response(200)]
    revoke_connection_task.apply(args=[seal(_youtube_target())])
    assert route.call_count == 2


# ─── transient answers retry, definitive ones are final ───


def _unavailable():
    from app.services.connector_revoke import RevokeUnavailable

    return RevokeUnavailable



@pytest.mark.parametrize("status_code", [429, 500, 503])
def test_a_transient_x_answer_raises_so_the_task_retries(mock_http, x_creds, status_code):
    from app.services.connector_revoke import revoke_or_raise

    mock_http.post(X_OAUTH2_REVOKE_URL).respond(status_code, text="busy")
    with pytest.raises(_unavailable()):
        revoke_or_raise(_target())


def test_a_definitive_x_refusal_is_final_and_logs_only_its_status_and_code(mock_http, x_creds, caplog):
    from app.services.connector_revoke import revoke_or_raise

    route = mock_http.post(X_OAUTH2_REVOKE_URL).respond(
        400, json={"error": "invalid_client", "error_description": "client secret abc123 for @someone"})
    with caplog.at_level(logging.ERROR, logger="app.services.connector_revoke"):
        revoke_or_raise(_target())  # final: no raise, no retry
    assert route.call_count == 2
    messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert messages and all("invalid_client" in m and "400" in m for m in messages)
    assert not any("abc123" in m or "@someone" in m for m in messages)


def test_a_transient_bluesky_answer_raises_and_a_refusal_logs_no_body(monkeypatch, caplog):
    from app.services.connector_revoke import revoke_or_raise

    monkeypatch.setattr("app.services.bluesky.oauth.fetch_authserver_meta",
                        lambda url: {"issuer": url, "revocation_endpoint": "https://bsky.social/oauth/revoke"})
    monkeypatch.setattr("app.services.bluesky.core._client_secret_jwk", lambda: "secret-jwk")
    monkeypatch.setattr("app.services.bluesky.core._client_id_and_redirect", lambda: ("https://c", "https://cb"))
    monkeypatch.setattr("authlib.jose.JsonWebKey.import_key", lambda jwk: jwk)
    request = httpx.Request("POST", "https://bsky.social/oauth/revoke")
    answer = httpx.Response(503, request=request)
    monkeypatch.setattr("app.services.bluesky.oauth.auth_server_post", lambda **kw: ("", answer))
    with pytest.raises(_unavailable()):
        revoke_or_raise(_bluesky_target())

    answer = httpx.Response(400, json={"error": "invalid_request", "error_description": "handle alice.bsky"},
                            request=request)
    with caplog.at_level(logging.ERROR, logger="app.services.connector_revoke"):
        revoke_or_raise(_bluesky_target())
    messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert messages and "invalid_request" in messages[0] and "alice" not in messages[0]


@pytest.mark.parametrize("status_code,raises", [(502, True), (429, True), (403, False), (404, False)])
def test_a_transient_telegram_leave_raises_and_a_refusal_is_final(monkeypatch, status_code, raises):
    from app.services.connector_revoke import revoke_or_raise
    from app.services.telegram_channels import connect

    class _Query:
        def filter(self, *a):
            return self

        def first(self):
            return None  # no Postory row names the chat any more

    class _Db:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def query(self, *a):
            return _Query()

    monkeypatch.setattr("app.database.SessionLocal", lambda: _Db())
    monkeypatch.setattr(connect.api, "configured", lambda: True)
    monkeypatch.setattr(connect, "_drop_avatar", lambda key: None)

    def answer(request):
        return httpx.Response(status_code, json={"ok": False, "error_code": status_code})

    monkeypatch.setattr("app.services.telegram._transport", lambda: httpx.MockTransport(answer))
    monkeypatch.setattr(settings, "postory_telegram_bot_token", "123:SECRET")
    target = _target(platform="telegram", platform_user_id="-100123", access_token=None, refresh_token=None)
    if raises:
        with pytest.raises(_unavailable()) as transient:
            revoke_or_raise(target)
        assert "SECRET" not in str(transient.value)  # the bot token never reaches a log
    else:
        revoke_or_raise(target)


def test_account_deletion_tries_both_x_tokens_when_one_answers_5xx(mock_http, x_creds, caplog):
    """The broker-down attempt has no retry: a 503 on the refresh token still lets the access
    token go, and the transient answer is raised after both (logged by the caller)."""
    from app.services.connector_revoke import revoke_or_raise

    route = mock_http.post(X_OAUTH2_REVOKE_URL)
    route.side_effect = [httpx.Response(503), httpx.Response(200)]
    with pytest.raises(_unavailable()):
        revoke_or_raise(_target())
    hints = [parse_qs(call.request.content.decode())["token_type_hint"][0] for call in route.calls]
    assert hints == ["refresh_token", "access_token"]

    route.side_effect = [httpx.Response(503), httpx.Response(200)]
    with caplog.at_level(logging.ERROR, logger="app.services.connector_revoke"):
        revoke_connection(_target())
    assert route.call_count == 4
    assert any(r.getMessage() == "Provider token revocation failed" for r in caplog.records)


@pytest.fixture()
def tiktok_creds(monkeypatch):
    monkeypatch.setattr(settings, "tiktok_client_key", "ck")
    monkeypatch.setattr(settings, "tiktok_client_secret", "cs")


def _tiktok_target() -> RevokeTarget:
    return _target(platform="tiktok", auth_version=None, refresh_token="RT-tt", access_token="AT-tt",
                   platform_auth_meta=json.dumps({"sandbox": False}))


@pytest.mark.parametrize("status_code", [429, 503])
def test_a_transient_tiktok_or_google_answer_raises_so_the_task_retries(mock_http, tiktok_creds, status_code):
    from app.services.connector_revoke import revoke_or_raise
    from app.services.connectors import tiktok, youtube

    mock_http.post(f"{tiktok.API}/oauth/revoke/").respond(status_code)
    mock_http.post(youtube.REVOKE_URL).respond(status_code)
    for target in (_tiktok_target(), _youtube_target()):
        with pytest.raises(_unavailable()):
            revoke_or_raise(target)


def test_a_definitive_tiktok_or_google_refusal_is_final_and_logs_only_its_code(mock_http, tiktok_creds, caplog):
    """A 4xx no retry turns into a revoke: the task stops at once (was: retried an hour)."""
    from app.services.connector_revoke import seal
    from app.services.connectors import tiktok, youtube
    from app.tasks.connector_revoke import revoke_connection_task

    refusal = {"error": "invalid_client", "error_description": "key ck for @someone"}
    tt = mock_http.post(f"{tiktok.API}/oauth/revoke/").respond(401, json=refusal)
    google = mock_http.post(youtube.REVOKE_URL).respond(403, json=refusal)
    with caplog.at_level(logging.ERROR):
        revoke_connection_task.apply(args=[seal(_tiktok_target())])
        revoke_connection_task.apply(args=[seal(_youtube_target())])
    assert (tt.call_count, google.call_count) == (1, 1)
    messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(messages) == 2 and all("invalid_client" in m for m in messages)
    assert not any("@someone" in m or "after" in m for m in messages)
