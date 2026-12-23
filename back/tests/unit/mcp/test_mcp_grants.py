"""Settings → MCP: list, narrow, disconnect, pause (``/api/mcp/grants``).

What is worth pinning here, beyond "the CRUD works":

- the four routes are reachable **as APIRoutes** at all. They sit under the
  ``/api/mcp`` prefix the MCP server was mounted at until 2026-09-13 (now
  ``/mcp``); a mount there again would hand every one of them to the Starlette
  sub-app as a protocol error, not a 404 (`test_grants_routes_win_over_the_mcp_mount`);
- a PATCH can only ever narrow to a KNOWN scope set that still contains
  ``postory:read`` — a grant without it is a connection the SDK's bearer
  middleware rejects on the next call, i.e. broken rather than narrow;
- **the write is committed, not merely flushed.** ``get_db`` does not commit, so
  a flush-only service would be rolled back at teardown while its audit row
  (own session) survived — a trail claiming a change that never landed. Pinned
  through ``raw_client`` and a fresh session, because the overridden-session
  fixture cannot see the difference;
- **the ceiling is the client's DCR registration read through
  ``scopes.connection_request``, not ``MCP_SCOPES``.** A grant's scopes decide
  what the connector's next call may do, so an app must not be widened past
  what it asked for — but "asked for" includes the rows the consent page offers
  alongside it (``scopes.OFFER_WITH``), which is why a read-only registration
  DOES get the publish checkbox (2026-09-20: claude.ai registered
  ``postory:read`` alone and publishing became unreachable);
- one user cannot see or touch another's grants (they are addressed by a UUID a
  connector's own consent page knows);
- a grant whose ``token_version`` is stale reads as revoked even though its row
  says live — that is what the MCP surface does with it (`mcp/auth.py`), so the
  list must not claim otherwise;
- every mutation leaves an audit row, because "this app could publish until the
  3rd" is the question this table exists to answer.
"""

from __future__ import annotations

import uuid

import pytest

from app.config import settings
from app.mcp import grant_store, oauth_store
from app.mcp.bulk_drafts_ops import MAX_ITEMS
from app.mcp.oauth_provider import MCP_SCOPES
from app.models.mcp_oauth import McpAuditEvent, McpOAuthClient, McpOAuthGrant
from app.models.user import User
from tests.factories import auth_headers, make_connection, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

READ, DRAFTS, PUBLISH, DATA, IMPORT = MCP_SCOPES


def _client(db, name="Claude Desktop", *, scope=None) -> str:
    """A DCR client row. ``scope`` is what it registered for — the ceiling a
    PATCH may never exceed, so it is part of every fixture, not an afterthought.
    """
    client_id = f"client-{uuid.uuid4().hex[:8]}"
    db.add(
        McpOAuthClient(
            client_id=client_id,
            client_data={
                "client_id": client_id,
                "client_name": name,
                "scope": " ".join(MCP_SCOPES) if scope is None else scope,
            },
        )
    )
    db.flush()
    return client_id


def _grant(db, user, *, scopes=None, client_id=None, name="Claude Desktop") -> uuid.UUID:
    client_id = client_id or _client(db, name)
    grant_id = grant_store.create_grant(
        user.id, client_id, scopes or [READ, DRAFTS], user.token_version or 0
    )
    db.flush()
    return grant_id


def _audit(db, tool: str) -> list[McpAuditEvent]:
    return db.query(McpAuditEvent).filter(McpAuditEvent.tool == tool).all()


# --------------------------------------------------------------------------- #
# The other half of step 2: the checkboxes at consent
#
# The grant is created by POST /consent, so this is where "publish is off by
# default" is actually decided. Two directions matter and neither is visible in
# the Settings routes above: the user can only narrow what the client asked for,
# and the user cannot add what it did not ask for.
# --------------------------------------------------------------------------- #
def _park(db, *, scopes) -> tuple[str, str]:
    client_id = _client(db, "Consenting app")
    txn_id = oauth_store.create_txn(
        {
            "client_id": client_id,
            "client_name": "Consenting app",
            "redirect_uri": "http://localhost:19999/callback",
            "redirect_uri_provided_explicitly": True,
            "state": "st4te",
            "code_challenge": "challenge",
            "scopes": list(scopes),
            "resource": None,
        }
    )
    return txn_id, client_id


def _consent(client, user, txn_id, approved):
    return client.post(
        "/api/mcp/oauth/consent",
        headers=auth_headers(user),
        json={"txn_id": txn_id, "approve": True, "approved_scopes": approved},
    )


def test_consent_grants_the_intersection_and_the_code_carries_it(
    client, db, user, fake_redis
):
    txn_id, client_id = _park(db, scopes=list(MCP_SCOPES))

    response = _consent(client, user, txn_id, [DATA])

    assert response.status_code == 200
    (grant,) = (
        db.query(McpOAuthGrant)
        .filter(McpOAuthGrant.client_id == client_id, McpOAuthGrant.revoked_at.is_(None))
        .all()
    )
    # read + drafts are granted although neither is a checkbox; publish was
    # left off.
    assert grant.scopes == [READ, DRAFTS, DATA]

    code = response.json()["redirect_url"].split("code=")[1].split("&")[0]
    assert oauth_store.consume_code(code)["scopes"] == [READ, DRAFTS, DATA]


def test_consent_cannot_grant_a_scope_the_client_never_asked_for(
    client, db, user, fake_redis
):
    txn_id, client_id = _park(db, scopes=[READ, DRAFTS])

    _consent(client, user, txn_id, [PUBLISH, DATA])

    (grant,) = (
        db.query(McpOAuthGrant)
        .filter(McpOAuthGrant.client_id == client_id, McpOAuthGrant.revoked_at.is_(None))
        .all()
    )
    assert grant.scopes == [READ, DRAFTS]


def _live_scopes(db, client_id) -> list[str]:
    (grant,) = (
        db.query(McpOAuthGrant)
        .filter(McpOAuthGrant.client_id == client_id, McpOAuthGrant.revoked_at.is_(None))
        .all()
    )
    return list(grant.scopes or [])


def test_consent_drops_a_scope_whose_prerequisite_was_unticked(
    client, db, user, fake_redis
):
    """"Refresh account data" ticked with "Read your account data" unticked is
    a grant where every import tool answers ``scope_required``
    (``scopes.PREREQUISITES``), so the scope is dropped rather than stored.

    ``client``, not ``raw_client``: the consent route creates the grant on
    ``grant_store``'s own short-lived session (it commits there — the route
    never touches ``get_db`` for the write), and under ``raw_client`` that
    commit only releases a SAVEPOINT nested inside the request session's, which
    the real ``get_db`` teardown then rolls back. That is the harness artefact
    the backend standards describe, not a missing commit — the PATCH half of
    this rule is pinned under ``raw_client`` below, where the write does go
    through the request session.
    """
    txn_id, client_id = _park(db, scopes=list(MCP_SCOPES))

    response = _consent(client, user, txn_id, [IMPORT])

    assert response.status_code == 200
    assert _live_scopes(db, client_id) == [READ, DRAFTS]
    code = response.json()["redirect_url"].split("code=")[1].split("&")[0]
    assert oauth_store.consume_code(code)["scopes"] == [READ, DRAFTS]


def test_consent_keeps_import_when_account_data_is_ticked_too(
    client, db, user, fake_redis
):
    txn_id, client_id = _park(db, scopes=list(MCP_SCOPES))

    response = _consent(client, user, txn_id, [DATA, IMPORT])

    assert response.status_code == 200
    assert _live_scopes(db, client_id) == [READ, DRAFTS, DATA, IMPORT]


def test_consent_with_nothing_ticked_still_grants_the_drafts_row(
    client, db, user, fake_redis
):
    """"Postory drafts" is always on: an unticked or tampered request body
    cannot produce a connection without draft access."""
    txn_id, client_id = _park(db, scopes=list(MCP_SCOPES))

    _consent(client, user, txn_id, [])

    (grant,) = (
        db.query(McpOAuthGrant)
        .filter(McpOAuthGrant.client_id == client_id, McpOAuthGrant.revoked_at.is_(None))
        .all()
    )
    assert grant.scopes == [READ, DRAFTS]


# --------------------------------------------------------------------------- #
# Listing
# --------------------------------------------------------------------------- #
def test_list_shows_the_client_name_scopes_and_globals(client, db, user):
    _grant(db, user, scopes=[READ, PUBLISH], name="ChatGPT")

    body = client.get("/api/mcp/grants", headers=auth_headers(user)).json()

    assert [g["client_name"] for g in body["grants"]] == ["ChatGPT"]
    assert body["grants"][0]["scopes"] == [READ, PUBLISH]
    # It registered for everything, so publish, data and import are offerable —
    # this is the client's registration, not the product's scope list. Drafts is
    # not: a grant made without it gains it only by reconnecting.
    assert body["grants"][0]["grantable_scopes"] == [READ, PUBLISH, DATA, IMPORT]
    assert body["grants"][0]["status"] == "active"
    assert body["access_paused"] is False
    assert body["available_scopes"] == list(MCP_SCOPES)
    assert body["server_url"].endswith("/mcp") and "/api/" not in body["server_url"]
    # The pacing the server really enforces, read from the live settings and the
    # bulk tools' own constant — a number retyped here would pass while the page
    # told users something the server stopped doing.
    assert body["limits"] == {
        "gap_minutes": settings.mcp_account_min_gap_minutes,
        "daily_cap": settings.mcp_account_daily_cap,
        # Replies run on their own lane with their own budget, and
        # the page states the gap in MINUTES — rounded up, floored at 1, exactly
        # as `McpLimits.reply_gap_minutes` computes it.
        "reply_gap_minutes": max(
            1, -(-settings.mcp_account_reply_min_gap_seconds // 60)
        ),
        "reply_daily_cap": settings.mcp_account_reply_daily_cap,
        "bulk_max": MAX_ITEMS,
    }


def test_every_account_an_app_can_reach_is_named_a_handle_or_not(client, db, user):
    _grant(db, user, scopes=[READ, PUBLISH], name="ChatGPT")
    make_connection(db, user, platform="x", platform_username="acme")
    make_connection(db, user, platform="discord", platform_username="", platform_display_name="Tea Club")
    make_connection(db, user, platform="linkedin", platform_username="Jane Doe")

    [grant] = client.get("/api/mcp/grants", headers=auth_headers(user)).json()["grants"]

    assert sorted(grant["x_handles"]) == ["@acme · X", "Jane Doe · LinkedIn", "Tea Club · Discord"]


def test_a_retired_scope_on_a_grant_is_hidden_and_the_card_can_still_save(client, db, user):
    """A grant row naming a scope that left the catalog loads,
    lists without it, and the card's PATCH — which re-sends the listed scopes —
    stores the current vocabulary instead of answering ``Unknown scope``."""
    grant_id = _grant(db, user, scopes=[READ, DRAFTS, DATA, "postory:legacy"])

    response = client.get("/api/mcp/grants", headers=auth_headers(user))

    assert response.status_code == 200
    (row,) = response.json()["grants"]
    assert row["scopes"] == [READ, DRAFTS, DATA]

    patched = client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": row["scopes"]},
    )
    assert patched.status_code == 200
    assert db.get(McpOAuthGrant, grant_id).scopes == [READ, DRAFTS, DATA]


def test_list_is_per_user_and_hides_revoked(client, db, user):
    mine = _grant(db, user)
    other = make_user(db)
    _grant(db, other, name="Someone else's app")
    revoked = _grant(db, user, name="Old app")
    grant_store.revoke_grant(revoked, "user")

    body = client.get("/api/mcp/grants", headers=auth_headers(user)).json()

    assert [g["id"] for g in body["grants"]] == [str(mine)]


def test_stale_token_version_reads_as_revoked(client, db, user):
    _grant(db, user)
    user.token_version = (user.token_version or 0) + 1  # "log out everywhere"
    db.flush()

    body = client.get("/api/mcp/grants", headers=auth_headers(user)).json()

    assert [g["status"] for g in body["grants"]] == ["revoked"]


# --------------------------------------------------------------------------- #
# Scopes
# --------------------------------------------------------------------------- #
def test_patch_narrows_scopes_and_writes_an_audit_row(client, db, user):
    grant_id = _grant(db, user, scopes=list(MCP_SCOPES))

    response = client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": [DRAFTS, READ]},
    )

    assert response.status_code == 200
    # Stored in MCP_SCOPES order, not the caller's.
    assert response.json()["scopes"] == [READ, DRAFTS]
    assert db.get(McpOAuthGrant, grant_id).scopes == [READ, DRAFTS]
    (row,) = _audit(db, "grant.update_scopes")
    assert row.user_id == user.id and row.status == "ok"
    assert row.args_summary["publish"] is False
    assert row.args_summary["data"] is False


# --------------------------------------------------------------------------- #
# The write actually lands
#
# `raw_client`, NOT `client`: the `client` fixture overrides `get_db` with the
# test's own session, which never closes mid-test, so a service that only
# FLUSHED looked identical to one that committed. `raw_client` runs the real
# dependency — `get_db` yields a session and closes it with no commit — so an
# uncommitted change is rolled back at teardown exactly as in production, while
# the audit row (its own SessionLocal) persists either way. Reading back through
# a fresh SessionLocal is what shows the difference.
# --------------------------------------------------------------------------- #
def _fresh_read(model, pk):
    from app.database import SessionLocal

    session = SessionLocal()
    try:
        return session.get(model, pk)
    finally:
        session.close()


def test_patch_is_committed_not_just_flushed(raw_client, db, user):
    grant_id = _grant(db, user, scopes=list(MCP_SCOPES))

    response = raw_client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": [READ, DRAFTS]},
    )

    assert response.status_code == 200
    assert _fresh_read(McpOAuthGrant, grant_id).scopes == [READ, DRAFTS]
    # The audit row is NOT asserted here, and that is a harness artifact rather
    # than a gap: under `raw_client` every session shares one connection, so
    # `audit.record`'s savepoint nests inside the request session's and is
    # discarded when that session closes. In production the two are separate
    # connections and both persist; the row itself is pinned by
    # `test_patch_narrows_scopes_and_writes_an_audit_row` above.


def test_patch_drops_a_scope_whose_prerequisite_is_not_in_the_same_list(
    raw_client, db, user
):
    """Unticking "Read your account data" takes "Refresh account data" with it.

    A 200 with the scope dropped, not a 422: an over-ceiling or unknown scope is
    a request the UI could never produce, while this one is two boxes the user
    can leave in that state. The response carries what was stored, and the card
    re-renders from it.
    """
    grant_id = _grant(db, user, scopes=list(MCP_SCOPES))

    response = raw_client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": [READ, DRAFTS, IMPORT]},
    )

    assert response.status_code == 200
    assert response.json()["scopes"] == [READ, DRAFTS]
    assert _fresh_read(McpOAuthGrant, grant_id).scopes == [READ, DRAFTS]


def test_patch_keeps_publish_on_a_grant_made_before_drafts_was_always_on(
    client, db, user
):
    """The prerequisite rule must not take publishing away as a side effect.

    A grant from before "Postory drafts" became always-on holds publish without
    drafts. Its publish TOOLS are already refused, but the deliveries it queued
    still go out (`publish/mcp_authorization` wants read + publish), and drafts
    cannot be re-ticked here. So unticking an unrelated box leaves publish
    exactly as it was — only a pair of boxes the user controls auto-unticks.
    """
    grant_id = _grant(db, user, scopes=[READ, PUBLISH, DATA])

    response = client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": [READ, PUBLISH]},
    )

    assert response.status_code == 200
    assert response.json()["scopes"] == [READ, PUBLISH]


def test_patch_keeps_import_when_account_data_stays(client, db, user):
    grant_id = _grant(db, user, scopes=list(MCP_SCOPES))

    response = client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": [READ, DRAFTS, DATA, IMPORT]},
    )

    assert response.status_code == 200
    assert response.json()["scopes"] == [READ, DRAFTS, DATA, IMPORT]


def test_disconnect_and_pause_are_committed(raw_client, db, user):
    grant_id = _grant(db, user)
    headers = auth_headers(user)

    assert raw_client.delete(f"/api/mcp/grants/{grant_id}", headers=headers).status_code == 200
    assert raw_client.patch(
        "/api/mcp/grants/access", headers=headers, json={"paused": True}
    ).status_code == 200

    assert _fresh_read(McpOAuthGrant, grant_id).revoked_at is not None
    assert _fresh_read(User, user.id).mcp_access_paused_at is not None


# --------------------------------------------------------------------------- #
# The ceiling is the client's DCR registration, read through
# `scopes.connection_request`
#
# Every MCP call intersects the grant with a ceiling taken from that
# registration (`mcp/auth.verify_postory_token`), so widening one past what the
# app asked for would give it authority it never requested and the user never
# saw at consent. `MCP_SCOPES` is the vocabulary; the registration is the limit
# — but a registration narrower than the vocabulary must not silently remove a
# ROW from the page, so `connection_request` adds the rows the consent page
# offers alongside it before the cap is applied.
# --------------------------------------------------------------------------- #
def test_a_read_only_registration_still_gets_the_publish_checkbox(client, db, user):
    """THE 2026-09-20 INCIDENT, from the Settings side.

    claude.ai began registering ``postory:read`` alone. The publish row was not
    offered, so ``grantable_scopes`` left it out, so the checkbox was absent in
    Settings → AI apps and a PATCH adding it was a 422 — there was no path to
    publishing from claude.ai at all, and reconnecting could not create one.
    ``scopes.OFFER_WITH[SCOPE_DRAFTS]`` is what puts the row back.
    """
    read_only = _client(db, "Claude", scope=READ)
    grant_id = _grant(db, user, scopes=[READ, DRAFTS, DATA, IMPORT], client_id=read_only)
    headers = auth_headers(user)

    body = client.get("/api/mcp/grants", headers=headers).json()
    # Drafts is a checkbox nowhere; every optional row is offerable.
    assert body["grants"][0]["grantable_scopes"] == [READ, DRAFTS, PUBLISH, DATA, IMPORT]

    response = client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=headers,
        json={"scopes": [READ, DRAFTS, PUBLISH, DATA, IMPORT]},
    )

    assert response.status_code == 200
    assert db.get(McpOAuthGrant, grant_id).scopes == [READ, DRAFTS, PUBLISH, DATA, IMPORT]


def test_patch_cannot_widen_past_what_the_client_registered(client, db, user):
    """The cap is still real. A registration that carries `postory:read` is
    offered the whole vocabulary (read's old meaning brings the archive, the
    always-on drafts row brings publish), so the case that still bites is one
    registered without it — `connection_request` leaves such a request alone.
    """
    drafts_only = _client(db, "Drafts-only app", scope=DRAFTS)
    grant_id = _grant(db, user, scopes=[READ, DRAFTS], client_id=drafts_only)

    response = client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": [READ, DRAFTS, DATA]},
    )

    assert response.status_code == 422
    assert db.get(McpOAuthGrant, grant_id).scopes == [READ, DRAFTS]
    body = client.get("/api/mcp/grants", headers=auth_headers(user)).json()
    # …and the UI is told, so it never renders a box that can only fail. The
    # app asked to draft, so publish is offered with it (`scopes.OFFER_WITH`);
    # the archive rows are not, because nothing in the request implies them.
    assert body["grants"][0]["grantable_scopes"] == [READ, DRAFTS, PUBLISH]


def test_a_swept_client_row_leaves_narrowing_possible_and_widening_not(
    client, db, user
):
    """DCR clients are swept independently of grants (`oauth_store`).

    With no registration left to read, the only safe ceiling is what the grant
    already holds — the user can still take permissions away, which is the half
    that must never stop working.
    """
    grant_id = _grant(db, user, scopes=[READ, DRAFTS, DATA])
    db.query(McpOAuthClient).filter(
        McpOAuthClient.client_id == db.get(McpOAuthGrant, grant_id).client_id
    ).delete(synchronize_session=False)
    db.flush()
    headers = auth_headers(user)

    widen = client.patch(
        f"/api/mcp/grants/{grant_id}", headers=headers, json={"scopes": list(MCP_SCOPES)}
    )
    assert widen.status_code == 422

    narrow = client.patch(
        f"/api/mcp/grants/{grant_id}", headers=headers, json={"scopes": [READ, DRAFTS]}
    )
    assert narrow.status_code == 200
    assert narrow.json()["scopes"] == [READ, DRAFTS]
    assert narrow.json()["client_name"] is None


@pytest.mark.parametrize(
    "scopes",
    [
        [DRAFTS],  # the base scope is not optional
        [READ],  # nor is drafts, once the grant holds it
        [READ, DRAFTS, "postory:everything"],  # unknown scope, not silently dropped
        [],  # min_length
    ],
)
def test_patch_refuses_a_scope_set_that_cannot_work(client, db, user, scopes):
    grant_id = _grant(db, user, scopes=[READ, DRAFTS])

    response = client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": scopes},
    )

    assert response.status_code == 422
    assert db.get(McpOAuthGrant, grant_id).scopes == [READ, DRAFTS]


def test_a_grant_made_without_drafts_keeps_its_scopes_and_cannot_gain_drafts(
    client, db, user
):
    """Grants from before drafts became always-on may lack it. Nothing adds a
    write permission to them behind the user's back — not the migration, not a
    checkbox — and they can still be narrowed and widened within the rest."""
    grant_id = _grant(db, user, scopes=[READ, PUBLISH, DATA])
    headers = auth_headers(user)

    widen = client.patch(
        f"/api/mcp/grants/{grant_id}", headers=headers, json={"scopes": [READ, DRAFTS, PUBLISH, DATA]}
    )
    assert widen.status_code == 422
    narrow = client.patch(
        f"/api/mcp/grants/{grant_id}", headers=headers, json={"scopes": [READ, PUBLISH]}
    )
    assert narrow.status_code == 200
    assert narrow.json()["scopes"] == [READ, PUBLISH]
    assert DRAFTS not in narrow.json()["grantable_scopes"]


def test_patch_cannot_reach_another_users_grant(client, db, user):
    other = make_user(db)
    grant_id = _grant(db, other, scopes=[READ, DRAFTS])

    response = client.patch(
        f"/api/mcp/grants/{grant_id}",
        headers=auth_headers(user),
        json={"scopes": [READ]},
    )

    assert response.status_code == 404
    assert db.get(McpOAuthGrant, grant_id).scopes == [READ, DRAFTS]


# --------------------------------------------------------------------------- #
# Disconnect
# --------------------------------------------------------------------------- #
def test_delete_revokes_with_reason_user_and_is_idempotent(client, db, user):
    grant_id = _grant(db, user)
    headers = auth_headers(user)

    assert client.delete(f"/api/mcp/grants/{grant_id}", headers=headers).status_code == 200
    row = db.get(McpOAuthGrant, grant_id)
    assert row.revoked_at is not None and row.revoked_reason == "user"
    assert len(_audit(db, "grant.revoke")) == 1

    # A second disconnect (double click, stale page) is a 404, not a rewrite of
    # the reason of record or a second audit row.
    assert client.delete(f"/api/mcp/grants/{grant_id}", headers=headers).status_code == 404
    assert len(_audit(db, "grant.revoke")) == 1


def test_delete_cannot_reach_another_users_grant(client, db, user):
    other = make_user(db)
    grant_id = _grant(db, other)

    response = client.delete(f"/api/mcp/grants/{grant_id}", headers=auth_headers(user))

    assert response.status_code == 404
    assert db.get(McpOAuthGrant, grant_id).revoked_at is None


# --------------------------------------------------------------------------- #
# The global "pause AI access" switch
# --------------------------------------------------------------------------- #
def test_access_switch_toggles_the_user_column_both_ways(client, db, user):
    headers = auth_headers(user)

    paused = client.patch(
        "/api/mcp/grants/access", headers=headers, json={"paused": True}
    )
    assert paused.json() == {"access_paused": True}
    assert user.mcp_access_paused_at is not None

    resumed = client.patch(
        "/api/mcp/grants/access", headers=headers, json={"paused": False}
    )
    assert resumed.json() == {"access_paused": False}
    assert user.mcp_access_paused_at is None
    assert len(_audit(db, "access.pause")) == 1
    assert len(_audit(db, "access.resume")) == 1


def test_grants_routes_win_over_the_mcp_mount(client, db, user):
    """`/access` is a literal under a UUID parameter AND under a mount.

    Two ordering mistakes are invisible without this: the mount swallowing the
    whole prefix, and `/{grant_id}` being declared before `/access` (which
    would make the switch a 422 on an unparsable UUID).
    """
    response = client.patch(
        "/api/mcp/grants/access", headers=auth_headers(user), json={"paused": True}
    )
    assert response.status_code == 200

    # And the surface is not open: no session, no answer — from the APIRoute,
    # not from the MCP sub-app's protocol error.
    assert client.get("/api/mcp/grants").status_code == 401
