"""The ``@mcp_tool`` wrapper, driven end to end.

``test_tool_manifest.py`` proves every tool HAS a spec. This file proves the
spec is enforced: the manifest could be perfect while the decorator forgot to
check a scope, charge a bucket or write a row, and nothing else in the suite
calls the wrapper — the tool tests call the services underneath it.

Four things run for real here (only the caller is faked):

1. **scope denial** comes from the GRANT's scopes on the caller, and it refuses
   before the tool body — a tool that ran and then failed authorisation would
   already have done the thing;
2. **the rate limit** refuses with the real Redis counters (fakeredis) and the
   real caps from ``config``;
3. **an audit row is written on every outcome** — ok, denied, rate_limited —
   because the denials are the interesting half of that trail;
4. **``last_used_at`` is throttled**: a chatty agent must not turn every call
   into a write, and a stale value must still be refreshed.

The temporary tool is registered through the real decorator and popped from
``TOOL_MANIFEST`` afterwards — leaving it there would red
``test_tool_manifest.py`` (the server exposes the manifest, and this tool is
not on the server).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AccessToken

from app.config import settings
from app.mcp import auth as auth_mod
from app.mcp import grant_store
from app.mcp.auth import USAGE_TOUCH_INTERVAL
from app.mcp.oauth_provider import MCP_SCOPES
from app.mcp.ratelimit import RateClass
from app.mcp.registry import (
    SCOPE_DRAFTS,
    SCOPE_READ,
    TOOL_MANIFEST,
    ToolClass,
    mcp_tool,
)
from app.models.mcp_oauth import McpAuditEvent, McpOAuthClient, McpOAuthGrant
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

TOOL_NAME = "registry_probe_tool"


@pytest.fixture()
def probe():
    """A real registered tool whose body records that it ran."""
    calls: list[dict] = []

    @mcp_tool(scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, name=TOOL_NAME)
    async def _probe(post_id: str = "", note: str = "") -> dict:
        calls.append({"post_id": post_id, "note": note})
        return {"ok": True}

    try:
        yield _probe, calls
    finally:
        TOOL_MANIFEST.pop(TOOL_NAME, None)


@pytest.fixture()
def connected(db):
    """A user with a live grant for a registered client."""
    user = make_user(db)
    client_id = f"client-{uuid.uuid4().hex[:8]}"
    db.add(
        McpOAuthClient(
            client_id=client_id,
            client_data={"client_id": client_id, "client_name": "Probe client"},
        )
    )
    db.flush()
    grant_id = grant_store.create_grant(
        user.id, client_id, list(MCP_SCOPES), user.token_version or 0
    )
    db.flush()
    return user, client_id, grant_id


def _as_caller(monkeypatch, user, client_id, grant_id, *, scopes, last_used_ts=None):
    """Fake only the SDK's token context — everything downstream is real."""
    token = AccessToken(
        token="probe",
        client_id=client_id,
        scopes=list(scopes),
        expires_at=None,
        claims={
            "user_id": str(user.id),
            "is_admin": False,
            "grant_id": str(grant_id),
            "client_id": client_id,
            "scopes": list(scopes),
            "grant_last_used_ts": last_used_ts,
        },
    )
    monkeypatch.setattr(auth_mod, "get_access_token", lambda: token)


def _rows(db, *, status: str | None = None) -> list[McpAuditEvent]:
    query = db.query(McpAuditEvent).filter(McpAuditEvent.tool == TOOL_NAME)
    if status is not None:
        query = query.filter(McpAuditEvent.status == status)
    return query.all()


# --------------------------------------------------------------------------- #
# The happy path: it runs, it is audited, the summary carries no content
# --------------------------------------------------------------------------- #
async def test_call_runs_and_is_audited_without_content(
    db, fake_redis, monkeypatch, probe, connected
):
    tool, calls = probe
    user, client_id, grant_id = connected
    _as_caller(monkeypatch, user, client_id, grant_id, scopes=MCP_SCOPES)

    post_id = str(uuid.uuid4())
    # A subset, not an equality: every result carries `acting_as` now
    # (`mcp/identity.py`), and this test is about the audit row.
    assert (await tool(post_id=post_id, note="secret draft text"))["ok"] is True
    assert calls == [{"post_id": post_id, "note": "secret draft text"}]

    (row,) = _rows(db)
    assert (row.status, row.tool_class, row.error_code) == ("ok", "WRITE", None)
    assert (row.user_id, row.grant_id, row.client_id) == (user.id, grant_id, client_id)
    assert row.latency_ms is not None
    # The id is the audit's point; the prose is never in it, at any key.
    assert row.args_summary == {"post_id": post_id, "note_len": len("secret draft text")}


# --------------------------------------------------------------------------- #
# Scope denial
# --------------------------------------------------------------------------- #
async def test_missing_scope_refuses_before_the_body_runs(
    db, fake_redis, monkeypatch, probe, connected
):
    tool, calls = probe
    user, client_id, grant_id = connected
    # The grant row still has all three; the caller's effective set is what the
    # verifier put on the call, and it is what must decide.
    _as_caller(monkeypatch, user, client_id, grant_id, scopes=[SCOPE_READ])

    with pytest.raises(ToolError) as raised:
        await tool(post_id=str(uuid.uuid4()))

    assert "scope_required" in str(raised.value)
    assert SCOPE_DRAFTS in str(raised.value)
    assert calls == []  # nothing happened, which is the point of denying first
    (row,) = _rows(db)
    assert (row.status, row.error_code) == ("denied", "scope_required")


# --------------------------------------------------------------------------- #
# Rate limit
# --------------------------------------------------------------------------- #
async def test_second_call_over_the_cap_is_refused_and_recorded(
    db, fake_redis, monkeypatch, probe, connected
):
    tool, calls = probe
    user, client_id, grant_id = connected
    _as_caller(monkeypatch, user, client_id, grant_id, scopes=MCP_SCOPES)
    monkeypatch.setattr(settings, "mcp_write_per_minute", 1)

    await tool(post_id=str(uuid.uuid4()))
    with pytest.raises(ToolError) as raised:
        await tool(post_id=str(uuid.uuid4()))

    assert "rate_limited" in str(raised.value)
    assert len(calls) == 1  # the refused call never reached the body
    assert len(_rows(db, status="ok")) == 1
    (limited,) = _rows(db, status="rate_limited")
    assert limited.error_code == "rate_limited"


async def test_a_none_rate_class_charges_nothing(
    db, fake_redis, monkeypatch, connected
):
    """Publish tools charge their bucket themselves, at dispatch.

    ``RateClass.NONE`` is how the wrapper is told not to double-charge, so it
    has to be genuinely inert: with the WRITE cap at one call a minute, a tool
    that charged would be refused the second time.
    """
    user, client_id, grant_id = connected
    _as_caller(monkeypatch, user, client_id, grant_id, scopes=MCP_SCOPES)
    monkeypatch.setattr(settings, "mcp_write_per_minute", 1)

    @mcp_tool(
        scope=SCOPE_DRAFTS,
        tool_class=ToolClass.WRITE,
        rate_class=RateClass.NONE,
        name="registry_probe_uncharged",
    )
    async def _uncharged() -> dict:
        return {"ok": True}

    try:
        # Subsets: the wrapper stamps `acting_as` onto every result.
        assert (await _uncharged())["ok"] is True
        assert (await _uncharged())["ok"] is True
    finally:
        TOOL_MANIFEST.pop("registry_probe_uncharged", None)


# --------------------------------------------------------------------------- #
# last_used_at / last_used_tool — throttled
# --------------------------------------------------------------------------- #
async def test_usage_is_written_when_stale_and_skipped_when_fresh(
    db, fake_redis, monkeypatch, probe, connected
):
    tool, _ = probe
    user, client_id, grant_id = connected
    _as_caller(monkeypatch, user, client_id, grant_id, scopes=MCP_SCOPES)

    # Never used: the first call records the grant AND the client.
    await tool(post_id=str(uuid.uuid4()))
    grant = db.get(McpOAuthGrant, grant_id)
    db.refresh(grant)
    assert grant.last_used_tool == TOOL_NAME
    first_seen = grant.last_used_at
    assert first_seen is not None
    assert db.get(McpOAuthClient, client_id).last_used_at is not None

    # A chatty agent: the value the verifier carried is fresh, so nothing is
    # written again — the throttle, not the clock, is what decides.
    _as_caller(
        monkeypatch,
        user,
        client_id,
        grant_id,
        scopes=MCP_SCOPES,
        last_used_ts=datetime.now(timezone.utc).timestamp(),
    )
    await tool(post_id=str(uuid.uuid4()))
    db.refresh(grant)
    assert grant.last_used_at == first_seen

    # Older than the interval: written again.
    stale = datetime.now(timezone.utc) - USAGE_TOUCH_INTERVAL - timedelta(minutes=1)
    _as_caller(
        monkeypatch,
        user,
        client_id,
        grant_id,
        scopes=MCP_SCOPES,
        last_used_ts=stale.timestamp(),
    )
    await tool(post_id=str(uuid.uuid4()))
    db.refresh(grant)
    assert grant.last_used_at > first_seen
