"""Adversarial OAuth entry/exit and delegated-token regressions."""
import base64
import hashlib

import httpx
import pytest
from fastapi import FastAPI
from mcp.server.auth.provider import AuthorizeError, RegistrationError
from starlette.applications import Starlette

from app.api.deps import get_current_active_user
from app.api.routes.mcp_oauth import router
from app.mcp import oauth_store, telemetry_lifecycle
from app.mcp.auth import verify_postory_token
from app.mcp.oauth_policy import mcp_issuer, mcp_resource, safe_callback
from app.mcp.oauth_provider import MCP_SCOPES, PostoryOAuthProvider
from app.models.mcp_oauth import McpOAuthGrant
from app.utils.security import create_access_token, decode_token
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._oauth_support import _client_info, _consent, _grant, _params
from tests.unit.mcp.test_mcp_auth import _make_grant, _mcp_token

pytestmark = pytest.mark.db

HOSTILE = [
    "javascript:void(document.documentElement.dataset.probe=1)//",
    "data:text/html,hello", "file:///tmp/code", "vbscript:msgbox(1)",
    "https://user:pass@example.com/cb", "https://example.com/cb#fragment",
    "http://evil.example/cb", "http://localhost.evil.example/cb",
]


async def test_dcr_rejects_hostile_callback_before_storage(db):
    provider = PostoryOAuthProvider()
    for callback in HOSTILE:
        client = _client_info(redirect_uris=[callback])
        with pytest.raises(RegistrationError):
            await provider.register_client(client)
        assert oauth_store.get_client_data(client.client_id) is None, callback


SUPPORTED = [
    "https://claude.ai/api/mcp/auth_callback", "https://chatgpt.com/connector_platform/oauth_redirect",
    "http://localhost:19999/callback", "http://127.0.0.1:1234/cb", "http://[::1]:4321/cb",
    "cursor://anysphere.cursor-mcp/oauth/callback", "grokbot://mcp/oauth/callback",
]


async def test_supported_callbacks_register_and_authorize(db, fake_redis):
    provider = PostoryOAuthProvider()
    for callback in SUPPORTED:
        client = _client_info(redirect_uris=[callback])
        await provider.register_client(client)
        assert await provider.get_client(client.client_id), callback
        assert "/ai-apps/connect?txn=" in await provider.authorize(client, _params(redirect_uri=callback)), callback


async def test_legacy_parked_transaction_cannot_redirect_or_mint(db, fake_redis):
    """Parked before callbacks were checked: neither read nor decided (every unsafe one:
    ``test_an_unsafe_callback_is_no_safe_callback``)."""
    user = make_user(db)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_active_user] = lambda: user
    txn_id = oauth_store.create_txn({
        "client_id": "old-hostile-client", "redirect_uri": HOSTILE[0], "scopes": MCP_SCOPES,
    })
    transport = httpx.ASGITransport(app, client=(f"legacy-{user.id}", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get(f"/mcp/oauth/txn/{txn_id}")).status_code == 404
        for approve in (False, True):
            response = await client.post("/mcp/oauth/consent", json={"txn_id": txn_id, "approve": approve})
            assert response.status_code == 404, approve
            assert "redirect_url" not in response.json(), approve
    assert db.query(McpOAuthGrant).filter_by(user_id=user.id).count() == 0


async def test_only_the_consent_card_counts_as_a_view(db, fake_redis, monkeypatch):
    """/welcome peeks the same request to name the waiting app: no view."""
    user = make_user(db)
    seen = []
    monkeypatch.setattr(telemetry_lifecycle, "consent_viewed", lambda **kw: seen.append(kw))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_active_user] = lambda: user
    txn_id = oauth_store.create_txn({
        "client_id": "c1", "client_name": "Claude",
        "redirect_uri": "https://claude.ai/api/mcp/auth_callback", "scopes": MCP_SCOPES,
    })
    transport = httpx.ASGITransport(app, client=(f"view-{user.id}", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get(f"/mcp/oauth/txn/{txn_id}")).status_code == 200
        assert seen == []
        assert (await client.get(f"/mcp/oauth/txn/{txn_id}?view=true")).status_code == 200
    assert [(v["user_id"], v["client_name"]) for v in seen] == [(user.id, "Claude")]


async def test_sdk_http_rejects_registration_and_legacy_error_redirects(db, fake_redis):
    provider = PostoryOAuthProvider()
    hostile = _client_info(redirect_uris=[HOSTILE[0]])
    # Model a row created before hardening; provider lookup must hide it before
    # SDK scope and even request-shape errors build their own redirect.
    oauth_store.save_client(hostile.client_id, hostile.model_dump(mode="json"))
    app = Starlette(routes=provider.get_routes())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        metadata = hostile.model_dump(mode="json", exclude_none=True)
        metadata.pop("client_id")
        response = await client.post("/register", json=metadata)
        assert response.status_code == 400
        for response_type, scope in [("code", "postory:read"), ("bad", "bad")]:
            response = await client.get("/authorize", params={
                "client_id": hostile.client_id, "redirect_uri": HOSTILE[0],
                "response_type": response_type, "scope": scope,
                "code_challenge": "a" * 43, "code_challenge_method": "S256",
            })
            assert response.status_code == 400
            assert "location" not in response.headers


@pytest.mark.parametrize("resource", ["https://attacker.example/api/mcp", "http://localhost:9999/api/mcp", ""])
async def test_wrong_resource_rejected_at_authorize_and_token(db, fake_redis, resource):
    provider = PostoryOAuthProvider()
    with pytest.raises(AuthorizeError):
        await provider.authorize(_client_info(), _params(resource=resource))
    app = Starlette(routes=provider.get_routes())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        response = await client.post("/token", data={"grant_type": "refresh_token", "resource": resource})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_target"


async def test_only_the_grant_moves_a_rotation_chain_never_the_client(db, fake_redis):
    """What a client asks for at refresh is not an authority either way.

    Asking for LESS no longer narrows the connection: ChatGPT's authorize
    request carries no `postory:publish`, and while the client's frozen list
    was the ceiling, a user who ticked publishing on in Postory could never
    reach it — reconnecting only repeated the same request. Asking
    for MORE has never worked and still does not. What narrows a chain is the
    USER narrowing the grant, and that bites on the very next mint and call.
    """
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    original = await _grant(provider, client, user)
    grant = db.query(McpOAuthGrant).filter(McpOAuthGrant.user_id == user.id).one()

    refresh = await provider.load_refresh_token(client, original.refresh_token)
    asked_low = await provider.exchange_refresh_token(client, refresh, ["postory:read"])
    assert asked_low.scope == " ".join(MCP_SCOPES)  # RFC 6749 §5.1: report the truth
    assert (await verify_postory_token(asked_low.access_token)).scopes == sorted(MCP_SCOPES)

    grant.scopes = ["postory:read", "postory:drafts"]
    db.flush()
    descendant = await provider.load_refresh_token(client, asked_low.refresh_token)
    asked_high = await provider.exchange_refresh_token(client, descendant, list(MCP_SCOPES))
    assert asked_high.scope == "postory:read postory:drafts"
    access = await verify_postory_token(asked_high.access_token)
    assert access.scopes == ["postory:drafts", "postory:read"]
    child = await provider.load_refresh_token(client, asked_high.refresh_token)
    assert child.scopes == ["postory:drafts", "postory:read"]


async def test_legacy_or_wrongly_bound_mcp_tokens_fail_closed(db):
    user = make_user(db)
    grant = _make_grant(db, user)
    assert await verify_postory_token(_mcp_token(user, grant)) is not None
    for claims in (
        {"aud": None}, {"iss": None}, {"aud": "https://elsewhere.example/api/mcp"},
        {"iss": "https://elsewhere.example/api/mcp"}, {"aud": [mcp_resource(), "https://elsewhere.example"]},
        {"scp": None}, {"scp": ["postory:read"]},
    ):
        assert await verify_postory_token(_mcp_token(user, grant, extra=claims)) is None, claims


def test_normal_login_decode_unchanged(db):
    user = make_user(db)
    token = create_access_token(str(user.id), token_version=user.token_version or 0)
    claims = decode_token(token)
    assert claims["sub"] == str(user.id)
    assert "aud" not in claims and "iss" not in claims and "use" not in claims


def test_an_unsafe_callback_is_no_safe_callback():
    for url in (
        *HOSTILE,
        # What a parser may read two ways.
        " javascript:alert(1)", "java\nscript:alert(1)", "https:\\evil.example/cb", "https://example.com/cb\x00",
        "http://127.1/cb", "http://0x7f000001/cb",
    ):
        assert not safe_callback(url), url


async def test_metadata_resource_matches_code_and_refresh_token_audience(db, fake_redis):
    provider = PostoryOAuthProvider()
    app = Starlette(routes=provider.get_routes(mcp_path="/"))
    user = make_user(db)
    client_info = _client_info()
    await provider.register_client(client_info)
    verifier = "v" * 48
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        # Inspect generated metadata itself, not only provider private fields.
        metadata_route = next(route for route in app.routes if "oauth-protected-resource" in route.path)
        metadata = (await client.get(metadata_route.path)).json()
        assert metadata["resource"] == mcp_resource()
        assert metadata["authorization_servers"] == [mcp_issuer()]
        # What a client reads to decide which scopes to ask for.
        assert metadata["scopes_supported"] == MCP_SCOPES
        url = await provider.authorize(client_info, _params(resource=metadata["resource"], code_challenge=challenge))
        txn = oauth_store.consume_txn(url.split("txn=")[1])
        code, _ = _consent(txn, user)
        response = await client.post("/token", data={
            "grant_type": "authorization_code", "client_id": client_info.client_id,
            "code": code, "code_verifier": verifier, "redirect_uri": str(client_info.redirect_uris[0]),
            "resource": metadata["resource"],
        })
        assert response.status_code == 200, response.text
        tokens = response.json()
        claims = decode_token(tokens["access_token"], audience=mcp_resource(), issuer=mcp_issuer())
        assert claims["aud"] == metadata["resource"]
        assert claims["iss"] == metadata["authorization_servers"][0]
        response = await client.post("/token", data={
            "grant_type": "refresh_token", "client_id": client_info.client_id,
            "refresh_token": tokens["refresh_token"], "scope": "postory:read",
            "resource": metadata["resource"],
        })
        assert response.status_code == 200, response.text
        # The client asked to narrow to `postory:read` and gets the whole grant
        # back: a DELIBERATE deviation from RFC 6749 §6, which lets a client
        # request a subset at refresh. Honouring it is what trapped a real user
        # — ChatGPT's requests carry no `postory:publish`, so the connection
        # could never gain it however often she ticked the box or reconnected
        # and it puts the client, not the user, in charge of the
        # user's permissions. Narrowing stays available where it belongs: she
        # unticks the row in Postory and `auth` intersects on the next call.
        # §5.1 is honoured instead — the response reports what was granted.
        refreshed = response.json()
        assert refreshed["scope"] == " ".join(MCP_SCOPES)
        assert (await verify_postory_token(refreshed["access_token"])).scopes == sorted(MCP_SCOPES)


async def test_live_grant_reduction_stops_existing_token_and_expansion_cannot_widen_it(db):
    user = make_user(db)
    grant = _make_grant(db, user, scopes=list(MCP_SCOPES))
    broad = _mcp_token(user, grant, extra={"scp": " ".join(MCP_SCOPES)})
    narrow = _mcp_token(user, grant)
    grant.scopes = ["postory:read"]
    db.flush()
    assert (await verify_postory_token(broad)).scopes == ["postory:read"]
    grant.scopes = list(MCP_SCOPES)
    db.flush()
    assert (await verify_postory_token(narrow)).scopes == ["postory:read"]


@pytest.mark.parametrize(("name", "callback", "host", "local", "verified"), [
    ("Claude", "https://claude.ai/api/mcp/auth_callback", "claude.ai", False, True),
    ("ChatGPT", "https://chatgpt.com/connector_platform/oauth_redirect", "chatgpt.com", False, True),
    # A self-declared name the callback host does not back: the phishing case.
    ("Claude", "https://evil.example/cb", "evil.example", False, False),
    ("Claude", "https://claude.ai.evil.example/cb", "claude.ai.evil.example", False, False),
    ("Claude", "https://chatgpt.com/cb", "chatgpt.com", False, False),
    ("Google", "https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-1-example", "oauth-redirect.googleusercontent.com", False, True),
    ("Grok", "https://grok.com/connectors-oauth-exchange-code/", "grok.com", False, True),
    ("Make", "https://www.make.com/oauth/cb/app", "www.make.com", False, True),
    ("Zapier MCP Integration", "https://zapier.com/dashboard/auth/oauth/return/App1CLIAPI/", "zapier.com", False, True),
    # A known app's domain, but an address that hands the code to whoever made the hook, the bucket or the page.
    ("Zapier", "https://hooks.zapier.com/hooks/catch/1/abc/", "hooks.zapier.com", False, False),
    ("Make", "https://hook.eu1.make.com/abc", "hook.eu1.make.com", False, False),
    ("Google", "https://storage.googleusercontent.com/bucket/x.html", "storage.googleusercontent.com", False, False),
    ("Google", "https://oauth-redirect.googleusercontent.com/r/someones-project", "oauth-redirect.googleusercontent.com", False, False),
    ("ChatGPT", "https://chatgpt.com/g/someones-gpt", "chatgpt.com", False, False),
    ("ChatGPT", "https://chatgpt.com/connector/../g/someones-gpt", "chatgpt.com", False, False),
    ("Claude", "https://claude.ai/api/mcp/%2e%2e/x", "claude.ai", False, False),
    (None, "https://claude.ai/api/mcp/auth_callback", "claude.ai", False, False),
    ("Claude Code (postory)", "http://localhost:19999/callback", "localhost", True, False),
    ("Codex", "http://[::1]:4321/cb", "::1", True, False),
])
def test_a_callback_is_named_by_its_host_and_verified_only_for_its_own_app(name, callback, host, local, verified):
    from app.mcp.client_family import redirect_identity

    assert redirect_identity(callback, name) == (host, local, verified)


async def test_consent_card_names_where_the_code_goes(db, fake_redis):
    """The phishing case as the card reads it: a self-declared name its callback host does not back."""
    user = make_user(db)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_active_user] = lambda: user
    txn_id = oauth_store.create_txn({
        "client_id": "c1", "client_name": "Claude", "redirect_uri": "https://evil.example/cb", "scopes": MCP_SCOPES,
    })
    transport = httpx.ASGITransport(app, client=(f"host-{user.id}", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = (await client.get(f"/mcp/oauth/txn/{txn_id}")).json()
    assert (body["redirect_host"], body["redirect_local"], body["name_verified"]) == ("evil.example", False, False)


def test_look_alike_unicode_host_is_shown_in_ascii():
    from app.mcp.client_family import redirect_identity

    host, local, verified = redirect_identity("https://сlaude.ai/cb", "Claude")  # Cyrillic "…"
    assert host.isascii() and host.startswith("xn--") and not local and not verified


#: What Cursor registers for its connectors, Grok Bot among them: all must pass or the client is refused whole.
CURSOR_CALLBACKS = [
    "cursor://anysphere.cursor-mcp/oauth/callback",
    "https://www.cursor.com/agents/mcp/oauth/callback",
    "http://localhost:8787/callback",
]


async def test_only_the_two_exact_app_callbacks_pass(db):
    for callback in [
    "cursor://anysphere.cursor-mcp/oauth/callbacks", "cursor://anysphere.cursor-mcp/oauth/callback?next=x",
    "cursor://anysphere.cursor-mcp/oauth/callback/..", "cursor://evil/oauth/callback",
    "cursor://anysphere.cursor-mcp.evil/oauth/callback", "cursor://Anysphere.cursor-mcp/oauth/callback",
    "cursor://anysphere.cursor-mcp:80/oauth/callback", "cursor://u@anysphere.cursor-mcp/oauth/callback",
    "grokbot://mcp/oauth/callback#x", "grokbot://mcp/oauth/Callback", "grokbot://mcp.evil/oauth/callback",
    "grokbot://app/v1/plugin/add", "vscode://anysphere.cursor-mcp/oauth/callback",
]:
        assert not safe_callback(callback)
        with pytest.raises(AuthorizeError):
            client = _client_info(redirect_uris=CURSOR_CALLBACKS)
            await PostoryOAuthProvider().authorize(client, _params(redirect_uri=callback))


async def test_a_scheme_in_capitals_is_stored_as_the_listed_address(db):
    client = _client_info(redirect_uris=["CURSOR://anysphere.cursor-mcp/oauth/callback"])
    await PostoryOAuthProvider().register_client(client)
    assert oauth_store.get_client_data(client.client_id)["redirect_uris"] == [CURSOR_CALLBACKS[0]]


async def test_one_unsafe_callback_still_refuses_the_whole_client(db, caplog):
    client = _client_info(redirect_uris=[*CURSOR_CALLBACKS, "myapp://host/cb?secret=1"])
    with caplog.at_level("INFO", logger="app.mcp.oauth_provider"), pytest.raises(RegistrationError):
        await PostoryOAuthProvider().register_client(client)
    assert oauth_store.get_client_data(client.client_id) is None
    assert "myapp://host" in caplog.text and "secret" not in caplog.text


async def test_app_callback_takes_its_code_only_with_the_pkce_verifier(db, fake_redis):
    provider = PostoryOAuthProvider()
    app = Starlette(routes=provider.get_routes(mcp_path="/"))
    user = make_user(db)
    client = _client_info(redirect_uris=CURSOR_CALLBACKS, client_name="Cursor")
    await provider.register_client(client)
    verifier = "v" * 48
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    async def code() -> str:
        url = await provider.authorize(client, _params(redirect_uri=CURSOR_CALLBACKS[0], code_challenge=challenge))
        return _consent(oauth_store.consume_txn(url.split("txn=")[1]), user)[0]

    form = {"grant_type": "authorization_code", "client_id": client.client_id, "redirect_uri": CURSOR_CALLBACKS[0]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
        # What a program that only caught the redirect could send: no verifier, or a guess.
        for wrong in ({}, {"code_verifier": "w" * 48}):
            refused = await http.post("/token", data={**form, "code": await code(), **wrong})
            assert refused.status_code in (400, 401) and "access_token" not in refused.text, (wrong, refused.text)
            assert "verifier" in refused.text, refused.text
        answer = await http.post("/token", data={**form, "code": await code(), "code_verifier": verifier})
        assert answer.status_code == 200, answer.text


def test_app_callback_is_shown_as_an_app_on_this_computer():
    from app.mcp.client_family import client_family, redirect_identity

    assert redirect_identity(CURSOR_CALLBACKS[0], "Cursor")[1:] == (True, False)
    assert redirect_identity("grokbot://mcp/oauth/callback", "Grok Bot")[1:] == (True, False)
    assert client_family({"client_name": "Grok Bot", "redirect_uris": ["grokbot://mcp/oauth/callback"]}) == "grok"
    assert client_family({"client_name": "Cursor", "redirect_uris": CURSOR_CALLBACKS}) == "cursor"
