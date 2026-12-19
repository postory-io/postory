"""``generate_voice``: the voice of a video's hero, by the user's own connected ElevenLabs or MiniMax.

What these pin: which service is picked and what is answered when none is ready; a token that makes one voice once, however
often it is sent; the words of a service's refusal. No service is called.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.mcp import voice_sample_ops as ops
from app.mcp.errors import McpFailure
from app.mcp.widgets.payloads_voice import voice_payload
from app.services.tool_connectors import broker

pytestmark = pytest.mark.unit

WORDS = {
    "description": "Woman, about 25, warm and bright, an easy pace",
    "text": "Okay, honestly, I did not believe in these serums at all. But after three weeks my skin looks more even.",
    "language": "en-US",
}


def _conn(service: str, **over):
    tool = {"name": ops.SERVICES[service].tool, "policy": over.pop("policy", "ask")}
    return SimpleNamespace(**{"id": uuid.uuid4(), "is_enabled": True, "status": "connected", "tools_snapshot": [tool], **over})


@pytest.fixture
def account(monkeypatch):
    """A caller whose two connections the test sets; the confirm store is a dict."""
    mine: dict = {"elevenlabs": None, "minimax": None}
    monkeypatch.setattr(ops, "_session", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(ops, "require_writer", lambda db, caller: SimpleNamespace(id=uuid.uuid4()))
    monkeypatch.setattr(ops, "_connections", lambda db, user_id: mine)
    return mine


@pytest.mark.parametrize("over, state", [
    ({}, "ready"), ({"is_enabled": False}, "disabled"), ({"status": "reconnect"}, "reconnect"),
    ({"status": "something new"}, "error"), ({"tools_snapshot": []}, "review"), ({"policy": "off"}, "tool_off"),
])
def test_what_a_connection_needs_before_it_makes_a_voice(over, state):
    assert ops._state(_conn("minimax", **over), ops.SERVICES["minimax"]) == state


def test_with_no_service_connected_the_answer_is_where_to_connect_one_and_no_confirmation(account):
    body = ops.quote(SimpleNamespace(), dict(WORDS))
    assert body["status"] == "connect_needed" and "confirmation_token" not in body
    assert [(s["service"], s["state"]) for s in body["services"]] == [
        ("elevenlabs", "not_connected"), ("minimax", "not_connected")]
    assert all(s["connect_url"].endswith(f"/settings/connectors?connect={s['service']}") for s in body["services"])
    card = voice_payload("generate_voice", body, None)
    assert card["mode"] == "connect" and all(s["link"] for s in card["services"])


def test_a_service_the_user_named_is_never_swapped_for_the_other(account):
    account["elevenlabs"] = _conn("elevenlabs")
    body = ops.quote(SimpleNamespace(), {**WORDS, "service": "minimax"})
    assert body["status"] == "connect_needed"
    assert {s["service"]: s["state"] for s in body["services"]} == {"elevenlabs": "ready", "minimax": "not_connected"}


def test_words_missing_are_named_before_anything_is_read():
    with pytest.raises(McpFailure) as said:
        ops.quote(SimpleNamespace(), {"description": "warm"})
    assert "text, language" in str(said.value)


def test_the_language_goes_as_its_iso_code_alone():
    assert ops._clean(WORDS)["language"] == "en" and ops._clean({"language": "pt_BR"})["language"] == "pt"


def test_one_token_is_one_call_for_one_connection():
    grant = uuid.uuid4()
    assert ops.key_for("t", grant) == ops.key_for("t", grant)
    assert len({ops.key_for("t", grant), ops.key_for("t", uuid.uuid4()), ops.key_for("u", grant)}) == 3


def test_a_card_holds_only_the_confirmation_its_own_button_spends():
    body = {"status": "quote", "service_name": "MiniMax", "description": "warm", "text": "Hi", "samples": 1,
            "takes_seconds": 15, "confirmation_token": "tok", "expires_in": 600}
    card = voice_payload("generate_voice", body, None)
    assert card["mode"] == "quote" and card["start"]["tool"] == "generate_voice" and card["start"]["token"] == "tok"


def test_a_sample_on_a_foreign_address_is_not_played():
    row = {"asset_id": str(uuid.uuid4()), "url": "https://evil.example/a.mp3", "duration_seconds": 8.21, "fits": False}
    card = voice_payload("generate_voice", {"status": "succeeded", "service_name": "ElevenLabs", "voices": [row]}, None)
    assert card["voices"] == [{"asset_id": row["asset_id"], "duration_seconds": 8.2, "fits": False}]


SAVED = {"outcome": broker.OK, "saved_files": [
    {"asset_id": str(uuid.uuid4()), "name": "a.mp3", "url": "https://x/a.mp3", "media_type": "audio", "duration_seconds": 8.2},
    {"asset_id": str(uuid.uuid4()), "name": "b.mp3", "url": "https://x/b.mp3", "media_type": "audio", "duration_seconds": 16.4}]}


async def test_a_token_already_spent_answers_the_first_samples_and_calls_no_service(monkeypatch):
    async def never(**_kw):
        raise AssertionError("the service was called twice")

    monkeypatch.setattr(ops, "_spend", lambda caller, token, request: None)
    monkeypatch.setattr(broker, "call_confirmed", never)
    monkeypatch.setattr(broker, "confirmed_outcome",
                        lambda user_id, call_id: ("succeeded", ops.SERVICES["elevenlabs"].tool, SAVED))
    body = await ops.make(SimpleNamespace(user_id=uuid.uuid4(), grant_id=None), "tok", {})
    assert body["replayed"] is True and body["service"] == "elevenlabs"
    assert [v["fits"] for v in body["voices"]] == [True, False]


@pytest.mark.parametrize("change, code", [
    ({"user_id": "someone else"}, "confirmation_mismatch"), ({"kind": "image"}, "confirmation_mismatch"), (None, "confirmation_expired")])
def test_a_token_of_another_user_or_another_thing_makes_no_voice(monkeypatch, account, change, code):
    from app.mcp import confirm_store

    user = SimpleNamespace(id=uuid.uuid4(), token_version=0)
    record = {"kind": ops.KIND, "user_id": str(user.id), "grant_id": None, "grant_token_version": 0, "state": "approved"}
    spent = []
    monkeypatch.setattr(ops, "require_writer", lambda db, caller: user)
    monkeypatch.setattr(broker, "confirmed_outcome", lambda user_id, call_id: None)
    monkeypatch.setattr(confirm_store, "peek", lambda token: None if change is None else {**record, **change})
    monkeypatch.setattr(confirm_store, "consume", lambda token: spent.append(token))
    spend = getattr(ops._spend, "__wrapped__", ops._spend)
    with pytest.raises(McpFailure) as said:
        spend(SimpleNamespace(user_id=user.id, grant_id=None), "tok", {})
    assert said.value.code == code and not spent


@pytest.mark.parametrize("outcome, code", [
    ({"outcome": broker.OK, "is_error": True}, "voice_refused"),
    ({"outcome": broker.UNKNOWN}, "voice_unknown"),
    ({"outcome": broker.OK}, "voice_not_saved"),
    ({"outcome": "blocked", "code": "reconnect"}, "voice_service_unready"),
])
def test_a_voice_not_made_says_why(outcome, code):
    with pytest.raises(McpFailure) as said:
        ops._answer("minimax", outcome, "insufficient balance")
    assert said.value.code == code and "MiniMax" in str(said.value)
