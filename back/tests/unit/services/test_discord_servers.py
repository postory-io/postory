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
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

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


# --------------------------------------------------------------------------- #
# A send whose outcome nobody knows, across tries (the memory's ``sending_at``)
# --------------------------------------------------------------------------- #
class Killed(BaseException):
    """The worker process is gone mid-send: nothing after it runs."""


@pytest.fixture
def delivery(discord, fake_redis, monkeypatch):  # noqa: F811
    """One part published again and again: ``delivery.answers`` are the POSTs' answers in order."""
    state = SimpleNamespace(now=1_000_000.0, answers=[], posts=[])

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"id": "5", "type": 0, "guild_id": GUILD})
        state.posts.append(json.loads(request.content)["nonce"])
        answer = state.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def run():
        return asyncio.run(publish.publish_to_discord(
            DB, user_id="u", connection_id="c1", text="hi", post_id=None, delivery_post_id="p", reply_to=None,
            media_ids=None, channel_id="5"))

    def fails(code):
        with pytest.raises(CodedHTTPException) as refused:
            run()
        assert refused.value.code == code

    def killed():
        state.answers.append(Killed())
        with pytest.raises(Killed):
            run()

    state.run, state.fails, state.killed = run, fails, killed
    discord.handler = handler
    monkeypatch.setattr(publish, "time", SimpleNamespace(time=lambda: state.now))
    monkeypatch.setattr(publish, "_connection", lambda *_a: _row())
    monkeypatch.setattr("app.services.publish.media_selection.load_publish_media", lambda *_a, **_k: [])
    monkeypatch.setattr("app.services.connectors.instagram_publish.part_in_flight",
                        lambda *_a, **_k: ("sp:1#0", frozenset()))
    return state


SENT = {"id": "77"}


def _limited(retry_after=60):
    return httpx.Response(429, json={"retry_after": retry_after})


def test_a_retry_long_after_a_killed_send_is_unknown_and_sends_nothing(delivery):
    delivery.killed()
    delivery.now += publish.NONCE_SECONDS + 1
    delivery.fails("discord_outcome_unknown")
    assert len(delivery.posts) == 1


def test_a_retry_soon_after_a_killed_send_goes_under_the_same_nonce(delivery):
    delivery.killed()
    delivery.now += 180  # the first retry after a soft time limit in mid-send
    delivery.answers.append(httpx.Response(200, json=SENT))
    assert delivery.run()["post_id"] == "5:77"
    assert len(delivery.posts) == 2 and len(set(delivery.posts)) == 1


def test_repeated_kills_count_from_the_first_send(delivery):
    delivery.killed()
    for _ in range(2):
        delivery.now += 100
        delivery.killed()
    delivery.now += 100  # 5 minutes after the first, 100 s after the last
    delivery.fails("discord_outcome_unknown")
    assert len(delivery.posts) == 3


@pytest.mark.parametrize("refusal, code", [
    (_limited(), "discord_rate_limited"),
    (httpx.Response(503), "discord_unavailable"),
    (httpx.Response(400, json={"code": 50035}), "discord_refused"),
    (httpx.ConnectError("no route"), "discord_unavailable"),
])
def test_a_refused_send_leaves_nothing_behind(delivery, refusal, code):
    delivery.answers.append(refusal)
    delivery.fails(code)
    delivery.now += 1800  # the last retry's wait
    delivery.answers.append(httpx.Response(200, json=SENT))
    assert delivery.run()["post_id"] == "5:77"


def test_three_short_rate_limits_leave_nothing_behind(delivery):
    delivery.answers += [_limited(0.01) for _ in range(3)]
    delivery.fails("discord_rate_limited")
    delivery.now += 1800
    delivery.answers.append(httpx.Response(200, json=SENT))
    assert delivery.run()["post_id"] == "5:77"


def test_a_refusal_after_a_lost_answer_does_not_clear_it(delivery):
    delivery.answers += [httpx.ReadTimeout("lost"), _limited()]
    delivery.fails("discord_rate_limited")
    delivery.now += publish.NONCE_SECONDS + 1
    delivery.fails("discord_outcome_unknown")
    assert len(delivery.posts) == 2


@pytest.mark.parametrize("answer", [httpx.ConnectError("no route"), httpx.Response(503)])
def test_a_retry_that_reached_nothing_keeps_the_killed_send(delivery, answer):
    delivery.killed()
    delivery.now += 100
    delivery.answers.append(answer)
    delivery.fails("discord_unavailable")
    delivery.now += 200
    delivery.fails("discord_outcome_unknown")
    assert len(delivery.posts) == 2


def test_the_age_is_read_again_right_before_the_send(delivery, monkeypatch):
    """The files and the channel read take time of their own."""
    delivery.killed()
    delivery.now += publish.NONCE_SECONDS - 5

    async def slow(*_a):
        delivery.now += 10

    monkeypatch.setattr(publish, "_require_own_channel", slow)
    delivery.fails("discord_outcome_unknown")
    assert len(delivery.posts) == 1


def test_a_sent_part_is_never_sent_again(delivery):
    delivery.answers.append(httpx.Response(200, json=SENT))
    first = delivery.run()
    delivery.now += 3600
    assert delivery.run() == first
    assert len(delivery.posts) == 1
