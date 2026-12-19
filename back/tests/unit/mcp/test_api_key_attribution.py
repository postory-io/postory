"""API keys are grants, not connected AI apps.

A ``pst_`` key is an ``McpOAuthGrant`` of kind ``api_key`` with no client
registration. Where a surface means "an AI app" it reads ``kind == "oauth"``
only; where it shows activity, a key is named "API key · <name>", never an
anonymous AI app.
"""

from __future__ import annotations

import pytest

from app.models.api_key import ApiKey
from app.models.mcp_oauth import McpAuditEvent, McpOAuthClient, McpOAuthGrant
from app.services import api_keys
from app.services.mcp_client_names import client_name_for_grant, key_label
from tests.factories import auth_headers, make_user

pytestmark = pytest.mark.db


def _key_grant(db, user, *, name="n8n") -> McpOAuthGrant:
    row, _ = api_keys.create_key(db, user, name=name, scopes=[])
    return db.get(McpOAuthGrant, db.get(ApiKey, row["id"]).grant_id)


def _app_grant(db, user, name="Claude") -> McpOAuthGrant:
    client_id = f"app-{name.lower()}-{user.id.hex[:6]}"
    db.add(McpOAuthClient(client_id=client_id, client_data={"client_name": name}))
    grant = McpOAuthGrant(user_id=user.id, client_id=client_id, scopes=["postory:read"], token_version=0)
    db.add(grant)
    db.flush()
    return grant


def test_key_label():
    assert key_label("api_key", "n8n") == "API key · n8n"
    assert key_label("api_key", " laptop ") == "API key · laptop"
    assert key_label("unknown", "laptop") is None
    assert key_label("api_key", "") == "API key"
    assert key_label("oauth", "Claude") is None


def test_a_key_grant_is_named_by_its_kind_and_name(db):
    user = make_user(db)
    assert client_name_for_grant(db, _key_grant(db, user).id) == "API key · n8n"
    assert client_name_for_grant(db, _app_grant(db, user).id) == "Claude"


def test_activity_names_a_key_call(client, db):
    user = make_user(db)
    key = _key_grant(db, user)
    laptop = _key_grant(db, user, name="laptop")
    for grant in (key, laptop):
        db.add(McpAuditEvent(
            user_id=user.id, grant_id=grant.id, client_id=grant.client_id, tool="list_posts",
            tool_class="READ", transport="rest", status="ok",
        ))
    db.flush()
    body = client.get("/api/mcp/grants/activity", headers=auth_headers(user)).json()
    names = {row["client_id"]: row["client_name"] for row in body["events"]}
    assert names == {key.client_id: "API key · n8n", laptop.client_id: "API key · laptop"}
    apps = {app["client_id"]: (app["client_name"], app["connected"]) for app in body["apps"]}
    assert apps[key.client_id] == ("API key · n8n", True)


# --------------------------------------------------------------------------- #
# one resolver, structured kind + label, keys never an AI app
# --------------------------------------------------------------------------- #

from datetime import datetime, timezone  # noqa: E402

from app.config import settings  # noqa: E402
from app.mcp import grant_store, telemetry  # noqa: E402
from app.mcp.connection_state import credential_states  # noqa: E402
from app.models.notification import Notification  # noqa: E402
from app.services.mcp_client_names import ClientIdentity, client_identity_for_grant  # noqa: E402
from app.services.posts.serialize import post_to_response  # noqa: E402
from app.services.publish import notify  # noqa: E402
from tests.factories.posts import make_post  # noqa: E402


def test_a_grant_resolves_to_its_kind_and_bare_label(db):
    user = make_user(db)
    assert client_identity_for_grant(db, _key_grant(db, user).id) == ClientIdentity("api_key", "n8n")
    laptop = client_identity_for_grant(db, _key_grant(db, user, name="laptop").id)
    assert laptop == ClientIdentity("api_key", "laptop") and laptop.name == "API key · laptop"
    assert client_identity_for_grant(db, _app_grant(db, user).id) == ClientIdentity("ai_app", "Claude")


def test_notify_resolves_a_key_through_the_shared_resolver(db):
    user = make_user(db)
    assert notify.client_name_for_grant(db, _key_grant(db, user).id) == "API key · n8n"
    assert notify.client_name_for_grant(db, _app_grant(db, user).id) == "Claude"
    assert notify.client_name_for_grant(db, None) is None


def test_a_key_made_post_carries_kind_and_label(db):
    user = make_user(db)
    post = make_post(db, user, created_via="mcp", mcp_grant_id=_key_grant(db, user).id)
    body = post_to_response(post).model_dump()
    assert (body["mcp_client_kind"], body["mcp_client_label"]) == ("api_key", "n8n")
    assert "mcp_client_name" not in body


def test_activity_carries_kind_and_label(client, db):
    user = make_user(db)
    key, app = _key_grant(db, user), _app_grant(db, user)
    for grant in (key, app):
        db.add(McpAuditEvent(
            user_id=user.id, grant_id=grant.id, client_id=grant.client_id, tool="list_posts",
            tool_class="READ", transport="mcp", status="ok",
        ))
    db.flush()
    body = client.get("/api/mcp/grants/activity", headers=auth_headers(user)).json()
    rows = {r["client_id"]: (r["client_kind"], r["client_label"]) for r in body["events"]}
    assert rows == {key.client_id: ("api_key", "n8n"), app.client_id: ("ai_app", "Claude")}
    apps = {a["client_id"]: (a["client_kind"], a["client_label"]) for a in body["apps"]}
    assert apps[key.client_id] == ("api_key", "n8n")


def test_a_key_publish_notification_names_the_key(db, monkeypatch):
    from app.tasks import mcp_emails

    monkeypatch.setattr(mcp_emails.send_first_agent_publish_email, "delay", lambda *a, **k: None)
    user = make_user(db)
    key = _key_grant(db, user)
    post = make_post(db, user)
    notify.notify_mcp_publish(
        db, user_id=user.id, post_id=post.id, dedup_key=f"k-{post.id}", grant_id=key.id,
        handle="alice", permalink=None,
    )
    row = db.query(Notification).filter_by(user_id=user.id, type=notify.TYPE_PUBLISHED).one()
    assert row.title == "Published to @alice with an API key"
    assert row.body == "API key · n8n published this post through Postory."
    assert (row.data["client_kind"], row.data["client_label"]) == ("api_key", "n8n")
    params = row.data["i18n"]["params"]
    assert (params["client_kind"], params["client_label"]) == ("api_key", "n8n")


def test_mcp_connected_counts_ai_apps_only(db, monkeypatch):
    monkeypatch.setattr(telemetry, "enabled", lambda: True)
    user = make_user(db)
    _key_grant(db, user)
    assert grant_store.still_connected(db, user.id) is False
    _app_grant(db, user)
    assert grant_store.still_connected(db, user.id) is True


def test_a_key_grant_reads_its_own_state(db):
    user = make_user(db)
    active, paused, revoked = (_key_grant(db, user, name=n) for n in ("a", "p", "r"))
    paused.paused_at = datetime.now(timezone.utc)
    revoked.revoked_at = datetime.now(timezone.utc)
    db.flush()
    states = credential_states(db, [active, paused, revoked])
    assert (states[active.id], states[paused.id], states[revoked.id]) == ("active", "paused", "revoked")
    user.token_version = (user.token_version or 0) + 1  # sign out everywhere
    db.flush()
    assert credential_states(db, [active])[active.id] == "signed_out"


