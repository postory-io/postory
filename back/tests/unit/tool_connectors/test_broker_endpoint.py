"""POST /internal/tool-connectors/*: the HMAC gate, the ids checked in the
database, and the worker's ``broker_client`` end to end over the app."""

from __future__ import annotations

import json
import time
import uuid

import httpx
import pytest

from app.config import settings
from app.services.tool_connectors import broker_checks, broker_client, broker_signing
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.tool_connectors.broker_support import SECRETS, World

pytestmark = pytest.mark.db

SECRET = "test-broker-secret-0123456789"
CALL = "/internal/tool-connectors/call"


@pytest.fixture()
def secret(monkeypatch):
    monkeypatch.setattr(settings, "tool_broker_secret", SECRET)
    return SECRET


@pytest.fixture()
def world(db, server, fake_redis):
    w = World(db, server, fake_redis)
    w.connect()
    return w


def _body(world, sid, turn, *, tool="read_doc", call_id=None, **over) -> dict:
    return {"user_id": str(world.user.id), "session_id": sid, "turn_id": turn, "connection_id": str(world.conn.id),
            "tool": world.name(tool), "args": {"query": "Postory connector test"},
            "call_id": str(call_id or uuid.uuid4()), **over}


def _post(client, payload: dict, *, secret: str = SECRET, now: float | None = None, header_call_id=None):
    body = json.dumps(payload).encode()
    headers = broker_signing.headers(secret, header_call_id or payload["call_id"], body, now=now)
    return client.post(CALL, content=body, headers={"Content-Type": "application/json", **headers})


def test_the_gate(client, world, secret, monkeypatch):
    sid = world.chat()
    payload = _body(world, sid, world.turn(sid))
    unsigned = client.post(CALL, json=payload)
    assert (unsigned.status_code, unsigned.json()["code"]) == (401, "bad_signature")
    assert _post(client, payload, secret="wrong-secret").status_code == 401
    stale = _post(client, payload, now=time.time() - 61)
    assert (stale.status_code, stale.json()["code"]) == (401, "stale_timestamp")
    swapped = _post(client, payload, header_call_id=str(uuid.uuid4()))
    assert swapped.status_code == 401
    tampered = json.dumps({**payload, "tool": world.name("wipe_doc")}).encode()
    signed_for_other = broker_signing.headers(SECRET, payload["call_id"], json.dumps(payload).encode())
    assert client.post(CALL, content=tampered, headers=signed_for_other).status_code == 401
    assert world.mcp.calls == []

    ok = _post(client, payload)
    assert ok.status_code == 200 and ok.json()["outcome"] == "ok"
    assert len(world.mcp.calls) == 1

    monkeypatch.setattr(settings, "tool_broker_secret", None)
    off = _post(client, _body(world, sid, world.turn(sid)))
    assert (off.status_code, off.json()["code"]) == (503, "broker_unavailable")
    assert len(world.mcp.calls) == 1
    assert "/internal/" not in json.dumps(client.app.openapi())


def test_a_lone_surrogate_or_a_nul_in_the_body_is_cleaned_not_a_422(client, db, world, secret):
    """Pydantic's JSON parser refuses a lone surrogate: the body is decoded and cleaned first
    (the signature still covers the raw bytes)."""
    from app.models.tool_connector import ToolConnectorCall

    sid = world.chat()
    payload = _body(world, sid, world.turn(sid), args={"q": "a\ud800b\u0000c", "k\ud800": ["\udfff"]})
    raw = json.dumps(payload).replace("\\\\u", "\\u").encode()  # the escapes as a client sends them
    assert b"\\ud800" in raw
    headers = broker_signing.headers(SECRET, payload["call_id"], raw)
    answer = client.post(CALL, content=raw, headers={"Content-Type": "application/json", **headers})
    assert answer.status_code == 200 and answer.json()["outcome"] == "ok"
    assert world.mcp.calls == [{"name": "read_doc", "arguments": {"q": "a\ufffdbc", "k\ufffd": ["\ufffd"]}}]
    db.expire_all()
    row = db.query(ToolConnectorCall).filter_by(call_id=uuid.UUID(payload["call_id"])).one()
    assert row.status == "ok" and row.args_json == {"q": "a\ufffdbc", "k\ufffd": ["\ufffd"]}

    approve = {"user_id": str(world.user.id), "session_id": "s\ud800", "turn_id": "t\u0000",
               "pending_id": str(uuid.uuid4()), "call_id": str(uuid.uuid4()), "decision": "approve"}
    raw = json.dumps(approve).replace("\\\\u", "\\u").encode()
    headers = broker_signing.headers(SECRET, approve["call_id"], raw)
    refused = client.post("/internal/tool-connectors/approve", content=raw,
                          headers={"Content-Type": "application/json", **headers})
    assert refused.status_code == 200 and refused.json()["outcome"] == "refused"
    deep_body = {**_body(world, sid, world.turn(sid)), "args": {"a": "X"}}
    deep = json.dumps(deep_body).replace('"X"', "[" * 60_000 + "]" * 60_000).encode()
    assert _post_raw(client, deep, deep_body["call_id"]).status_code == 422 and len(world.mcp.calls) == 1


def _post_raw(client, raw: bytes, call_id: str):
    headers = broker_signing.headers(SECRET, call_id, raw)
    return client.post(CALL, content=raw, headers={"Content-Type": "application/json", **headers})


def test_a_session_that_does_not_hold_the_connection_is_refused(client, world, secret):
    other = world.chat(active=[str(uuid.uuid4())])
    answer = _post(client, _body(world, other, world.turn(other))).json()
    assert (answer["outcome"], answer["code"]) == ("refused", "connector_not_active")
    assert world.mcp.calls == []


def test_connection_active_in_session_reads_the_state_list(db, world):
    sid = world.chat(active=[str(world.conn.id), "something-else"])
    assert broker_checks.connection_active_in_session(db, sid, world.conn.id)
    assert not broker_checks.connection_active_in_session(db, sid, uuid.uuid4())
    assert not broker_checks.connection_active_in_session(db, world.chat(active=[]), world.conn.id)
    assert not broker_checks.connection_active_in_session(db, "no-such-chat", world.conn.id)


async def test_the_worker_client_end_to_end(fastapi_app, world, secret, monkeypatch):
    monkeypatch.setattr(broker_client, "_transport", lambda: httpx.ASGITransport(app=fastapi_app))
    monkeypatch.setattr(settings, "tool_broker_url", "http://back")
    sid = world.chat()
    turn = world.turn(sid)
    call_id = uuid.uuid4()
    read = await broker_client.broker_call(user_id=world.user.id, session_id=sid, turn_id=turn,
                                           connection_id=world.conn.id, tool=world.name("read_doc"),
                                           args={"q": 1}, call_id=call_id)
    assert read["outcome"] == "ok" and "<untrusted_tool_result" in read["result"]
    card = await broker_client.broker_call(user_id=world.user.id, session_id=sid, turn_id=turn,
                                           connection_id=world.conn.id, tool=world.name("add_doc"),
                                           args={"title": "x"}, call_id=uuid.uuid4())
    assert card["outcome"] == "needs_approval"
    done = await broker_client.broker_approve(user_id=world.user.id, session_id=sid, turn_id=world.turn(sid),
                                              pending_id=card["pending"]["id"], call_id=uuid.uuid4(),
                                              decision="approve")
    assert done["outcome"] == "ok" and [c["name"] for c in world.mcp.calls] == ["read_doc", "add_doc"]
    for answer in (read, card, done):
        assert not any(s in json.dumps(answer) for s in SECRETS)

    monkeypatch.setattr(settings, "tool_broker_secret", None)
    assert not broker_client.available()
    off = await broker_client.broker_call(user_id=world.user.id, session_id=sid, turn_id=turn,
                                          connection_id=world.conn.id, tool=world.name("read_doc"), args={},
                                          call_id=uuid.uuid4())
    assert off["outcome"] == "unavailable" and len(world.mcp.calls) == 2


async def test_the_client_retries_a_lost_answer_with_the_same_call_id(monkeypatch, secret):
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers[broker_signing.CALL_ID_HEADER])
        if len(seen) == 1:
            raise httpx.ReadTimeout("lost")
        return httpx.Response(200, json={"outcome": "outcome_unknown", "code": "outcome_unknown"})

    monkeypatch.setattr(broker_client, "_transport", lambda: httpx.MockTransport(handler))
    answer = await broker_client.broker_call(user_id=uuid.uuid4(), session_id="s", turn_id="t",
                                             connection_id=uuid.uuid4(), tool="x__y", args={}, call_id="c-1")
    assert answer["outcome"] == "outcome_unknown" and seen == ["c-1", "c-1"]
