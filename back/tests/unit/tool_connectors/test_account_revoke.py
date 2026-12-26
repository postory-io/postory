"""A deleted account's connector grants are revoked at their servers, once the deletion is committed."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from app.models.tool_connector import ToolConnection
from app.models.user import User
from app.services.tool_connectors import account_revoke
from app.services.user_deletion import purge_user_data
from app.tasks.tool_connector_revoke import revoke_tool_grant
from tests.factories import make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

REVOKE = "https://as.example.com/revoke"
ACCESS, REFRESH = "ACCESS-TOKEN-abcdef123456", "REFRESH-TOKEN-zyxwvu987654"


def _connect(db, user, slug: str, **fields) -> None:
    fields.setdefault("auth_kind", "oauth")
    db.add(ToolConnection(user_id=user.id, provider_slug="custom", name=slug, chat_slug=slug,
                          server_url=f"https://{slug}.example.com/mcp", **fields))
    db.commit()


@pytest.fixture()
def user(db):
    user = make_user(db)
    _connect(db, user, "notion", client_id="client-1", access_token=ACCESS, refresh_token=REFRESH,
             oauth_meta={"revocation_endpoint": REVOKE, "token_endpoint_auth_method": "none"})
    _connect(db, user, "silent", client_id="client-2", access_token=ACCESS, oauth_meta={})
    _connect(db, user, "keyed", auth_kind="api_key", api_key="KEY-123456789")
    return user


def test_each_grant_with_an_endpoint_is_queued_sealed_after_the_commit(db, r2, user, monkeypatch):
    user_id, queued = user.id, []

    def delay(sealed):
        assert db.query(User).filter_by(id=user_id).count() == 0 and not db.dirty
        queued.append(sealed)

    monkeypatch.setattr(revoke_tool_grant, "delay", delay)
    purge_user_data(db, user)
    [sealed] = queued
    assert REFRESH not in sealed and "client-1" not in sealed
    assert account_revoke.unseal(sealed) == (REVOKE, "client-1", REFRESH, None, "none")


@pytest.mark.parametrize("broken", ["the broker", "the key"])
def test_a_grant_that_cannot_be_queued_never_stops_the_deletion(db, r2, user, monkeypatch, caplog, broken):
    user_id = user.id

    def refuse(*_a):
        raise RuntimeError("no")

    if broken == "the broker":
        monkeypatch.setattr(revoke_tool_grant, "delay", refuse)
    else:
        monkeypatch.setattr("app.utils.crypto.decrypt_value", refuse)
    with caplog.at_level("ERROR"):
        purge_user_data(db, user)
    assert db.query(User).filter_by(id=user_id).count() == 0
    kinds = [getattr(r, "failure_kind", "") for r in caplog.records]
    assert [k for k in kinds if k.startswith("tool_connector_revoke")] == [
        "tool_connector_revoke_enqueue" if broken == "the broker" else "tool_connector_revoke_read"]
    assert REFRESH not in caplog.text


def _sealed(monkeypatch) -> str:
    sealed = []
    monkeypatch.setattr(revoke_tool_grant, "delay", sealed.append)
    account_revoke.enqueue_revoke((REVOKE, "client-1", REFRESH, None, "none"))
    return sealed[0]


def test_the_task_revokes_the_refresh_token_at_the_server(server, monkeypatch):
    server.on("POST", REVOKE, httpx.Response(200))
    revoke_tool_grant.run(_sealed(monkeypatch))
    [sent] = server.seen
    assert parse_qs(sent["body"].decode()) == {"token": [REFRESH], "client_id": ["client-1"]}


def test_a_server_that_refuses_is_asked_twice_more_and_no_longer(server, monkeypatch):
    server.on("POST", REVOKE, httpx.Response(503))
    sealed, waits = _sealed(monkeypatch), []

    class _Again(Exception):
        pass

    def retry(*, countdown):
        waits.append(countdown)
        return _Again()

    monkeypatch.setattr(revoke_tool_grant, "retry", retry)
    for number in range(3):
        revoke_tool_grant.push_request(retries=number)
        try:
            if number < 2:
                with pytest.raises(_Again):
                    revoke_tool_grant.run(sealed)
            else:
                revoke_tool_grant.run(sealed)
        finally:
            revoke_tool_grant.pop_request()
    assert waits == [60, 1800] and len(server.seen) == 3
