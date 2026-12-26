"""An account holds its plan's channels and nobody is sold more: ``get_me`` names no price for one, and a new
account's connect link says no channel is free before the user opens it."""

from __future__ import annotations

import pytest

from app.config import settings
from app.mcp import links, tools_accounts, tools_renewals
from tests.factories import make_connection, make_user

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def _enforced(monkeypatch):
    monkeypatch.setattr(settings, "plan_enforcement_enabled", True)
    monkeypatch.setattr(settings, "subscription_sales_enabled", True)


def _caller(user):
    return type("Caller", (), {"user_id": user.id, "allowed_connection_ids": None, "in_app": False})()


def _user_with_x(db, **fields):
    user = make_user(db, **fields)
    make_connection(db, user, platform="x")
    db.commit()
    return user


def test_room_or_a_reconnect_says_nothing_of_a_limit(db):
    user = make_user(db, plan="trial", payg_access=False)
    db.commit()
    assert "limit" not in tools_accounts._connect_link(_caller(user), "x", None)

    connection = make_connection(db, user, platform="x")
    db.commit()
    body = tools_accounts._connect_link(_caller(user), "x", connection.id)
    assert "limit" not in body and body["reconnect"]["connection_id"] == str(connection.id)
