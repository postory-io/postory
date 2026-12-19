"""Per-account settings + the LinkedIn Personal connect routes.

`GET/PUT /accounts/{id}/settings` is a partial-update surface, so it must be
tenant-scoped, must ignore unknown keys (a mass-assignment guard — no writing
`platform`/`access_token` through it), and must leave unmentioned fields alone.
LinkedIn Personal is connectable (the pause removed): the auth-url route
answers a LinkedIn authorize URL bound to the user, and the callback runs
``connect_linkedin`` under the OAuth attempt tracking the other networks have.

Boundary: real router + DB. `connect_linkedin` is patched at the route seam.
"""

from __future__ import annotations

import pytest

from app.models.social_connection import SocialConnection
from app.schemas.connectors import MAX_VOICE_PROFILE_CHARS
from app.schemas.creator_settings import MAX_INSTRUCTIONS_CHARS
from tests.factories import (
    auth_headers,
    make_connection,
    make_paid_user,
    make_threads_connection,
    make_user,
)
from tests.factories.x_archive import make_x_imported_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

SETTINGS = "/api/accounts/{}/settings"


# ─── GET settings ────────────────────────────────────────────────────────────


def test_get_settings_cross_tenant_is_404(client, db):
    """A cannot read B's account settings — 404."""
    a = make_paid_user(db, plan="pro")
    b = make_paid_user(db, plan="pro")
    b_conn = make_threads_connection(db, b)
    assert client.get(SETTINGS.format(b_conn.id), headers=auth_headers(a)).status_code == 404


def test_put_settings_edit_and_restore_the_voice_profile(client, db):
    """The user's edit is kept beside the built profile; Restore clears it."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)
    conn.voice_profile = {"tone": "dry"}
    db.flush()

    edited = client.put(
        SETTINGS.format(conn.id),
        json={"voice_profile_override": "Tone: mine.", "voice_profile_auto": False},
        headers=auth_headers(user),
    )
    assert edited.status_code == 200
    assert edited.json()["voice_profile_override"] == "Tone: mine."
    assert edited.json()["voice_profile_text"].startswith("Tone: dry"), "the built text is kept"

    restored = client.put(
        SETTINGS.format(conn.id),
        json={"voice_profile_override": None, "voice_profile_auto": True},
        headers=auth_headers(user),
    )
    assert restored.status_code == 200
    assert restored.json()["voice_profile_override"] is None
    assert restored.json()["voice_profile_auto"] is True


def test_put_settings_voice_edit_over_its_cap_is_422(client, db):
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)

    resp = client.put(
        SETTINGS.format(conn.id),
        json={"voice_profile_override": "x" * (MAX_VOICE_PROFILE_CHARS + 1)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 422


# ─── PUT settings ────────────────────────────────────────────────────────────


def test_put_settings_partial_update_leaves_others_untouched(client, db):
    """A body naming only writer_instructions changes only that field."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(
        db, user, bio_override="orig-bio", bio_auto_enabled=True, voice_matching_enabled=True
    )

    resp = client.put(
        SETTINGS.format(conn.id),
        json={"writer_instructions": "be terse"},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    db.expire_all()
    row = db.query(SocialConnection).filter(SocialConnection.id == conn.id).one()
    assert row.writer_instructions == "be terse"
    assert row.bio_override == "orig-bio"       # untouched
    assert row.bio_auto_enabled is True
    assert row.voice_matching_enabled is True


def test_put_settings_cross_tenant_is_404_and_row_unchanged(client, db):
    """A cannot update B's settings — 404, and B's row is byte-identical afterwards."""
    a = make_paid_user(db, plan="pro")
    b = make_paid_user(db, plan="pro")
    b_conn = make_threads_connection(db, b, writer_instructions="b-original")

    resp = client.put(
        SETTINGS.format(b_conn.id),
        json={"writer_instructions": "hijacked"},
        headers=auth_headers(a),
    )
    assert resp.status_code == 404
    db.expire_all()
    assert db.query(SocialConnection).filter(SocialConnection.id == b_conn.id).one().writer_instructions == "b-original"


def test_put_settings_ignores_unknown_fields(client, db):
    """Unknown keys (platform / access_token) are ignored — the mass-assignment guard."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user, access_token="real-token")

    resp = client.put(
        SETTINGS.format(conn.id),
        json={"platform": "x", "access_token": "stolen"},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    db.expire_all()
    row = db.query(SocialConnection).filter(SocialConnection.id == conn.id).one()
    assert row.platform == "threads"          # not overwritten
    assert row.access_token == "real-token"   # not overwritten


def test_put_settings_explicit_null_on_notnull_bool_is_422(client, db):
    """{'voice_matching_enabled': null} must be a 422, never a 500 IntegrityError."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)

    resp = client.put(
        SETTINGS.format(conn.id),
        json={"voice_matching_enabled": None},
        headers=auth_headers(user),
    )
    assert resp.status_code == 422


def test_put_settings_clears_override_without_touching_auto_flag(client, db):
    """Setting bio_override=null clears the override and leaves bio_auto_enabled alone."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user, bio_override="orig", bio_auto_enabled=False)

    resp = client.put(
        SETTINGS.format(conn.id),
        json={"bio_override": None},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    db.expire_all()
    row = db.query(SocialConnection).filter(SocialConnection.id == conn.id).one()
    assert row.bio_override is None
    assert row.bio_auto_enabled is False  # untouched


@pytest.mark.parametrize("field", ["writer_instructions", "bio_override"])
def test_put_settings_text_over_the_instructions_cap_is_422(client, db, field):
    """Both texts go into every writer brief, so they take the cap — a 422
    whose reason is the structured `string_too_long` on that field, the row unchanged."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user, writer_instructions="keep", bio_override="keep")

    resp = client.put(
        SETTINGS.format(conn.id),
        json={field: "x" * (MAX_INSTRUCTIONS_CHARS + 1)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 422
    [error] = resp.json()["detail"]
    assert error["type"] == "string_too_long"
    assert error["loc"] == ["body", field]
    db.expire_all()
    row = db.query(SocialConnection).filter(SocialConnection.id == conn.id).one()
    assert getattr(row, field) == "keep"


def test_settings_stored_over_the_cap_load_and_save_shorter(client, db):
    """A value stored before the cap reads back whole; at the cap it saves."""
    user = make_paid_user(db, plan="pro")
    long = "x" * (MAX_INSTRUCTIONS_CHARS * 3)
    conn = make_threads_connection(
        db, user, writer_instructions=long, bio_override=long, bio_auto_enabled=False
    )

    got = client.get(SETTINGS.format(conn.id), headers=auth_headers(user))
    assert got.status_code == 200
    assert got.json()["writer_instructions"] == long
    assert got.json()["bio_override"] == long

    at_cap = "y" * MAX_INSTRUCTIONS_CHARS
    resp = client.put(
        SETTINGS.format(conn.id),
        json={"writer_instructions": at_cap, "bio_override": at_cap},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    assert resp.json()["writer_instructions"] == at_cap


# ─── LinkedIn Personal connect ───────────────────────────────────────────────


def test_linkedin_auth_url_answers_an_authorize_url(client, as_user, fake_redis):
    """The auth-url route answers LinkedIn's authorize URL with a stored state."""
    resp = client.get("/api/accounts/linkedin/auth-url", headers=as_user)
    assert resp.status_code == 200
    body = resp.json()
    assert body["auth_url"].startswith("https://www.linkedin.com/oauth/v2/authorization?")
    assert f"state={body['state']}" in body["auth_url"]
    assert "w_member_social" in body["auth_url"]


def test_linkedin_callback_runs_connect_and_tracks_a_refusal(client, db, monkeypatch):
    """A callback the connector refuses answers its error and reports the
    attempt as failed (``oauth_attempts.track_callback``, like X, Threads, Bluesky)."""
    from fastapi import HTTPException

    user = make_user(db)
    failed = []

    async def _refuse(db_, user_id, code, state=None):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")

    monkeypatch.setattr("app.api.routes.connectors.connect_linkedin", _refuse)
    monkeypatch.setattr(
        "app.services.oauth_attempts._capture_failed",
        lambda holder, exc, user_id: failed.append(holder.get("platform")),
    )

    resp = client.post(
        "/api/accounts/linkedin/callback",
        json={"code": "c", "state": "s"},
        headers=auth_headers(user),
    )
    assert resp.status_code == 400
    assert failed == ["linkedin"]


def test_linkedin_callback_connects(client, db, monkeypatch):
    """The callback runs connect_linkedin with the callback's state and answers the account."""
    user = make_user(db)
    conn = make_connection(db, user, platform="linkedin", auth_version="oauth2")

    # `state` is forwarded from the callback body and consumed by
    # connect_linkedin as a single-use CSRF guard — the fake must accept it.
    async def _fake_connect(db_, user_id, code, state=None):
        assert state == "s", "the route must forward the callback's state"
        conn.is_reconnect = False
        return conn

    monkeypatch.setattr("app.api.routes.connectors.connect_linkedin", _fake_connect)

    resp = client.post(
        "/api/accounts/linkedin/callback",
        json={"code": "c", "state": "s"},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    assert resp.json()["platform"] == "linkedin"
