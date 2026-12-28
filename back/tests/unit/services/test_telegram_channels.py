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


# --------------------------------------------------------------------------- #
# A video's cover picture (``thumbnail_media_id``): ``cover`` on part 1's first video
# --------------------------------------------------------------------------- #

COVER_ID = str(uuid.uuid4())


def _item(kind: str, mime: str, key: str):
    return SimpleNamespace(id=uuid.uuid4(), r2_key=key, media_type=kind, mime_type=mime, file_size=1000,
                           alt_text=None, file_name=None, duration_seconds=None)


@pytest.fixture()
def media_part(one_text_part, monkeypatch):
    """Part 1 with the media a test sets, the user's library answering ``state["cover"]``
    (None: deleted), each Telegram call kept as (method, form, file names)."""
    import app.services.networks.cover_file as cover_file
    import app.services.r2_storage as r2_storage
    from app.services.publish import media_selection

    state: dict = {"media": [], "cover": _item("image", "image/jpeg", "cover-key"), "looked": [], "calls": []}
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **k: list(state["media"]))
    monkeypatch.setattr(r2_storage, "download_fileobj", lambda key, handle: handle.write(key.encode()))
    monkeypatch.setattr(cover_file, "cover_asset",
                        lambda db, user_id, asset_id: state["looked"].append(asset_id) or state["cover"])

    async def call(method, *, data=None, files=None, json=None, **kwargs):
        sent = {}
        for name, (_fname, handle, _mime) in (files or {}).items():
            handle.seek(0)
            sent[name] = handle.read().decode()
        state["calls"].append((method, data or json, sent))
        count = len(__import__("json").loads(data["media"])) if data and "media" in data else 1
        result = [{"message_id": 50 + i} for i in range(count)] if method == "sendMediaGroup" else {"message_id": 50}
        return api.Reply(status=200, ok=True, result=result)

    monkeypatch.setattr(api, "call", call)
    return state


async def _publish_media(cover=COVER_ID, text="Hi"):
    return await publish.publish_to_telegram(
        MagicMock(), user_id=uuid.uuid4(), connection_id=uuid.uuid4(), text=text, post_id=uuid.uuid4(),
        delivery_post_id="d1", reply_to=None, media_ids=None, cover_media_id=cover,
    )


async def test_a_single_videos_cover_goes_up_beside_it(media_part):
    media_part["media"] = [_item("video", "video/mp4", "video-key")]
    await _publish_media()
    [(method, form, files)] = media_part["calls"]
    assert method == "sendVideo"
    assert form["cover"] == "attach://cover" and form["supports_streaming"] == "true"
    assert files == {"video": "video-key", "cover": "cover-key"}


async def test_an_albums_first_video_takes_the_cover(media_part):
    import json

    media_part["media"] = [_item("image", "image/jpeg", "photo-key"), _item("video", "video/mp4", "v1"),
                           _item("video", "video/mp4", "v2")]
    await _publish_media()
    [(method, form, files)] = media_part["calls"]
    entries = json.loads(form["media"])
    assert method == "sendMediaGroup"
    assert [e.get("cover") for e in entries] == [None, "attach://cover", None]
    assert files["cover"] == "cover-key"


async def test_no_cover_set_sends_the_video_as_before(media_part):
    media_part["media"] = [_item("video", "video/mp4", "video-key")]
    await _publish_media(cover=None)
    [(_method, form, files)] = media_part["calls"]
    assert "cover" not in form and files == {"video": "video-key"}
    assert media_part["looked"] == []


async def test_a_photo_post_never_sends_a_cover(media_part):
    media_part["media"] = [_item("image", "image/jpeg", "photo-key")]
    await _publish_media()
    [(method, form, files)] = media_part["calls"]
    assert method == "sendPhoto" and "cover" not in form and files == {"photo": "photo-key"}
    assert media_part["looked"] == []


async def test_a_deleted_cover_refuses_before_any_call(media_part):
    from fastapi import HTTPException

    from app.services import publish_failure_codes as failure_codes

    media_part["media"] = [_item("video", "video/mp4", "video-key")]
    media_part["cover"] = None
    with pytest.raises(HTTPException) as refused:
        await _publish_media()
    assert refused.value.status_code == 400 and "no longer in your media library" in refused.value.detail
    assert refused.value.failure_code == failure_codes.MEDIA_UNAVAILABLE
    assert media_part["calls"] == []


async def test_a_cover_lost_after_the_media_went_out_never_stops_the_part(media_part, monkeypatch):
    """The media went out, its long text did not: the retry sends the text, the cover no longer needed."""
    media_part["media"] = [_item("video", "video/mp4", "video-key")]
    real = api.call

    async def text_fails(method, **kwargs):
        if method == "sendMessage":
            return api.Reply(status=502, ok=False, error_code=502, description="Bad Gateway")
        return await real(method, **kwargs)

    monkeypatch.setattr(api, "call", text_fails)
    long_text = "x" * 1500  # over a caption: its own message after the video
    with pytest.raises(CodedHTTPException):
        await _publish_media(text=long_text)
    media_part["cover"] = None
    monkeypatch.setattr(api, "call", real)
    result = await _publish_media(text=long_text)
    assert [m for m, _f, _s in media_part["calls"]] == ["sendVideo", "sendMessage"]
    assert result["post_id"] == "50,50t"


@pytest.mark.parametrize("is_first, sent", [(True, COVER_ID), (False, None)], ids=["first-part", "later-part"])
async def test_the_provider_passes_the_cover_on_part_one_only(monkeypatch, is_first, sent):
    import app.services.telegram_channels.publish as connector
    from app.services.networks.base import PartRequest
    from app.services.networks.telegram import PROVIDER

    seen: dict = {}

    async def fake(db, **kwargs):
        seen.update(kwargs)
        return {"post_id": "1t", "permalink": None}

    monkeypatch.setattr(connector, "publish_to_telegram", fake)
    await PROVIDER.publish_part(MagicMock(), PartRequest(
        user_id=uuid.uuid4(), connection_id=uuid.uuid4(), text="Hi", post_id=uuid.uuid4(), media_ids=None,
        reply_to=None, is_first=is_first,
        settings={"network_settings": {"thumbnail_media_id": COVER_ID, "silent": True}}))
    assert seen["cover_media_id"] == sent and seen["silent"] is True
