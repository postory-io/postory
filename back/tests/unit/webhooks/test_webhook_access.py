"""Who may manage which webhook: an API key over ``/api/v1/webhooks``
(scope per event, the cap, revoke turns its webhooks off), and the web's
``/api/webhooks`` on the login session (secret shown once, a test send, the
delivery log). Every send is answered by a patched sender; DNS is patched.
"""

from __future__ import annotations

import httpx
import pytest

from app.mcp.links import api_keys_url
from app.mcp.scopes import SCOPE_DATA, label
from app.models.webhook import WebhookDelivery, WebhookEndpoint
from app.services import api_keys
from app.services.webhooks import deliver
from app.utils import url_safety
from app.utils.url_safety.post import PostResult
from tests.factories import auth_headers, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

URL = "https://hooks.example.com/in"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "webhooks_allow_private_targets", False)
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr("app.tasks.webhooks.deliver_webhook.delay", lambda delivery_id: None)


@pytest.fixture()
def receiver(monkeypatch):
    sent: list[dict] = []

    def fake_post(url, body, *, headers, **kw):
        sent.append({"url": url, "headers": headers, "body": body})
        return PostResult(status_code=200, elapsed_ms=4)

    monkeypatch.setattr(deliver, "post_json_sync", fake_post)
    return sent


async def _call(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


def _key(db, user, scopes=()):
    return api_keys.create_key(db, user, name="script", scopes=list(scopes))


# --------------------------------------------------------------------------- #
# /api/v1/webhooks with an API key
# --------------------------------------------------------------------------- #
async def test_a_read_key_subscribes_to_posts_but_replies_need_data(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = _key(db, user)

    ok = await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": URL, "events": ["post.published"]})
    refused = await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": URL, "events": ["reply.received"]})

    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["secret"].startswith("whsec_") and body["webhook"]["created_via"] == "api"
    assert refused.status_code == 403 and refused.json()["code"] == "scope_required"
    # The words every other key refusal uses: the row's name, the whole new key, the way there.
    problem = refused.json()
    detail = problem["message"]
    assert problem["required_scope"] == SCOPE_DATA and problem["event"] == "reply.received"
    assert problem["settings_url"] == api_keys_url() and "postory:data" not in detail
    assert detail.startswith("The reply.received event needs one more permission.")
    assert f'Turn on "{label(SCOPE_DATA)}" for this key' in detail
    ep = db.get(WebhookEndpoint, body["webhook"]["id"])
    assert ep.mcp_grant_id is not None and ep.secret == body["secret"]

    listed = await _call(fastapi_app, "GET", "/api/v1/webhooks", key)
    assert listed.status_code == 200 and "secret" not in listed.text.replace("secret_hint", "")

    _, data_key = _key(db, user, [SCOPE_DATA])
    allowed = await _call(fastapi_app, "POST", "/api/v1/webhooks", data_key, {"url": URL, "events": ["reply.received"]})
    assert allowed.status_code == 201, allowed.text


async def test_a_private_target_and_an_unknown_event_are_refused(fastapi_app, db, fake_redis, monkeypatch):
    user = make_user(db)
    _, key = _key(db, user)
    unknown = await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": URL, "events": ["post.liked"]})
    assert unknown.status_code == 422
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["169.254.169.254"])
    private = await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": URL, "events": ["post.failed"]})
    assert private.status_code == 403 and private.json()["code"] == "private_address"


async def test_the_eleventh_webhook_is_a_conflict(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = _key(db, user)
    for i in range(10):
        r = await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": f"{URL}/{i}", "events": ["post.published"]})
        assert r.status_code == 201, r.text
    over = await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": URL, "events": ["post.published"]})
    assert over.status_code == 409 and over.json()["code"] == "conflict"


async def test_revoking_the_key_turns_its_webhooks_off_and_drops_their_queue(fastapi_app, db, fake_redis, receiver):
    from app.services.webhooks import events

    user = make_user(db)
    row, key = _key(db, user)
    created = await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": URL, "events": ["post.published"]})
    web = WebhookEndpoint(user_id=user.id, name="web", url=URL, secret="whsec_" + "A" * 32, events=["post.published"])
    db.add(web)
    db.commit()
    ids = events.emit(db, user_id=user.id, type="post.published", data={}, dedupe_key="k:revoke")
    db.commit()
    key_hook = created.json()["webhook"]["id"]
    (pending,) = [d for d in ids if str(db.get(WebhookDelivery, d).endpoint_id) == key_hook]

    api_keys.revoke_key(db, user, row["id"])

    ep = db.get(WebhookEndpoint, created.json()["webhook"]["id"])
    db.refresh(ep)
    db.refresh(web)
    assert (ep.is_enabled, ep.disabled_reason) == (False, "revoked")
    assert web.is_enabled is True  # the web's own webhook is not the key's
    assert db.get(WebhookDelivery, pending).status == "abandoned"
    after = events.emit(db, user_id=user.id, type="post.published", data={}, dedupe_key="k:after")
    assert [db.get(WebhookDelivery, d).endpoint_id for d in after] == [web.id]
    assert receiver == []


async def test_a_key_that_repoints_a_web_webhook_takes_it_over(fastapi_app, db, fake_redis, receiver):
    user = make_user(db)
    row, key = _key(db, user)
    web = WebhookEndpoint(user_id=user.id, name="web", url=URL, secret="whsec_" + "A" * 32, events=["post.published"])
    db.add(web)
    db.commit()

    renamed = await _call(fastapi_app, "PATCH", f"/api/v1/webhooks/{web.id}", key, {"name": "same url"})
    assert renamed.status_code == 200, renamed.text
    db.refresh(web)
    assert web.mcp_grant_id is None  # only a new URL moves it to the key

    moved = await _call(fastapi_app, "PATCH", f"/api/v1/webhooks/{web.id}", key, {"url": f"{URL}/elsewhere"})
    assert moved.status_code == 200, moved.text
    db.refresh(web)
    assert web.mcp_grant_id is not None

    api_keys.revoke_key(db, user, row["id"])
    db.refresh(web)
    assert (web.is_enabled, web.disabled_reason) == (False, "revoked")


async def test_the_key_tests_and_reads_the_delivery_log(fastapi_app, db, fake_redis, receiver):
    user = make_user(db)
    _, key = _key(db, user)
    hook = (await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": URL, "events": ["post.published"]})).json()
    hook_id = hook["webhook"]["id"]

    sent = await _call(fastapi_app, "POST", f"/api/v1/webhooks/{hook_id}/test", key)
    assert sent.status_code == 200, sent.text
    assert (sent.json()["status"], sent.json()["last_status_code"], sent.json()["event_type"]) == ("succeeded", 200, "webhook.test")
    log = await _call(fastapi_app, "GET", f"/api/v1/webhooks/{hook_id}/deliveries", key)
    assert [d["event_type"] for d in log.json()["deliveries"]] == ["webhook.test"]
    assert receiver[0]["headers"]["webhook-signature"].startswith("v1,")

    rotated = await _call(fastapi_app, "POST", f"/api/v1/webhooks/{hook_id}/rotate-secret", key)
    assert rotated.json()["secret"] != hook["secret"]
    gone = await _call(fastapi_app, "DELETE", f"/api/v1/webhooks/{hook_id}", key)
    assert gone.status_code == 200
    assert (await _call(fastapi_app, "GET", f"/api/v1/webhooks/{hook_id}", key)).status_code == 404


async def test_another_users_webhook_is_not_found(fastapi_app, db, fake_redis):
    owner, stranger = make_user(db), make_user(db)
    _, key = _key(db, owner)
    _, other_key = _key(db, stranger)
    hook_id = (await _call(fastapi_app, "POST", "/api/v1/webhooks", key, {"url": URL, "events": ["post.published"]})).json()["webhook"]["id"]
    for method, path in (("GET", ""), ("DELETE", ""), ("POST", "/test"), ("GET", "/deliveries")):
        r = await _call(fastapi_app, method, f"/api/v1/webhooks/{hook_id}{path}", other_key)
        assert r.status_code == 404, (method, path, r.text)


# --------------------------------------------------------------------------- #
# /api/webhooks on the login session
# --------------------------------------------------------------------------- #
def _no_dns(host):
    import socket

    raise socket.gaierror("no such host")


@pytest.mark.parametrize(
    ("url", "reason"),
    [("https://nowhere.invalid/in", "host_unresolved"), ("https://user:pw@hooks.example.com/in", "bad_url"),
     ("https://[hooks.example.com/in", "bad_url")],
)
def test_a_refused_url_names_its_reason_on_both_transports(client, db, fastapi_app, fake_redis, monkeypatch, url, reason):
    """``code`` stays ``invalid_argument``; ``reason`` is what a client words the
    refusal by (the web toast, never the English message )."""
    import asyncio

    monkeypatch.setattr(url_safety, "_resolve", _no_dns)
    user = make_user(db)
    body = {"url": url, "events": ["post.failed"]}
    web = client.post("/api/webhooks", headers=auth_headers(user), json=body)
    assert web.status_code == 422, web.text
    assert web.json()["detail"]["code"] == "invalid_argument" and web.json()["detail"]["reason"] == reason
    _, key = _key(db, user)
    rest = asyncio.run(_call(fastapi_app, "POST", "/api/v1/webhooks", key, body))
    assert rest.status_code == 422 and rest.json()["code"] == "invalid_argument" and rest.json()["reason"] == reason


@pytest.mark.parametrize(
    ("url", "events_", "reason"),
    [
        ("https://hooks.example.com/" + "a" * 2000, ["post.failed"], "too_long"),
        (URL, [], "no_events"),
        (URL, ["post.liked"], "unknown_event"),
    ],
)
def test_the_service_backstops_name_their_reason(db, url, events_, reason):
    """Both bodies refuse these first; the service's own refusal still names why."""
    from app.services.webhooks.endpoints import WebhookError, create_endpoint

    user = make_user(db)
    with pytest.raises(WebhookError) as refused:
        create_endpoint(db, user.id, url=url, events_=events_, name=None, connection_ids=None, created_via="web")
    assert refused.value.code == "invalid_argument" and refused.value.fields["reason"] == reason


def test_the_web_routes_refuse_an_api_key(raw_client, db):
    user = make_user(db)
    _, key = _key(db, user)
    assert raw_client.get("/api/webhooks", headers={"Authorization": f"Bearer {key}"}).status_code == 401


# --------------------------------------------------------------------------- #
# A key manages only the webhooks whose events it may receive
# --------------------------------------------------------------------------- #
async def test_a_read_key_cannot_repoint_rotate_or_delete_a_data_webhook(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = _key(db, user)  # no postory:data
    web = WebhookEndpoint(
        user_id=user.id, name="web", url=URL, secret="whsec_" + "A" * 32, events=["reply.received", "post.failed"],
    )
    db.add(web)
    db.commit()
    path = f"/api/v1/webhooks/{web.id}"

    for method, sub, body in (
        ("PATCH", "", {"url": "https://attacker.example.com/in"}),
        ("PATCH", "", {"is_enabled": False}),
        ("PATCH", "", {"connection_ids": []}),
        ("POST", "/rotate-secret", None),
        ("DELETE", "", None),
    ):
        r = await _call(fastapi_app, method, path + sub, key, body)
        assert r.status_code == 403 and r.json()["code"] == "scope_required", (method, sub, r.text)

    db.refresh(web)
    assert (web.url, web.is_enabled, web.secret) == (URL, True, "whsec_" + "A" * 32)
    # Still readable (no secret) and a post-only webhook stays the read key's to change.
    assert (await _call(fastapi_app, "GET", path, key)).status_code == 200
    _, data_key = _key(db, user, [SCOPE_DATA])
    moved = await _call(fastapi_app, "PATCH", path, data_key, {"url": "https://hooks.example.com/new"})
    assert moved.status_code == 200 and moved.json()["url"] == "https://hooks.example.com/new"


# --------------------------------------------------------------------------- #
# A key a sign-out everywhere, a pause or a block stopped sends nothing
# --------------------------------------------------------------------------- #
def _key_hook(db, user, grant_id, events_=("post.published",)):
    ep = WebhookEndpoint(
        user_id=user.id, name="key", url=URL, secret="whsec_" + "B" * 32, events=list(events_),
        created_via="api", mcp_grant_id=grant_id,
    )
    db.add(ep)
    db.commit()
    return ep


@pytest.mark.parametrize("stop", ["token_version", "grant_paused", "access_paused", "blocked"])
def test_a_stopped_key_gets_no_new_event_and_no_pending_send(db, receiver, stop):
    from datetime import datetime, timezone

    from app.models.mcp_oauth import McpOAuthGrant
    from app.models.user import BLOCKED_STATUSES
    from app.services.webhooks import events

    user = make_user(db)
    _key(db, user)
    grant = db.query(McpOAuthGrant).filter(McpOAuthGrant.user_id == user.id).one()
    ep = _key_hook(db, user, grant.id)
    (pending,) = events.emit(db, user_id=user.id, type="post.published", data={}, dedupe_key=f"k:{stop}:1")
    db.commit()

    now = datetime.now(timezone.utc)
    if stop == "token_version":
        user.token_version = (user.token_version or 0) + 1  # password reset / sign out everywhere
    elif stop == "grant_paused":
        grant.paused_at = now
    elif stop == "access_paused":
        user.mcp_access_paused_at = now
    else:
        user.status = sorted(BLOCKED_STATUSES)[0]
    db.commit()

    assert events.emit(db, user_id=user.id, type="post.published", data={}, dedupe_key=f"k:{stop}:2") == []
    deliver.attempt(db, pending)
    assert db.get(WebhookDelivery, pending).status == "abandoned"
    assert receiver == []
    assert db.get(WebhookEndpoint, ep.id).is_enabled is True  # stopped, not turned off


def test_a_live_key_still_receives(db, receiver):
    from app.models.mcp_oauth import McpOAuthGrant
    from app.services.webhooks import events

    user = make_user(db)
    _key(db, user)
    grant = db.query(McpOAuthGrant).filter(McpOAuthGrant.user_id == user.id).one()
    _key_hook(db, user, grant.id)
    (pending,) = events.emit(db, user_id=user.id, type="post.published", data={}, dedupe_key="k:live")
    db.commit()
    deliver.attempt(db, pending)
    assert db.get(WebhookDelivery, pending).status == "succeeded" and len(receiver) == 1
