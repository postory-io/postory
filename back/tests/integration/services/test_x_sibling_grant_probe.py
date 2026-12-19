"""A new X link probes the other rows of the same X account.

X keeps one live OAuth 2.0 grant per X account per client app, so a
link revokes any other row's grant of that account — possible only for
``ownership_exempt`` (admin / test) users. After a link each live-looking sibling
gets one forced refresh; X's answer decides its state. The X token endpoint is
faked at ``_x_refresh_request`` (the single HTTP attempt); no model calls.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import BackgroundTasks

from app.services import token_refresh as tr
from app.services.token_refresh_x_siblings import probe_x_sibling_grants
from app.services.x_connector import upsert_x_connection
from tests.factories import make_user, make_x_connection

XID = "x-shared-1"
FRESH = datetime.now(timezone.utc) + timedelta(hours=1)  # inside no refresh buffer
TOKENS = {"access_token": "at-rot", "refresh_token": "rt-rot", "expires_in": 7200, "scope": None}


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch):
    monkeypatch.setattr(tr, "X_REFRESH_RETRY_DELAY_SECONDS", 0)


def _x_answers(monkeypatch, answer):
    calls = []

    async def fake_request(cid, rt):
        calls.append((cid, rt))
        return answer

    monkeypatch.setattr(tr, "_x_refresh_request", fake_request)
    return calls


def _pair(db, **sibling_kw):
    linked = make_x_connection(db, make_user(db), platform_user_id=XID, refresh_token="rt-new")
    sibling_kw.setdefault("refresh_token", "rt-old")
    sibling_kw.setdefault("token_expires_at", FRESH)
    sibling = make_x_connection(db, make_user(db), platform_user_id=XID, **sibling_kw)
    db.commit()
    return linked, sibling


async def test_dead_sibling_is_marked_expired(db, monkeypatch):
    calls = _x_answers(monkeypatch, {"dead": True})
    linked, sibling = _pair(db)

    await probe_x_sibling_grants(linked.id, XID)

    db.refresh(sibling)
    assert sibling.token_status == "expired"
    assert sibling.access_token == "tok"
    assert {c[0] for c in calls} == {sibling.id}  # never the new row itself
    db.refresh(linked)
    assert linked.token_status == "valid"


async def test_live_sibling_saves_rotated_token_and_stays_valid(db, monkeypatch):
    calls = _x_answers(monkeypatch, TOKENS)
    linked, sibling = _pair(db)

    await probe_x_sibling_grants(linked.id, XID)

    assert calls == [(sibling.id, "rt-old")]  # forced despite an hour of runway
    db.refresh(sibling)
    assert sibling.token_status == "valid"
    assert sibling.access_token == "at-rot"
    assert sibling.refresh_token == "rt-rot"


@pytest.mark.parametrize("expires_at", [FRESH, datetime.now(timezone.utc) - timedelta(minutes=5)])
async def test_transient_answer_changes_nothing(db, monkeypatch, expires_at):
    calls = _x_answers(monkeypatch, None)
    linked, sibling = _pair(db, token_expires_at=expires_at)

    await probe_x_sibling_grants(linked.id, XID)  # never raises

    assert len(calls) == 1
    db.refresh(sibling)
    assert (sibling.token_status, sibling.access_token, sibling.refresh_token) == (
        "valid", "tok", "rt-old",
    )


async def test_no_siblings_makes_no_x_call(db, monkeypatch):
    calls = _x_answers(monkeypatch, {"dead": True})
    linked = make_x_connection(db, make_user(db), platform_user_id=XID, refresh_token="rt-new")
    make_x_connection(db, make_user(db), refresh_token="rt-other")  # another X account
    db.commit()

    await probe_x_sibling_grants(linked.id, XID)

    assert calls == []


@pytest.mark.parametrize(
    "sibling_kw",
    [
        {"auth_version": "oauth1"},
        {"token_status": "expired"},
        {"token_status": "refresh_failed"},
        {"refresh_token": None},
    ],
)
async def test_non_oauth2_or_dead_sibling_is_skipped(db, monkeypatch, sibling_kw):
    calls = _x_answers(monkeypatch, {"dead": True})
    linked, sibling = _pair(db, **sibling_kw)

    await probe_x_sibling_grants(linked.id, XID)

    assert calls == []
    db.refresh(sibling)
    assert sibling.token_status == sibling_kw.get("token_status", "valid")


def _exchanged() -> dict:
    return {
        "access_token": "x-access", "refresh_token": "x-refresh", "expires_in": 7200,
        "scope": None, "profile": {"id": XID, "username": "shared", "name": "S"},
    }


def _probes(tasks: BackgroundTasks) -> list[tuple]:
    return [t.args for t in tasks.tasks if t.func is probe_x_sibling_grants]


def test_new_link_schedules_the_probe(db, monkeypatch):
    monkeypatch.setattr("app.services.x_connector.run_connect_ingestion_task", lambda *a, **kw: None)
    tasks = BackgroundTasks()

    conn = upsert_x_connection(db, make_user(db).id, _exchanged(), tasks)

    assert _probes(tasks) == [(conn.id, XID)]


def test_relink_of_existing_row_schedules_the_probe(db, monkeypatch):
    monkeypatch.setattr("app.services.x_connector.run_connect_ingestion_task", lambda *a, **kw: None)
    user = make_user(db)
    existing = make_x_connection(db, user, platform_user_id=XID, processing_status="completed")
    tasks = BackgroundTasks()

    conn = upsert_x_connection(db, user.id, _exchanged(), tasks)

    assert conn.id == existing.id
    assert _probes(tasks) == [(existing.id, XID)]


async def test_read_sign_in_probes_every_row_of_the_account(db, monkeypatch):
    """A read-only sign-in makes no row, yet its grant revoked the account's (INFRA browser-7c0cf29a)."""
    calls = _x_answers(monkeypatch, {"dead": True})
    own = make_x_connection(db, make_user(db), platform_user_id=XID, refresh_token="rt-own")
    make_x_connection(db, make_user(db), refresh_token="rt-other")  # another X account
    db.commit()

    await probe_x_sibling_grants(None, XID)

    assert {c[0] for c in calls} == {own.id}  # never the other X account
    db.refresh(own)
    assert own.token_status == "expired"


def test_read_only_sign_in_schedules_the_probe_and_stores_no_row(db, monkeypatch):
    from app.services.x_login_connection import attach_x_connection

    def _no_upsert(*a, **kw):
        raise AssertionError("a read-only sign-in must not become a connection")

    monkeypatch.setattr("app.services.x_connector.upsert_x_connection", _no_upsert)
    user = make_user(db)
    make_x_connection(db, user, platform_user_id=XID, refresh_token="rt-own")
    db.commit()
    tasks = BackgroundTasks()

    assert attach_x_connection(db, user, {**_exchanged(), "scope_variant": "read"}, tasks) is None

    assert _probes(tasks) == [(None, XID)]
