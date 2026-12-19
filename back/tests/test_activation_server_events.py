"""The server tracking gaps, proven on the capture call.

Dev sends no product analytics events, so each test spies on the capture function
and asserts event name, properties and "capture throwing changes nothing".
"""

from __future__ import annotations

import uuid

from app.config import settings
from tests.factories import make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._caller import as_caller

PW = "Str0ng-Passw0rd!"


def _spy(monkeypatch, dotted: str, *, raises: bool = False) -> list[dict]:
    calls: list[dict] = []

    def _capture(**kw):
        calls.append(kw)
        if raises:
            raise RuntimeError("analytics down")

    monkeypatch.setattr(dotted, _capture)
    return calls


# --- (2) MCP post_created ---------------------------------------------------
async def test_mcp_create_draft_emits_post_created_once(db, fake_redis, monkeypatch):
    from app.mcp.tools_drafts import create_draft

    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    calls = _spy(monkeypatch, "app.services.posts.created_event.analytics_capture")
    key = str(uuid.uuid4())

    first = (await create_draft(parts=[{"text": "hello"}], idempotency_key=key))["draft"]
    assert len(calls) == 1
    assert calls[0]["event"] == "post_created"
    props = calls[0]["properties"]
    assert props["source"] == "mcp" and props["created_via"] == "mcp"
    assert props["post_id"] == uuid.UUID(first["id"])
    assert props["char_count"] == 5 and props["platform"] == "x"

    # A replayed create fires nothing.
    await create_draft(parts=[{"text": "hello"}], idempotency_key=key)
    assert len(calls) == 1


async def test_mcp_create_survives_a_capture_failure(db, fake_redis, monkeypatch):
    from app.mcp.tools_drafts import create_draft

    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    _spy(monkeypatch, "app.services.posts.created_event.analytics_capture", raises=True)
    out = await create_draft(parts=[{"text": "hello"}])
    assert out["draft"]["id"]


# --- (3) email signup submit ------------------------------------------------
def test_register_emits_signup_submitted(client, db, monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)

    async def _noop(*a, **kw):
        return None

    monkeypatch.setattr("app.services.auth.send_verification_email", _noop)
    calls = _spy(monkeypatch, "app.api.routes.auth.analytics_capture")
    email = f"t023-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post(
        "/api/auth/register", json={"email": email, "password": PW, "source": "blog"}
    )
    assert r.status_code == 201, r.text
    assert len(calls) == 1
    assert calls[0]["event"] == "signup_submitted"
    assert str(calls[0]["distinct_id"]) == r.json()["id"]
    assert calls[0]["properties"] == {
        "method": "email",
        "signup_source": "blog",
        "source": "server",
    }


def test_register_survives_a_capture_failure(client, db, monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)

    async def _noop(*a, **kw):
        return None

    monkeypatch.setattr("app.services.auth.send_verification_email", _noop)
    _spy(monkeypatch, "app.api.routes.auth.analytics_capture", raises=True)
    r = client.post(
        "/api/auth/register",
        json={"email": f"t023-{uuid.uuid4().hex[:8]}@example.com", "password": PW},
    )
    assert r.status_code == 201
