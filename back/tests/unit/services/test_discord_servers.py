"""Discord servers: which channels the bot may post in, and a message sent at most once."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.config import settings
from app.services.coded_http_error import CodedHTTPException
from app.services.discord_servers import api, connect, publish

GUILD, BOT = "100", "900"


@pytest.fixture
def discord(monkeypatch):
    """Discord answered by ``state.handler``; every request kept in ``state.seen``."""
    state = SimpleNamespace(seen=[], handler=None)

    def answer(request: httpx.Request) -> httpx.Response:
        state.seen.append(request)
        return state.handler(request)

    for name in ("discord_client_id", "discord_client_secret", "discord_bot_token"):
        monkeypatch.setattr(settings, name, BOT)
    monkeypatch.setattr(api, "transport", lambda: httpx.MockTransport(answer))
    return state


def _row(**over):
    return SimpleNamespace(**{"id": "c1", "platform": "discord", "platform_user_id": GUILD, "token_status": "valid",
                              "platform_auth_meta": "{}", **over})


DB = SimpleNamespace(commit=lambda: None)


def _channel(cid, name, kind=0, overwrites=(), **over):
    return {"id": cid, "name": name, "type": kind, "position": int(cid), "permission_overwrites": list(overwrites), **over}


def test_channels_are_the_ones_the_bot_may_post_in(discord):
    can = str(connect.NEEDED)
    deny_all = {"id": GUILD, "allow": "0", "deny": can}
    channels = [
        _channel("1", "Group", 4),
        _channel("2", "general", parent_id="1"),
        _channel("3", "voice", 2),
        _channel("4", "news", 5),
        _channel("5", "staff", overwrites=[deny_all]),
        _channel("6", "bots", overwrites=[deny_all, {"id": BOT, "allow": can, "deny": "0"}]),
        _channel("7", "forum", 15),
    ]
    roles = [{"id": GUILD, "permissions": can}]
    discord.handler = lambda r: httpx.Response(200, json=(
        roles if r.url.path.endswith("/roles") else channels if r.url.path.endswith("/channels")
        else {"user": {"id": BOT}, "roles": []}))

    found = asyncio.run(connect.list_channels(DB, _row()))

    assert [(c["value"], c["label"], c["detail"]) for c in found] == [
        ("4", "#news", None), ("6", "#bots", None), ("2", "#general", "Group")]


def test_a_removed_bot_revokes_the_connection(discord):
    discord.handler = lambda r: httpx.Response(404, json={"code": api.UNKNOWN_GUILD})
    row = _row()
    with pytest.raises(CodedHTTPException) as refused:
        asyncio.run(connect.list_channels(DB, row))
    assert (refused.value.status_code, refused.value.code, row.token_status) == (401, "discord_bot_removed", "revoked")


def test_another_servers_channel_is_refused(discord):
    discord.handler = lambda r: httpx.Response(200, json={"id": "5", "type": 0, "guild_id": "999"})
    with pytest.raises(CodedHTTPException) as refused:
        asyncio.run(publish._require_own_channel(DB, _row(), "5"))
    assert refused.value.code == "discord_channel_not_on_server"


def test_a_lost_answer_is_asked_once_more_under_the_same_nonce(discord):
    def handler(request):
        if len(discord.seen) == 1:
            raise httpx.ReadTimeout("lost")
        return httpx.Response(200, json={"id": "77"})

    discord.handler = handler
    sent = asyncio.run(publish._send(DB, _row(), "5", {"content": "hi", "nonce": "n1", "enforce_nonce": True}, {}))
    assert sent == "77"
    assert [json.loads(r.content)["nonce"] for r in discord.seen] == ["n1", "n1"]


def test_two_lost_answers_end_the_part_unknown(discord):
    def handler(request):
        raise httpx.ReadTimeout("lost")

    discord.handler = handler
    with pytest.raises(CodedHTTPException) as refused:
        asyncio.run(publish._send(DB, _row(), "5", {"content": "hi"}, {}))
    assert refused.value.code == "discord_outcome_unknown"
    assert len(discord.seen) == 2


def test_a_channel_closed_to_the_bot_keeps_the_connection(discord):
    discord.handler = lambda r: (httpx.Response(200, json={"id": GUILD}) if r.method == "GET"
                                 else httpx.Response(403, json={"code": api.MISSING_PERMISSIONS}))
    row = _row()
    with pytest.raises(CodedHTTPException) as refused:
        asyncio.run(publish._send(DB, row, "5", {"content": "hi"}, {}))
    assert (refused.value.code, row.token_status) == ("discord_channel_forbidden", "valid")


@pytest.mark.parametrize("value, ids", [("12:34", ("12", "34")), ("12", None), ("a:b", None), (None, None)])
def test_post_id(value, ids):
    assert publish.parse_post_id(value) == ids
