"""Telegram channels and groups through Postory's bot:
the id a published part keeps, a part sent at most once, the bot's rights, the
connect token and the webhook's group messages."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.coded_http_error import CodedHTTPException
from app.services.telegram_channels import api, connect, publish
from app.services.telegram_channels.rules import collect_telegram_media_issues
from tests.support.fakes.redis import fake_redis  # noqa: F401 (fixture)


def test_post_id_round_trips_every_shape():
    assert publish.encode_post_id([41], 0, "t") == "41t"
    assert publish.encode_post_id([43, 44, 45], 0, "c") == "43c,44,45"
    assert publish.encode_post_id([46, 47, 48], 2, "t") == "46,47,48t"
    assert publish.parse_post_id("43c,44,45") == ([43, 44, 45], (43, "c"))
    assert publish.parse_post_id("46,47,48t") == ([46, 47, 48], (48, "t"))
    assert publish.parse_post_id(None) == ([], None)


def test_message_link_by_chat_kind():
    public = SimpleNamespace(platform_username="news", platform_user_id="-1001234")
    private = SimpleNamespace(platform_username=None, platform_user_id="-1001234")
    basic_group = SimpleNamespace(platform_username=None, platform_user_id="-4567")
    assert publish.message_link(public, 7) == "https://t.me/news/7"
    assert publish.message_link(private, 7) == "https://t.me/c/1234/7"
    assert publish.message_link(basic_group, 7) is None


def test_the_bot_may_post_only_with_its_rights():
    assert api.can_post({"status": "administrator", "can_post_messages": True}, "channel")
    assert not api.can_post({"status": "administrator", "can_post_messages": False}, "channel")
    assert not api.can_post({"status": "member"}, "channel")
    assert api.can_post({"status": "member"}, "supergroup")
    assert api.can_post({"status": "restricted", "is_member": True, "can_send_messages": True}, "group")
    assert not api.can_post({"status": "restricted", "is_member": True, "can_send_messages": False}, "group")
    assert not api.can_post({"status": "left"}, "group")


def test_media_rules_ten_items_or_one_gif_alone():
    photo = SimpleNamespace(mime_type="image/jpeg")
    gif = SimpleNamespace(mime_type="image/gif")
    assert collect_telegram_media_issues([photo] * 10) == []
    assert [i.code for i in collect_telegram_media_issues([photo] * 11)] == ["too_many_media"]
    assert [i.code for i in collect_telegram_media_issues([gif, photo])] == ["gif_not_combinable"]
    assert collect_telegram_media_issues([gif]) == []


def test_connect_links_carry_the_token_where_telegram_returns_it():
    channel = connect.links("postory_bot", "tok", "channel")
    assert channel["start_link"] == "https://t.me/postory_bot?start=tok"
    assert channel["add_link"].startswith("https://t.me/postory_bot?startchannel&admin=post_messages")
    group = connect.links("postory_bot", "tok", "group")
    # A group starts in the bot too: the code that confirms it goes to that private chat.
    assert group["start_link"] == "https://t.me/postory_bot?start=tok"
    assert group["add_link"].startswith("https://t.me/postory_bot?startgroup=tok&admin=")


def test_connect_token_is_read_only_by_its_user(fake_redis):  # noqa: F811
    owner = uuid.uuid4()
    token = connect.issue(owner, "group")
    assert connect.status_of(token, owner)["state"] == "waiting"
    assert connect.status_of(token, uuid.uuid4()) is None
    assert connect.status_of("unknown", owner) is None


async def test_a_group_message_is_never_the_notification_links(fake_redis, monkeypatch):  # noqa: F811
    called = []

    async def no_call(*args, **kwargs):
        called.append(args)

    monkeypatch.setattr(api, "call", no_call)
    message = {"message_id": 5, "chat": {"id": -100, "type": "supergroup"}, "from": {"id": 9}, "text": "hello"}
    assert await connect.handle_update(MagicMock(), {"message": message}) is True
    start = {**message, "text": "/start", "entities": [{"type": "bot_command", "offset": 0, "length": 6}]}
    assert await connect.handle_update(MagicMock(), {"message": start}) is True
    assert called == []


# --------------------------------------------------------------------------- #
# A part goes out at most once
# --------------------------------------------------------------------------- #


@pytest.fixture()
def one_text_part(fake_redis, monkeypatch):  # noqa: F811
    """A text part of a delivery in flight, its sends counted."""
    from app.services.connectors import instagram_publish
    from app.services.publish import media_selection

    connection = SimpleNamespace(id=uuid.uuid4(), platform_user_id="-1001234", platform_username="news",
                                 token_status="valid")
    monkeypatch.setattr(api, "configured", lambda: True)
    monkeypatch.setattr(publish, "_connection", lambda db, user_id, connection_id: connection)
    monkeypatch.setattr(instagram_publish, "part_in_flight", lambda db, cid, post_id=None: ("sp:1#0", frozenset()))
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **k: [])
    sends: list[tuple[str, dict]] = []
    return connection, sends


async def _publish(text="Hello"):
    return await publish.publish_to_telegram(
        MagicMock(), user_id=uuid.uuid4(), connection_id=uuid.uuid4(), text=text, post_id=None,
        delivery_post_id="d1", reply_to=None, media_ids=None,
    )


async def test_a_retried_part_returns_what_went_out(one_text_part, monkeypatch):
    _, sends = one_text_part

    async def ok(method, *, json=None, **kwargs):
        sends.append((method, json))
        return api.Reply(status=200, ok=True, result={"message_id": 41})

    monkeypatch.setattr(api, "call", ok)
    first = await _publish()
    again = await _publish()
    assert first == again == {"post_id": "41t", "permalink": "https://t.me/news/41"}
    assert [m for m, _ in sends] == ["sendMessage"]
    assert sends[0][1]["chat_id"] == -1001234


async def test_an_unanswered_send_is_never_sent_again(one_text_part, monkeypatch):
    _, sends = one_text_part

    async def timed_out(method, **kwargs):
        sends.append((method, kwargs))
        raise api.Unreachable(method, "read timeout", maybe_sent=True)

    monkeypatch.setattr(api, "call", timed_out)
    for _ in range(2):
        with pytest.raises(CodedHTTPException) as refused:
            await _publish()
        assert refused.value.status_code == 409
        assert refused.value.code == "telegram_outcome_unknown"
    assert len(sends) == 1


async def test_a_send_that_never_left_is_retried(one_text_part, monkeypatch):
    _, sends = one_text_part
    replies = iter([api.Unreachable("sendMessage", "connect refused", maybe_sent=False),
                    api.Reply(status=200, ok=True, result={"message_id": 42})])

    async def flaky(method, **kwargs):
        sends.append((method, kwargs))
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(api, "call", flaky)
    with pytest.raises(CodedHTTPException) as unreachable:
        await _publish()
    assert unreachable.value.status_code == 502
    assert (await _publish())["post_id"] == "42t"
    assert len(sends) == 2


async def test_a_removed_bot_asks_for_a_reconnect(one_text_part, monkeypatch):
    connection, _ = one_text_part

    async def forbidden(method, **kwargs):
        return api.Reply(status=403, ok=False, error_code=403, description="Forbidden: bot is not a member")

    monkeypatch.setattr(api, "call", forbidden)
    with pytest.raises(CodedHTTPException) as refused:
        await _publish()
    assert refused.value.status_code == 401
    assert refused.value.code == "telegram_bot_removed"
    assert connection.token_status == "revoked"
