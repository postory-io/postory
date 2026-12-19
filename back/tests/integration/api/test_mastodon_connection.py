"""Mastodon connect through the real router, session and PostgreSQL:
the app registered once per server, PKCE, the row made then updated on a
reconnect, the server's limits stored, disconnect revoking at the server."""
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx

from app.models.mastodon_app import MastodonApp
from app.models.social_connection import SocialConnection
from app.services.mastodon import instance
from tests.factories import auth_headers, make_user
from tests.integration.api.test_connectors_disconnect import _sessions_table  # noqa: F401  (autouse)

HOST = "example-mastodon.social"
BASE = "/api/accounts/mastodon"


class FakeServer:
    """One Mastodon server: what it was asked, and its answers."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.token = "token-1"
        self.secret = "csecret"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        if path == "/api/v2/instance":
            return httpx.Response(200, json={"version": "4.4.0", "configuration": {
                "statuses": {"max_characters": 1000, "max_media_attachments": 6},
                "media_attachments": {"image_size_limit": 16777216}}})
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={"scopes_supported": ["profile", "write:statuses", "write:media"],
                                             "code_challenge_methods_supported": ["S256"]})
        if path == "/api/v1/apps":
            return httpx.Response(200, json={"client_id": "cid", "client_secret": self.secret})
        if path == "/oauth/token":
            return httpx.Response(200, json={"access_token": self.token, "scope": "profile write:statuses write:media"})
        if path == "/api/v1/accounts/verify_credentials":
            return httpx.Response(200, json={
                "id": "109", "username": "tester", "display_name": "Tester", "avatar": "https://files.example/a.png",
                "note": "<p>Hello &amp; welcome</p>", "url": f"https://{HOST}/@tester",
                "followers_count": 12, "following_count": 3, "statuses_count": 40})
        if path == "/oauth/revoke":
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"error": "not found"})

    def paths(self, path: str) -> list[httpx.Request]:
        return [call for call in self.calls if call.url.path == path]


def test_connect_reconnect_and_disconnect(client, db, monkeypatch, celery_eager):
    server = FakeServer()

    async def transport(host):
        assert host == HOST
        return httpx.MockTransport(server)

    monkeypatch.setattr(instance, "_transport", transport)
    user = make_user(db, plan="free")
    headers = auth_headers(user)

    bad = client.post(f"{BASE}/auth-url", headers=headers, json={"instance": "http://127.0.0.1:8080"})
    assert bad.status_code == 400
    assert bad.json()["code"] == instance.INSTANCE_INVALID

    def connect(token: str) -> str:
        server.token = token
        started = client.post(f"{BASE}/auth-url", headers=headers, json={"instance": f"@tester@{HOST}"})
        assert started.status_code == 200, started.text
        body = started.json()
        assert body["instance"] == HOST
        query = parse_qs(urlsplit(body["auth_url"]).query)
        assert urlsplit(body["auth_url"]).netloc == HOST
        assert query["scope"] == ["profile write:statuses write:media"]
        assert query["code_challenge_method"] == ["S256"]
        r = client.post(f"{BASE}/callback", headers=headers, json={"code": "c", "state": body["state"]})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    first = connect("token-1")
    assert len(server.paths("/api/v1/apps")) == 1
    exchange = parse_qs(server.paths("/oauth/token")[-1].content.decode())
    assert exchange["client_id"] == ["cid"] and exchange["code_verifier"][0]
    row = db.query(SocialConnection).filter_by(user_id=user.id, platform="mastodon").one()
    assert row.platform_user_id == f"109@{HOST}"
    assert row.platform_username == f"tester@{HOST}"
    assert row.bio == "Hello & welcome"
    assert row.followers_count == 12
    meta = json.loads(row.platform_auth_meta)
    assert meta["instance"] == HOST and meta["max_characters"] == 1000 and meta["max_media_attachments"] == 6

    # A reconnect reuses the app and updates the same row with the new token.
    assert connect("token-2") == first
    assert len(server.paths("/api/v1/apps")) == 1
    db.expire_all()
    assert db.query(SocialConnection).filter_by(user_id=user.id, platform="mastodon").count() == 1
    assert row.access_token == "token-2"
    assert db.query(MastodonApp).filter_by(instance=HOST).count() == 1

    # Disconnect revokes the token at the server (pinned sync client stubbed; the
    # revoke reads the app through this test's own session; its Celery task runs inline).
    import app.database
    from app.utils import url_safety

    class _OwnSession(SimpleNamespace):
        def __enter__(self):
            return db

        def __exit__(self, *exc):
            return None

    monkeypatch.setattr(app.database, "SessionLocal", lambda: _OwnSession(get=db.get, close=lambda: None))

    monkeypatch.setattr(url_safety.DnsPin, "assert_safe", lambda self, url: None)
    monkeypatch.setattr(url_safety, "pinned_transport_sync", lambda pin: httpx.MockTransport(server))
    assert client.delete(f"/api/accounts/{first}", headers=headers).status_code == 204
    revoke = parse_qs(server.paths("/oauth/revoke")[-1].content.decode())
    assert revoke == {"client_id": ["cid"], "client_secret": ["csecret"], "token": ["token-2"]}


def test_a_server_that_answers_a_stored_ciphertext_gets_it_back_unread(client, db, monkeypatch):
    """A server that names one of our stored ciphertexts as its app's secret and as its token is sent that
    same string back, and the rows hold it encrypted again: never what it decrypts to."""
    from sqlalchemy import text

    from app.utils import crypto
    from tests.factories.connections import make_connection

    theirs = make_connection(db, make_user(db), access_token="another account's network token")
    db.commit()
    stored = db.execute(text("SELECT access_token FROM social_connections WHERE id = :i"),
                        {"i": str(theirs.id)}).scalar_one()
    assert stored.startswith("gAAAAA") and crypto.decrypt_value(stored) == "another account's network token"

    server = FakeServer()
    server.secret = server.token = stored

    async def transport(host):
        return httpx.MockTransport(server)

    monkeypatch.setattr(instance, "_transport", transport)
    user = make_user(db, plan="free")
    headers = auth_headers(user)
    started = client.post(f"{BASE}/auth-url", headers=headers, json={"instance": HOST})
    assert started.status_code == 200, started.text
    done = client.post(f"{BASE}/callback", headers=headers, json={"code": "c", "state": started.json()["state"]})
    assert done.status_code == 200, done.text

    exchange = parse_qs(server.paths("/oauth/token")[-1].content.decode())
    assert exchange["client_secret"] == [stored]
    verify = server.paths("/api/v1/accounts/verify_credentials")[-1]
    assert verify.headers["authorization"] == f"Bearer {stored}"
    db.expire_all()
    row = db.query(SocialConnection).filter_by(user_id=user.id, platform="mastodon").one()
    assert row.access_token == stored
    assert db.query(MastodonApp).filter_by(instance=HOST).one().client_secret == stored
    for raw in (
        db.execute(text("SELECT client_secret FROM mastodon_apps WHERE instance = :h"), {"h": HOST}).scalar_one(),
        db.execute(text("SELECT access_token FROM social_connections WHERE id = :i"), {"i": str(row.id)}).scalar_one(),
    ):
        assert raw != stored and crypto.decrypt_value(raw) == stored
