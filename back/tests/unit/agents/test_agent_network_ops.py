"""The keyless agent-worker's network calls run in ``back`` (``services/agent_network_ops``): a Discord server's
channels and Pinterest boards read, a board made, a sent post edited — signed, allowlisted, as the user named."""

import uuid

import httpx
import pytest

from app.agents.graph.agent_v2 import post_link_adapters
from app.agents.graph.pipeline import schedule_settings
from app.agents.tools import account_data
from app.config import settings
from app.services import agent_network_ops as ops
from app.services.tool_connectors import broker_signing

pytestmark = pytest.mark.db
SECRET = "test-broker-secret-0123456789"


@pytest.fixture()
def worker(client, monkeypatch):
    """This process as the keyless worker; what it asks is answered by the app, where the key is."""
    role = {"keyless": True}
    asked = []

    def back(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        role["keyless"] = False
        try:
            answer = client.post(request.url.path, content=request.content, headers=dict(request.headers))
        finally:
            role["keyless"] = True
        return httpx.Response(answer.status_code, content=answer.content, request=request)

    monkeypatch.setattr(settings, "tool_broker_secret", SECRET)
    monkeypatch.setattr(ops, "keyless", lambda: role["keyless"])
    monkeypatch.setattr(ops, "_transport", lambda: httpx.MockTransport(back))
    return asked


def test_only_a_worker_without_the_key_asks(monkeypatch):
    monkeypatch.setattr(settings, "service_role", "agent-worker")
    monkeypatch.setattr(settings, "token_encryption_key", None)
    assert ops.keyless()
    monkeypatch.setattr(settings, "token_encryption_key", "k")
    assert not ops.keyless()


async def test_the_choices_are_read_by_back_as_the_user(worker, monkeypatch):
    seen = []

    async def read(user_id, ids):
        seen.append((str(user_id), ids))
        return {ids[0]: [{"value": "1", "label": "news"}], ids[1]: None}

    here = schedule_settings._read_choices_here
    monkeypatch.setattr(schedule_settings, "read_account_choices", read)
    user, ids = uuid.uuid4(), ["a", "b"]
    assert await here(user, ids) == {"a": [{"value": "1", "label": "news"}], "b": None}
    assert seen == [(str(user), ids)]


async def test_a_read_back_cannot_answer_is_unread_never_the_turns_end(monkeypatch):
    monkeypatch.setattr(ops, "keyless", lambda: True)
    monkeypatch.setattr(settings, "tool_broker_secret", None)
    assert await schedule_settings._read_choices_here(uuid.uuid4(), ["a"]) == {"a": None}


async def test_a_refusal_comes_back_as_itself(worker):
    caller = account_data.chat_caller({"_user_id": uuid.uuid4()})
    with pytest.raises(account_data.AccountDataError) as made:
        await account_data.run_op("create_account_choice", caller, connection_id=str(uuid.uuid4()),
                                  field="board_id", name="Recipes")
    assert made.value.code and made.value.code != "internal_error"
    assert len(worker) == 1


def test_an_edit_runs_in_back(worker, monkeypatch):
    from app.mcp import published_post_ops
    from app.mcp.errors import McpFailure

    caller, post, delivery = account_data.chat_caller({"_user_id": uuid.uuid4()}), uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(published_post_ops, "edit", lambda c, p, d, t: {"status": "edited", "by": str(c.user_id),
                                                                        "post_id": p, "delivery": d, "text": t})
    args = {"post_id": str(post), "delivery_id": str(delivery), "text": "new"}
    assert ops.ask(ops.EDIT_POST, caller.user_id, args) == {
        "status": "edited", "by": str(caller.user_id), "post_id": str(post), "delivery": str(delivery), "text": "new"}

    def refuse(*_):
        raise McpFailure("no", code="not_editable", deliveries=[{"id": "1"}])

    monkeypatch.setattr(published_post_ops, "edit", refuse)
    with pytest.raises(ops.Refused) as refused:
        ops.ask(ops.EDIT_POST, caller.user_id, args)
    assert (refused.value.code, refused.value.fields["deliveries"]) == ("not_editable", [{"id": "1"}])
    assert post_link_adapters.EditRefused is post_link_adapters._Refused


def test_the_gate(client, monkeypatch):
    import json

    monkeypatch.setattr(settings, "tool_broker_secret", SECRET)

    def post(op, secret=SECRET):
        call_id = str(uuid.uuid4())
        body = json.dumps({"op": op, "user_id": str(uuid.uuid4()), "call_id": call_id, "args": {}}).encode()
        return client.post(ops.PATH, content=body, headers=broker_signing.headers(secret, call_id, body)).status_code

    assert client.post(ops.PATH, json={}).status_code == 401
    assert post(ops.READ_CHOICES, "another") == 401
    assert post("delete_feed") == 422
