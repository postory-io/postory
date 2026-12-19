"""Settings → AI apps: pause ONE app (``PATCH /api/mcp/grants/{id}/pause``).

Before this, a user who wanted one AI app to stop had two options and both were
wrong: pause AI access, which stops every app, or disconnect, which throws the
app's setup away and needs a fresh OAuth consent to undo. What is pinned here is
that the third option is genuinely in between:

- **it really stops that app** — the next tool call is refused with
  ``app_paused``, reads included, and the refusal is audited like its sibling;
- **it stops nothing else** — the user's other connected app keeps working
  through the same pause, which is the whole point of the feature;
- **it is not a revoke** — the grant, its scopes and its token all survive, so
  resuming makes the SAME token work again with nothing reconnected;
- **the account-wide pause still wins.** Paused both ways, the answer stays
  ``access_paused``: that is the switch the user flipped and the one they have
  to flip back, and an agent told to look at the per-app control would send them
  to the wrong place.

The tool calls go through ``verify_postory_token`` rather than a hand-built
caller on purpose: the per-request snapshot is where the new column is read, so
a test that set the claim itself would prove the wrapper and not the read.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import auth as auth_mod
from app.mcp.auth import verify_postory_token
from app.mcp.oauth_provider import MCP_SCOPES
from app.models.mcp_oauth import McpAuditEvent, McpOAuthGrant
from app.services import mcp_grant_pause
from app.services import mcp_grants
from tests.factories import auth_headers, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import connect_client
from tests.unit.mcp.test_mcp_auth import _mcp_token

pytestmark = pytest.mark.db


def _app(db, user, *, name="Claude Desktop"):
    """A connected app: its DCR row, its live grant, and a usable token.

    The grant is fetched by the id ``connect_client`` returns, never by ordering
    on ``created_at`` — two grants made in one transaction carry the identical
    ``now()`` and the order would be arbitrary.
    """
    _, grant_id, _ = connect_client(db, user, client_name=name)
    grant = db.get(McpOAuthGrant, grant_id)
    return grant, _mcp_token(user, grant, extra={"scp": " ".join(MCP_SCOPES)})


async def _read_as(monkeypatch, token):
    """One MCP request: verify the token against the live rows, then read."""
    from app.mcp.tools_drafts import list_drafts

    access = await verify_postory_token(token)
    assert access is not None, "a pause must never disconnect the app"
    monkeypatch.setattr(auth_mod, "get_access_token", lambda: access)
    return await list_drafts()


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _audit(db, tool: str) -> list[McpAuditEvent]:
    return db.query(McpAuditEvent).filter(McpAuditEvent.tool == tool).all()


@pytest.fixture()
def events(monkeypatch):
    """Every lifecycle event emitted from here on, as ``(name, properties)``.

    Patched at ``telemetry_lifecycle.emit_event`` rather than at the helper, so
    what is pinned is the event NAME and the properties that reach product analytics —
    a test that stubbed the helper would only prove the call site.
    """
    from app.mcp import telemetry_lifecycle

    seen: list[tuple[str, dict]] = []

    def _record(*, event, distinct_id, properties, **_kw):
        seen.append((event, properties))

    monkeypatch.setattr(telemetry_lifecycle, "emit_event", _record)
    return seen


# --------------------------------------------------------------------------- #
# What a paused app can and cannot do
# --------------------------------------------------------------------------- #
async def test_a_paused_app_is_refused_and_its_sibling_keeps_working(
    db, user, fake_redis, monkeypatch
):
    paused_grant, paused_token = _app(db, user, name="Claude Desktop")
    _, other_token = _app(db, user, name="ChatGPT")
    assert "items" in await _read_as(monkeypatch, paused_token)

    mcp_grant_pause.set_grant_paused(db, user, paused_grant.id, True)

    with pytest.raises(ToolError) as raised:
        await _read_as(monkeypatch, paused_token)
    assert _error(raised)["code"] == "app_paused"
    assert "paused this AI app" in _error(raised)["message"]
    # The user paused one app, not their account: the other one is untouched.
    assert "items" in await _read_as(monkeypatch, other_token)


async def test_resuming_restores_the_same_token_with_no_reconnect(
    db, user, fake_redis, monkeypatch
):
    grant, token = _app(db, user)
    scopes_before = list(grant.scopes or [])

    mcp_grant_pause.set_grant_paused(db, user, grant.id, True)
    with pytest.raises(ToolError):
        await _read_as(monkeypatch, token)

    mcp_grant_pause.set_grant_paused(db, user, grant.id, False)
    # The SAME token, never re-minted — nothing about a pause invalidates the
    # OAuth chain, so there is no consent page between these two lines.
    assert "items" in await _read_as(monkeypatch, token)

    db.expire_all()
    stored = db.get(McpOAuthGrant, grant.id)
    assert (stored.revoked_at, stored.paused_at) == (None, None)
    assert list(stored.scopes or []) == scopes_before

    statuses = [
        (row.status, row.error_code)
        for row in db.query(McpAuditEvent)
        .filter(McpAuditEvent.tool == "list_drafts")
        .order_by(McpAuditEvent.id)
    ]
    assert statuses == [("denied", "app_paused"), ("ok", None)]


async def test_the_account_wide_pause_wins_over_the_per_app_one(
    db, user, fake_redis, monkeypatch
):
    grant, token = _app(db, user)
    mcp_grant_pause.set_grant_paused(db, user, grant.id, True)
    mcp_grants.set_access_paused(db, user, True)

    with pytest.raises(ToolError) as raised:
        await _read_as(monkeypatch, token)

    # Both are on; the account-wide switch is the one the user has to turn off.
    assert _error(raised)["code"] == "access_paused"


# --------------------------------------------------------------------------- #
# The route
# --------------------------------------------------------------------------- #
def test_pause_and_resume_round_trip_through_the_route(client, db, user):
    grant, _ = _app(db, user)
    headers = auth_headers(user)

    paused = client.patch(
        f"/api/mcp/grants/{grant.id}/pause", headers=headers, json={"paused": True}
    )
    assert paused.status_code == 200
    assert paused.json()["paused_at"] is not None
    # Paused is not revoked: the card must still render it as a live connection.
    assert paused.json()["status"] == "active"
    assert paused.json()["scopes"] == list(grant.scopes or [])

    listed = client.get("/api/mcp/grants", headers=headers).json()["grants"]
    assert [row["paused_at"] is not None for row in listed] == [True]

    resumed = client.patch(
        f"/api/mcp/grants/{grant.id}/pause", headers=headers, json={"paused": False}
    )
    assert resumed.status_code == 200
    assert resumed.json()["paused_at"] is None
    assert client.get("/api/mcp/grants", headers=headers).json()["grants"][0][
        "paused_at"
    ] is None

    # The Activity tab is where the user sees this happened, so both halves are
    # recorded there, named like the security actions beside them.
    assert len(_audit(db, "grant.pause")) == 1
    assert len(_audit(db, "grant.resume")) == 1


def test_pause_is_committed_not_just_flushed(raw_client, db, user):
    from app.database import SessionLocal

    grant, _ = _app(db, user)

    response = raw_client.patch(
        f"/api/mcp/grants/{grant.id}/pause",
        headers=auth_headers(user),
        json={"paused": True},
    )

    assert response.status_code == 200
    session = SessionLocal()
    try:
        assert session.get(McpOAuthGrant, grant.id).paused_at is not None
    finally:
        session.close()


def test_another_users_grant_is_a_404_and_is_not_touched(client, db, user):
    other = make_user(db)
    grant, _ = _app(db, other)

    response = client.patch(
        f"/api/mcp/grants/{grant.id}/pause",
        headers=auth_headers(user),
        json={"paused": True},
    )

    assert response.status_code == 404
    db.expire_all()
    assert db.get(McpOAuthGrant, grant.id).paused_at is None
    assert _audit(db, "grant.pause") == []


def test_a_revoked_grant_cannot_be_paused(client, db, user):
    grant, _ = _app(db, user)
    grant.revoked_at = datetime.now(timezone.utc)
    db.flush()

    response = client.patch(
        f"/api/mcp/grants/{grant.id}/pause",
        headers=auth_headers(user),
        json={"paused": True},
    )

    # The same 404 a stranger's grant gets: there is nothing left to pause, and
    # the two answers have to stay indistinguishable anyway.
    assert response.status_code == 404
    db.expire_all()
    assert db.get(McpOAuthGrant, grant.id).paused_at is None


# --------------------------------------------------------------------------- #
# Idempotence, and the analytics funnel
# --------------------------------------------------------------------------- #
def test_re_pausing_keeps_the_date_the_user_actually_paused_the_app(db, user):
    """The card renders ``paused_at`` as "stopped since". A second PATCH — a
    double click, a retry, a card re-rendered from a stale row — must not move
    that date, so the stamp is written only when the state really changes."""
    grant, _ = _app(db, user)

    first = mcp_grant_pause.set_grant_paused(db, user, grant.id, True)["paused_at"]
    again = mcp_grant_pause.set_grant_paused(db, user, grant.id, True)["paused_at"]

    assert first is not None
    assert again == first
    db.expire_all()
    assert db.get(McpOAuthGrant, grant.id).paused_at == first
    # A no-op is still recorded — the account-wide switch beside it
    # (`mcp_grants.set_access_paused`) has no no-op branch either, and
    # `was_paused` in the summary is what tells the two calls apart.
    summaries = [row.args_summary for row in _audit(db, "grant.pause")]
    assert len(summaries) == 2
    assert [str(s).count("was_paused") for s in summaries] == [1, 1]


def test_resuming_an_app_that_is_already_running_changes_nothing(db, user):
    grant, _ = _app(db, user)

    row = mcp_grant_pause.set_grant_paused(db, user, grant.id, False)

    assert row["paused_at"] is None
    db.expire_all()
    assert db.get(McpOAuthGrant, grant.id).paused_at is None


def test_pausing_and_resuming_one_app_are_on_the_analytics_funnel(db, user, events):
    """Named and shaped like the account-wide pair (``mcp_access_paused`` /
    ``mcp_access_resumed``): two events, not one with a flag, and carrying the
    client facts every other per-grant event carries."""
    grant, _ = _app(db, user, name="Claude Desktop")
    events.clear()  # the connect above emits its own consent/token events

    mcp_grant_pause.set_grant_paused(db, user, grant.id, True)
    mcp_grant_pause.set_grant_paused(db, user, grant.id, False)

    assert [name for name, _ in events] == ["mcp_app_paused", "mcp_app_resumed"]
    properties = events[0][1]
    assert properties["client_id"] == grant.client_id
    assert properties["grant_id"] == grant.id
    assert properties["client_name"] == "Claude Desktop"
    # Pausing ONE app says nothing about the account-wide switch, which is what
    # the `mcp_access_paused` person property answers.
    assert "$set" not in properties


def test_an_unknown_grant_id_is_a_404(client, user):
    response = client.patch(
        f"/api/mcp/grants/{uuid.uuid4()}/pause",
        headers=auth_headers(user),
        json={"paused": True},
    )
    assert response.status_code == 404
