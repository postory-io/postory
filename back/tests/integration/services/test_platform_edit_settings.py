"""Editing a published post keeps the network settings it went out with (``platform_edit``):
Telegram's edit makes the link preview anew, so it says again whether there is one. The
networks whose edit needs no setting take the same call. Only the bots' HTTP is stubbed."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services.discord_servers import api as discord_api
from app.services.publish.platform_edit import request_platform_edit
from app.services.telegram_channels import api as telegram_api
from app.services.telegram_channels import publish as telegram_publish
from tests.factories import make_connection, make_post, make_scheduled_post, make_user

NO_PREVIEW = {"disable_link_preview": True}


@pytest.fixture()
def user(db):
    return make_user(db, is_admin=True)


@pytest.fixture()
def telegram_calls(monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def call(method, *, json=None, **_):
        calls.append((method, json))
        return telegram_api.Reply(status=200, ok=True)

    async def still_admin(db, connection):
        return False

    monkeypatch.setattr(telegram_api, "call", call)
    monkeypatch.setattr(telegram_publish, "holder_lost", still_admin)
    return calls


def _published(db, user, platform: str, pid: str, *, snapshot, stored=None, account="-1001234"):
    conn = make_connection(db, user, platform=platform, platform_user_id=account, platform_username="news")
    post = make_post(db, user, content="Old https://a.example", status="archived", social_connection_id=conn.id)
    post.per_connection_settings = {str(conn.id): stored} if stored else None
    row = make_scheduled_post(
        db, user, post, conn, status="published", platform_post_ids=[pid], platform_post_id=pid,
        published_part_count=1, published_at=datetime.now(timezone.utc), resolved_parts=snapshot,
    )
    db.commit()
    return post, row


def _part(**extra) -> list[dict]:
    return [{"text": "Old https://a.example", "media_ids": [], **extra}]


@pytest.mark.parametrize("snapshot, stored, disabled", [
    (_part(network_settings=NO_PREVIEW), None, True),
    (_part(network_settings={"disable_link_preview": False}), NO_PREVIEW, False),
    (_part(), NO_PREVIEW, False),  # a snapshot with no settings went out with the defaults
    (None, NO_PREVIEW, True),      # no snapshot: what the post stores
    (None, None, False),
])
async def test_a_telegram_edit_keeps_the_link_preview_choice(db, user, telegram_calls, snapshot, stored, disabled):
    post, row = _published(db, user, "telegram", "41t", snapshot=snapshot, stored=stored)
    await request_platform_edit(db, user, post.id, row.id, "New https://a.example")
    assert telegram_calls == [("editMessageText", {
        "chat_id": -1001234, "message_id": 41, "text": "New https://a.example",
        "link_preview_options": {"is_disabled": disabled},
    })]


async def test_a_telegram_caption_edit_says_nothing_of_a_preview(db, user, telegram_calls):
    post, row = _published(db, user, "telegram", "43c,44", snapshot=_part(network_settings=NO_PREVIEW))
    await request_platform_edit(db, user, post.id, row.id, "New caption")
    assert telegram_calls == [
        ("editMessageCaption", {"chat_id": -1001234, "message_id": 43, "caption": "New caption"})]


async def test_a_discord_edit_takes_the_same_call(db, user, monkeypatch):
    sent = []

    async def call(method, path, *, json=None, **_):
        sent.append((method, path, json["content"]))
        return discord_api.Reply(status=200, body={})

    monkeypatch.setattr(discord_api, "call", call)
    post, row = _published(db, user, "discord", "77:88", account="55", snapshot=_part(network_settings=NO_PREVIEW))
    await request_platform_edit(db, user, post.id, row.id, "New text")
    assert sent == [("PATCH", "/channels/77/messages/88", "New text")]
