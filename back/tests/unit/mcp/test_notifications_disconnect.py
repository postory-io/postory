"""Notification settings and disconnecting an account, on MCP and ``/api/v1``.

* ``get_me`` / ``GET /api/v1/me`` read the four Settings → Notifications switches
  (no row: the defaults, and the read makes none), whether Telegram is linked and
  the page; an unreadable block is ``null``, never a failed ``get_me``;
* ``update_notification_settings`` / ``PATCH /api/v1/me/notifications`` change
  only what is sent through ``email_preferences.apply_preference_updates`` (its
  history row says ``mcp`` or ``api``), an unchanged value is success, nothing
  sent is ``invalid_argument``, a lapsed (read-only) account may, as in the app;
* ``DELETE /api/v1/accounts/{id}`` runs the web's disconnect: with queued
  deliveries and no ``force`` it is ``409 account_has_queued_posts`` and nothing
  changes; with ``force`` the account, its delivery and its saved data go, the
  post is a draft again, the revoke is queued (and tried once when the broker
  refuses), the analytics event says ``source: api``; again, another user's or
  an unknown id is ``404 account_not_found``; a key without publish is 403;
  a revoked or lapsed account's too; ``DELETE /accounts/default`` still clears
  the default;
* no MCP tool disconnects an account; ``list_accounts`` carries ``manage_url``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastmcp.exceptions import ToolError
from sqlalchemy import text

from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.email_preference_change import EmailPreferenceChange
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.telegram_connection import TelegramConnection
from app.services import api_keys
from tests.factories import make_post, make_scheduled_post, make_threads_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

FOUR = ("setup_guidance_emails", "problem_alert_emails", "news_emails", "telegram_alerts")


@pytest.fixture(autouse=True)
def _sessions_table(db):
    """``disconnect_connection`` cleans the ADK ``sessions`` table, which google-adk makes at runtime."""
    db.execute(text(
        "CREATE TABLE IF NOT EXISTS sessions (app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
        "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, create_time TIMESTAMP NOT NULL, "
        "update_time TIMESTAMP NOT NULL, PRIMARY KEY (app_name, user_id, id))"
    ))
    db.flush()


@pytest.fixture()
def revokes(monkeypatch):
    """The revoke task's queueing, recorded; the provider is never called."""
    queued: list = []
    monkeypatch.setattr("app.tasks.connector_revoke.revoke_connection_task.apply_async",
                        lambda args: queued.append(args))
    monkeypatch.setattr("app.services.connector_revoke.revoke_connection", lambda *a, **kw: None)
    return queued


@pytest.fixture()
def events(monkeypatch):
    seen: list = []
    monkeypatch.setattr("app.services.analytics.capture", lambda **kw: seen.append(kw))
    return seen


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _lapsed(monkeypatch):
    """Every plan check refuses: a read-only account."""
    from app.services.access import SubscriptionRequired

    def refuse(_user, _now=None):
        raise SubscriptionRequired()

    monkeypatch.setattr("app.services.access.require_write_access", refuse)


def _key(db, user, scopes=None) -> dict:
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_READ

    _row, secret = api_keys.create_key(db, user, name="ci", scopes=scopes or [SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    return {"Authorization": f"Bearer {secret}"}


def _client():
    from app.main import app

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _prefs(db, user):
    db.expire_all()
    return db.query(EmailNotificationPreferences).filter(EmailNotificationPreferences.user_id == user.id).first()


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #
async def test_get_me_reads_the_defaults_and_makes_no_row(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp.tools_accounts import get_me

    # An account older than its preferences row (signup makes one now).
    user = make_user(db, email_prefs=False)
    db.commit()
    as_caller(monkeypatch, db, user)

    out = await get_me()

    block = out["notifications"]
    assert {name: block[name] for name in FOUR} == dict.fromkeys(FOUR, True)
    assert block["telegram_connected"] is False and block["settings_url"].endswith("/settings/general")
    assert _prefs(db, user) is None


async def test_get_me_answers_without_notifications_when_they_cannot_be_read(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp import notification_ops
    from app.mcp.tools_accounts import get_me

    user = make_user(db)
    db.commit()
    as_caller(monkeypatch, db, user)

    def broken(*_a):
        raise RuntimeError("db down")

    monkeypatch.setattr(notification_ops, "block", broken)
    out = await get_me()

    assert out["notifications"] is None and out["user_id"] == str(user.id) and out["timezone"]


async def test_the_tool_changes_only_what_is_sent_and_keeps_the_history(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp.tools_notifications import update_notification_settings

    user = make_user(db)
    db.add(TelegramConnection(user_id=user.id, chat_id=1, tg_user_id=1, is_active=True))
    db.commit()
    as_caller(monkeypatch, db, user)

    out = await update_notification_settings(problem_alert_emails=False)

    assert out["changed"] == ["problem_alert_emails"] and out["problem_alert_emails"] is False
    assert out["news_emails"] is True and out["telegram_connected"] is True
    prefs = _prefs(db, user)
    assert prefs.product_alerts_enabled is False and prefs.news_enabled is True and prefs.digest_enabled is True
    rows = db.query(EmailPreferenceChange).filter(EmailPreferenceChange.user_id == user.id).all()
    assert [(r.preference, r.new_enabled, r.source) for r in rows] == [("product_alerts_enabled", False, "mcp")]

    again = await update_notification_settings(problem_alert_emails=False, telegram_alerts=True)
    assert again["changed"] == [] and again["problem_alert_emails"] is False

    with pytest.raises(ToolError) as nothing:
        await update_notification_settings()
    assert _error(nothing)["code"] == "invalid_argument"


async def test_a_change_by_postorys_own_chat_is_recorded_as_chat(db, fake_redis):  # noqa: F811
    """run_op's caller for the Home chat, never an AI app's ``mcp``."""
    from app.agents.tools.account_data import chat_caller, run_op, studio_caller
    from app.services.posts.provenance import is_agent_write

    user = make_user(db)
    db.commit()
    state = {"_user_id": str(user.id)}

    out = await run_op("update_notification_settings", chat_caller(state), news_emails=False)

    assert out["changed"] == ["news_emails"]
    db.expire_all()
    rows = db.query(EmailPreferenceChange).filter(EmailPreferenceChange.user_id == user.id).all()
    assert [(r.preference, r.source) for r in rows] == [("news_enabled", "chat")]
    for caller in (chat_caller(state), studio_caller(state, refresh=True)):
        assert caller.created_via == "chat" and not is_agent_write(caller.created_via)


async def test_a_lapsed_account_may_change_its_notifications_but_not_write_elsewhere(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp.gates import require_writer
    from app.mcp.tools_notifications import update_notification_settings

    user = make_user(db)
    db.commit()
    as_caller(monkeypatch, db, user)
    from app.mcp.auth import resolve_caller

    caller = resolve_caller()
    _lapsed(monkeypatch)

    out = await update_notification_settings(news_emails=False)

    assert out["changed"] == ["news_emails"]
    from app.mcp.errors import Denied

    with pytest.raises(Denied) as refused:
        require_writer(db, caller)
    assert refused.value.code == "subscription_required"


async def test_rest_reads_and_patches_notifications(db, fake_redis):  # noqa: F811
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ

    user = make_user(db)
    db.commit()
    headers = _key(db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS])

    async with _client() as client:
        me = await client.get("/api/v1/me", headers=headers)
        patched = await client.patch("/api/v1/me/notifications", headers=headers,
                                     json={"setup_guidance_emails": False, "telegram_alerts": False})
        empty = await client.patch("/api/v1/me/notifications", headers=headers, json={})
        unknown = await client.patch("/api/v1/me/notifications", headers=headers, json={"digest_emails": False})

    assert me.status_code == 200 and me.json()["notifications"]["problem_alert_emails"] is True
    assert patched.status_code == 200, patched.text
    assert patched.json()["changed"] == ["setup_guidance_emails", "telegram_alerts"]
    assert empty.status_code == 422 and empty.json()["code"] == "invalid_argument"
    assert unknown.status_code == 422
    prefs = _prefs(db, user)
    assert prefs.onboarding_enabled is False and prefs.telegram_enabled is False
    sources = {r.source for r in db.query(EmailPreferenceChange).filter(EmailPreferenceChange.user_id == user.id)}
    assert sources == {"api"}


# --------------------------------------------------------------------------- #
# Disconnect (REST only)
# --------------------------------------------------------------------------- #
def _queued(db, user, conn):
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id,
                     event_date=datetime.now(timezone.utc) - timedelta(days=30))
    due = datetime.now(timezone.utc) + timedelta(days=3)
    row = make_scheduled_post(db, user, post, conn, scheduled_at=due, status="pending")
    db.commit()
    return post, row


async def test_disconnect_refuses_queued_deliveries_then_forces_them_away(db, fake_redis, revokes, events):  # noqa: F811
    user = make_user(db)
    conn = make_threads_connection(db, user, platform_username="maker")
    post, row = _queued(db, user, conn)
    conn_id, row_id = conn.id, row.id
    headers = _key(db, user)

    async with _client() as client:
        refused = await client.delete(f"/api/v1/accounts/{conn_id}", headers=headers)
        db.expire_all()
        assert db.get(SocialConnection, conn_id) is not None and db.get(ScheduledPost, row_id) is not None
        done = await client.delete(f"/api/v1/accounts/{conn_id}?force=true", headers=headers)
        again = await client.delete(f"/api/v1/accounts/{conn_id}?force=true", headers=headers)

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == "account_has_queued_posts" and body["queued_deliveries"] == 1
    assert done.status_code == 200, done.text
    assert done.json() == {
        **{k: v for k, v in done.json().items() if k == "acting_as"},
        "disconnected": True, "connection_id": str(conn_id), "platform": "threads", "handle": "maker",
        "cancelled_deliveries": 1,
    }
    db.expire_all()
    assert db.get(SocialConnection, conn_id) is None and db.get(ScheduledPost, row_id) is None
    assert db.get(Post, post.id).status == "draft"
    assert len(revokes) == 1
    assert [e["properties"] for e in events if e["event"] == "social_account_disconnected"] == [
        {"platform": "threads", "connection_id": str(conn_id), "source": "api"}]
    assert again.status_code == 404 and again.json()["code"] == "account_not_found"


async def test_disconnect_of_another_users_or_an_unknown_id_is_not_found(db, fake_redis, revokes):  # noqa: F811
    import uuid

    user, other = make_user(db), make_user(db)
    theirs = make_x_connection(db, other)
    db.commit()
    headers = _key(db, user)

    async with _client() as client:
        foreign = await client.delete(f"/api/v1/accounts/{theirs.id}", headers=headers)
        unknown = await client.delete(f"/api/v1/accounts/{uuid.uuid4()}", headers=headers)

    assert foreign.status_code == 404 and foreign.json()["code"] == "account_not_found"
    assert unknown.status_code == 404 and unknown.json()["code"] == "account_not_found"
    db.expire_all()
    assert db.get(SocialConnection, theirs.id) is not None and not revokes


async def test_disconnect_needs_publish_and_default_still_wins(db, fake_redis, revokes):  # noqa: F811
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ
    from app.models.user import User

    user = make_user(db)
    conn = make_x_connection(db, user)
    user.mcp_default_connection_id = conn.id
    db.commit()
    drafts_only = _key(db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS])

    async with _client() as client:
        scoped = await client.delete(f"/api/v1/accounts/{conn.id}", headers=drafts_only)
        cleared = await client.delete("/api/v1/accounts/default", headers=drafts_only)

    assert scoped.status_code == 403 and scoped.json()["code"] == "scope_required"
    assert cleared.status_code == 200 and cleared.json()["default_account"] is None
    db.expire_all()
    assert db.get(SocialConnection, conn.id) is not None
    assert db.get(User, user.id).mcp_default_connection_id is None


async def test_a_revoked_account_of_a_lapsed_user_is_disconnected(db, monkeypatch, fake_redis, revokes):  # noqa: F811
    user = make_user(db)
    conn_id = make_x_connection(db, user, token_status="revoked").id
    db.commit()
    headers = _key(db, user)
    _lapsed(monkeypatch)

    async with _client() as client:
        done = await client.delete(f"/api/v1/accounts/{conn_id}", headers=headers)

    assert done.status_code == 200, done.text
    assert done.json()["cancelled_deliveries"] == 0
    db.expire_all()
    assert db.get(SocialConnection, conn_id) is None


async def test_a_refused_broker_still_revokes_once(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp import account_disconnect_ops
    from app.mcp.auth import resolve_caller

    tried: list = []

    def refuse(args):
        raise ConnectionError("broker down")

    monkeypatch.setattr("app.tasks.connector_revoke.revoke_connection_task.apply_async", refuse)
    monkeypatch.setattr("app.services.connector_revoke.revoke_connection", lambda target: tried.append(target))
    user = make_user(db)
    conn = make_x_connection(db, user)
    db.commit()
    as_caller(monkeypatch, db, user)
    caller = resolve_caller()

    out = await account_disconnect_ops.disconnect(caller, conn.id, False)

    assert out["disconnected"] is True and len(tried) == 1


# --------------------------------------------------------------------------- #
# MCP gives the link
# --------------------------------------------------------------------------- #
async def test_no_mcp_tool_disconnects_and_list_accounts_gives_the_page(db, monkeypatch, fake_redis):  # noqa: F811
    from app.api.v1_invoke import API_OPERATIONS
    from app.mcp.registry import TOOL_MANIFEST
    from app.mcp.tools_accounts import list_accounts
    from tests.unit.api_v1.test_mcp_rest_parity import NOT_IN_CHAT, REST_ONLY, V1

    # Bars disconnecting a social channel through MCP. A tool connector (the user's
    # Notion, …) is no channel; its disconnect is an MCP tool on purpose.
    assert not [name for name in TOOL_MANIFEST if "disconnect" in name and not name.endswith("_tool_connector")]
    assert "disconnect_account" in API_OPERATIONS and "disconnect_account" not in TOOL_MANIFEST
    route = f"DELETE {V1}/accounts/{{connection_id}}"
    assert route in REST_ONLY and route in NOT_IN_CHAT  # Never MCP, never the agent

    user = make_user(db)
    make_x_connection(db, user)
    db.commit()
    as_caller(monkeypatch, db, user)
    out = await list_accounts()
    assert out["manage_url"].endswith("/settings/channels")
