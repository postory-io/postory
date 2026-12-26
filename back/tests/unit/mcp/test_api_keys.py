"""API keys as grants: create, verify, rotate, revoke, the web
routes, and the ``/api/v1`` dependency that accepts a ``pst_`` key and nothing
else."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

from app.api.api_key_auth import ApiCaller
from app.mcp.auth import resolve_caller
from app.mcp.scopes import SCOPE_DATA, SCOPE_DRAFTS, SCOPE_IMPORT, SCOPE_PUBLISH, SCOPE_READ
from app.models.api_key import ApiKey
from app.models.mcp_oauth import McpAuditEvent, McpOAuthGrant
from app.services import api_keys
from app.services.mcp_grants import list_grants
from tests.factories import make_user
from tests.factories.users import auth_headers
from tests.unit.mcp.test_mcp_auth import _make_grant, _mcp_token

pytestmark = pytest.mark.db


def _key(db, user, scopes=(), name="n8n"):
    row, plaintext = api_keys.create_key(db, user, name=name, scopes=list(scopes))
    return row, plaintext


def test_create_shows_the_key_once_and_stores_only_its_hash(db):
    user = make_user(db)
    row, plaintext = _key(db, user, scopes=[SCOPE_PUBLISH])

    lookup, secret = api_keys.parse_key(plaintext)
    stored = db.get(ApiKey, row["id"])
    assert stored.secret_hash == hashlib.sha256(secret.encode()).hexdigest()
    assert secret not in " ".join(str(getattr(stored, c.key)) for c in ApiKey.__table__.columns)
    assert stored.lookup_id == lookup and row["display"].endswith(secret[-4:])
    # Listed without the secret, and the grant behind it is a key grant.
    (listed,) = api_keys.list_keys(db, user)
    assert secret not in str(listed)
    grant = db.get(McpOAuthGrant, stored.grant_id)
    assert (grant.kind, grant.client_id) == ("api_key", f"apikey:{stored.id}")
    # "Postory drafts" is always granted, like a consent; publish was ticked.
    assert grant.scopes == [SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH]


def test_a_scope_without_its_prerequisite_is_dropped_and_unknown_refused(db):
    user = make_user(db)
    row, _ = _key(db, user, scopes=[SCOPE_IMPORT])
    assert row["scopes"] == [SCOPE_READ, SCOPE_DRAFTS]
    with pytest.raises(ValueError):
        _key(db, user, scopes=["postory:everything"])


def test_verify_ok_wrong_revoked(db):
    user = make_user(db)
    row, plaintext = _key(db, user)
    ok = api_keys.verify(db, plaintext)
    assert ok.reason is None and ok.user_id == user.id and ok.key_name == "n8n"
    assert api_keys.verify(db, plaintext[:-2] + "zz").reason == "key_mismatch"
    assert api_keys.verify(db, "pst_nonexistent0_x").reason == "bad_key"
    assert api_keys.verify(db, "pst_aaaaaaaaaaaa_secret").reason == "key_not_found"

    api_keys.revoke_key(db, user, row["id"])
    assert api_keys.verify(db, plaintext).reason == "key_revoked"


def test_rotation_keeps_the_old_key_24_hours_on_the_same_grant(db):
    user = make_user(db)
    row, old = _key(db, user)
    rotated, new = api_keys.rotate_key(db, user, row["id"])

    assert rotated["grant_id"] == row["grant_id"] and new != old
    assert rotated["previous_valid_until"] is not None
    assert api_keys.verify(db, new).reason is None
    assert api_keys.verify(db, old).reason is None  # inside the overlap
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    assert api_keys.verify(db, old, now=later).reason == "key_rotated_expired"
    assert api_keys.verify(db, new, now=later).reason is None


def test_a_sign_out_everywhere_ends_keys_like_ai_apps(db):
    user = make_user(db)
    _, plaintext = _key(db, user)
    user.token_version = (user.token_version or 0) + 1
    db.flush()
    assert api_keys.verify(db, plaintext).reason == "grant_version_stale"


def test_a_stopped_key_is_not_rotated_but_still_revokes(db):
    """A new secret on a grant verify() refuses could never work: the rotation is
    refused before anything changes, and Revoke still clears the row."""
    from app.services.coded_http_error import CodedHTTPException

    user = make_user(db)
    row, _ = _key(db, user)
    stored = db.get(ApiKey, row["id"])
    before = (stored.secret_hash, stored.last_four, stored.previous_secret_hash)
    user.token_version = (user.token_version or 0) + 1
    db.flush()

    with pytest.raises(CodedHTTPException) as refused:
        api_keys.rotate_key(db, user, row["id"])
    assert (refused.value.status_code, refused.value.code) == (409, "api_key_stopped")
    db.refresh(stored)
    assert (stored.secret_hash, stored.last_four, stored.previous_secret_hash) == before
    assert stored.rotated_at is None and stored.previous_valid_until is None

    revoked = api_keys.revoke_key(db, user, row["id"])
    assert revoked["status"] == "revoked"
    assert api_keys.list_keys(db, user) == []


def test_the_stopped_key_rotate_refusal_carries_a_stable_code(client, db):
    """The web app translates it by its code, never its English words."""
    user = make_user(db)
    row, _ = _key(db, user)
    user.token_version = (user.token_version or 0) + 1
    db.flush()
    refused = client.post(f"/api/api-keys/{row['id']}/rotate", headers=auth_headers(user))
    assert refused.status_code == 409
    body = refused.json()
    assert body["code"] == "api_key_stopped" and "secret" not in body
    assert body["detail"] == (
        "This key stopped working when you signed out everywhere or changed your password. Create a new key."
    )


def test_paused_key_still_verifies_and_carries_the_pause(db):
    """Refused per call by the guard (`app_paused`), never a 401."""
    user = make_user(db)
    row, plaintext = _key(db, user)
    db.get(McpOAuthGrant, row["grant_id"]).paused_at = datetime.now(timezone.utc)
    db.flush()
    check = api_keys.verify(db, plaintext)
    assert check.reason is None and check.grant_paused is True


def test_ai_apps_list_never_shows_a_key(db):
    user = make_user(db)
    _key(db, user)
    oauth = _make_grant(db, user, scopes=[SCOPE_READ])
    assert [g["id"] for g in list_grants(db, user)] == [str(oauth.id)]


def test_at_most_ten_live_keys(db):
    from fastapi import HTTPException

    user = make_user(db)
    for n in range(api_keys.MAX_LIVE_KEYS):
        _key(db, user, name=f"k{n}")
    with pytest.raises(HTTPException) as refused:
        _key(db, user, name="one too many")
    assert refused.value.status_code == 409


def test_the_key_cap_refusal_carries_a_stable_code(client, db):
    """The web app translates the refusal by its code, never its English words (F15)."""
    user = make_user(db)
    for n in range(api_keys.MAX_LIVE_KEYS):
        _key(db, user, name=f"k{n}")
    refused = client.post("/api/api-keys", json={"name": "one too many", "scopes": []}, headers=auth_headers(user))
    assert refused.status_code == 409
    body = refused.json()
    assert body["code"] == "api_key_limit"
    assert body["limit"] == api_keys.MAX_LIVE_KEYS
    assert body["detail"] == f"You already have {api_keys.MAX_LIVE_KEYS} API keys. Revoke one to create another."


def test_a_stopped_key_takes_no_slot(db):
    """After a sign-out everywhere the keys show as stopped; new ones can be made."""
    user = make_user(db)
    for n in range(api_keys.MAX_LIVE_KEYS):
        _key(db, user, name=f"k{n}")
    user.token_version = (user.token_version or 0) + 1
    db.flush()
    _key(db, user, name="after sign-out")
    status = {r["name"]: r["status"] for r in api_keys.list_keys(db, user)}
    assert list(status.values()).count("revoked") == api_keys.MAX_LIVE_KEYS
    assert status["after sign-out"] == "active"


def test_a_key_name_is_trimmed_and_blank_refused(client, db):
    user = make_user(db)
    headers = auth_headers(user)
    created = client.post("/api/api-keys", json={"name": "  Script  ", "scopes": []}, headers=headers)
    assert created.status_code == 201 and created.json()["key"]["name"] == "Script"
    blank = client.post("/api/api-keys", json={"name": "   ", "scopes": []}, headers=headers)
    assert blank.status_code == 422
    with pytest.raises(ValueError):
        api_keys.create_key(db, user, name=" \t ", scopes=[])


def test_web_routes_create_list_rotate_revoke(client, db):
    user = make_user(db)
    headers = auth_headers(user)

    created = client.post("/api/api-keys", json={"name": "Script", "scopes": [SCOPE_DATA]}, headers=headers)
    assert created.status_code == 201, created.text
    body = created.json()
    secret = body["secret"]
    assert secret.startswith("pst_") and body["key"]["scopes"] == [SCOPE_READ, SCOPE_DRAFTS, SCOPE_DATA]

    listed = client.get("/api/api-keys", headers=headers).json()
    assert [k["name"] for k in listed["keys"]] == ["Script"]
    assert secret not in str(listed)

    key_id = body["key"]["id"]
    rotated = client.post(f"/api/api-keys/{key_id}/rotate", headers=headers)
    assert rotated.status_code == 200 and rotated.json()["secret"] != secret

    revoked = client.delete(f"/api/api-keys/{key_id}", headers=headers)
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    assert client.get("/api/api-keys", headers=headers).json()["keys"] == []
    tools = [r.tool for r in db.query(McpAuditEvent).filter(McpAuditEvent.user_id == user.id)]
    assert {"api_key.create", "api_key.rotate", "grant.revoke"} <= set(tools)


def test_a_keys_permissions_are_edited_on_the_same_key(client, db):
    """A missing permission is added to the same key; no new key is needed."""
    user = make_user(db)
    row, plaintext = _key(db, user, scopes=[SCOPE_DATA])

    edited = client.patch(
        f"/api/api-keys/{row['id']}", json={"scopes": [SCOPE_PUBLISH]}, headers=auth_headers(user),
    )

    assert edited.status_code == 200, edited.text
    assert edited.json()["scopes"] == [SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH]
    # The same secret, with the new permissions, from its next call.
    assert api_keys.verify(db, plaintext).scopes == [SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH]
    tools = [r.tool for r in db.query(McpAuditEvent).filter(McpAuditEvent.user_id == user.id)]
    assert "api_key.update_scopes" in tools

    url = f"/api/api-keys/{row['id']}"
    assert client.patch(url, json={"scopes": ["nope"]}, headers=auth_headers(user)).status_code == 422
    # Never with the key itself, and never another user's key.
    assert client.patch(url, json={"scopes": []}, headers={"Authorization": f"Bearer {plaintext}"}).status_code == 401
    assert client.patch(url, json={"scopes": []}, headers=auth_headers(make_user(db))).status_code == 404


def test_a_key_cannot_manage_keys(client, db):
    user = make_user(db)
    _, plaintext = _key(db, user)
    response = client.get("/api/api-keys", headers={"Authorization": f"Bearer {plaintext}"})
    assert response.status_code == 401


def _v1_app() -> FastAPI:
    app = FastAPI()

    @app.get("/sync")
    def sync_probe(caller: ApiCaller) -> dict:
        return {"user": str(caller.user_id), "resolved": str(resolve_caller().user_id),
                "transport": caller.transport}

    @app.get("/async")
    async def async_probe(caller: ApiCaller) -> dict:
        return {"resolved": str(resolve_caller().user_id)}

    return app


async def _get(path: str, headers: dict) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(_v1_app()), base_url="http://t") as c:
        return await c.get(path, headers=headers)


async def test_require_api_key_sets_the_caller_for_the_operation(db):
    user = make_user(db)
    _, plaintext = _key(db, user)
    for path in ("/sync", "/async"):
        response = await _get(path, {"Authorization": f"Bearer {plaintext}"})
        assert response.status_code == 200, response.text
        assert response.json()["resolved"] == str(user.id)
    assert (await _get("/sync", {"Authorization": f"Bearer {plaintext}"})).json()["transport"] == "rest"


async def test_require_api_key_accepts_nothing_but_a_live_pst_key(db):
    user = make_user(db)
    row, plaintext = _key(db, user)
    grant = _make_grant(db, user, scopes=[SCOPE_READ])
    refusals = [
        {},
        auth_headers(user),  # a login session JWT
        {"Authorization": f"Bearer {_mcp_token(user, grant)}"},  # an MCP JWT
        {"Cookie": f"access_token={auth_headers(user)['Authorization'].split()[1]}"},
        {"Authorization": f"Bearer {plaintext[:-3]}abc"},
    ]
    for headers in refusals:
        response = await _get("/sync", headers)
        assert response.status_code == 401, headers
        assert response.headers["www-authenticate"] == 'Bearer realm="postory-api"'
    api_keys.revoke_key(db, user, row["id"])
    assert (await _get("/sync", {"Authorization": f"Bearer {plaintext}"})).status_code == 401


def test_a_session_signed_out_while_it_waited_makes_no_key(db):
    """A sign-out everywhere that lands between this request's sign-in check and the key's lock ends it."""
    from fastapi import HTTPException

    from app.models.user import User

    user = make_user(db, email="waited@example.com")
    db.query(User).filter(User.id == user.id).update({"token_version": (user.token_version or 0) + 1},
                                                      synchronize_session=False)
    with pytest.raises(HTTPException) as ended:
        api_keys.create_key(db, user, name="late", scopes=[SCOPE_READ])
    assert ended.value.status_code == 401
    assert db.query(ApiKey).filter_by(user_id=user.id).count() == 0
