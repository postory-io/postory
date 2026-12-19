"""``POST /api/accounts/{id}/voice/refresh`` — the paid "Refresh style".

The route starts a ``voice`` run through the refresh core (``start_paid_run``),
which holds the price; ``account_voice`` lands it: 1 credit when a profile was
built, 0 when it was not. The model call itself is never made here.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.x_import import XImportRun
from app.services import account_voice
from app.services.x_data import pricing, runs
from tests.factories import (
    auth_headers,
    make_credit_purchase,
    make_linkedin_connection,
    make_paid_user,
    make_threads_connection,
)
from tests.factories.x_archive import make_x_imported_post

URL = "/api/accounts/{}/voice/refresh"


def _user(db):
    user = make_paid_user(db, plan="pro")
    make_credit_purchase(db, user, credits=10)
    return user


def _threads(db, user, pid, posts=10):
    conn = make_threads_connection(db, user, platform_user_id=pid)
    for i in range(posts):
        make_x_imported_post(db, user, conn, text=f"post {i}")
    return conn


@pytest.fixture()
def no_execution(monkeypatch):
    """The route's background task would build the profile with a real model."""
    started = []

    async def _record(run_id):
        started.append(run_id)

    from app.api.routes import account_voice as route

    monkeypatch.setattr(route.account_voice, "execute_voice_run", _record)
    return started


def test_refresh_starts_one_voice_run_holding_its_price(client, db, no_execution):
    user = _user(db)
    conn = _threads(db, user, "th-1")

    resp = client.post(URL.format(conn.id), headers=auth_headers(user))

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    run = db.get(XImportRun, body["run_id"])
    assert run.kind == "voice" and run.trigger == "user"
    assert Decimal(str(run.credit_budget)) == pricing.VOICE_PRICE
    assert [str(r) for r in no_execution] == [body["run_id"]]

    again = client.post(URL.format(conn.id), headers=auth_headers(user))
    assert again.status_code == 202
    assert again.json()["run_id"] == body["run_id"], "a live voice run is joined, not doubled"


def test_another_users_account_is_404(client, db, no_execution):
    owner = make_paid_user(db, plan="pro")
    other = _user(db)
    conn = make_threads_connection(db, owner, platform_user_id="th-2")

    assert client.post(URL.format(conn.id), headers=auth_headers(other)).status_code == 404
    assert no_execution == []


def test_under_the_post_minimum_is_refused_before_any_hold(client, db, no_execution):
    user = _user(db)
    conn = _threads(db, user, "th-5", posts=9)

    resp = client.post(URL.format(conn.id), headers=auth_headers(user))

    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "voice_needs_posts"
    assert db.query(XImportRun).filter_by(social_connection_id=conn.id).count() == 0


def test_a_network_without_an_archive_is_refused(client, db, no_execution):
    user = _user(db)
    conn = make_linkedin_connection(db, user)

    resp = client.post(URL.format(conn.id), headers=auth_headers(user))

    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "voice_needs_posts"


def test_a_data_refresh_in_flight_is_a_409(client, db, no_execution):
    user = _user(db)
    conn = _threads(db, user, "th-3")
    runs.create_run(db, connection=conn, actor=user, kind="refresh", enqueue=False)

    resp = client.post(URL.format(conn.id), headers=auth_headers(user))

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "refresh_active"


