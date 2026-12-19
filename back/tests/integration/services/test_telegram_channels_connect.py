"""Telegram chats: a connect never stores a row named by its
id, a disconnect makes the bot leave, and the bot's later membership updates
keep the row's name, photo and the reason it lost the chat.

Real connect code, DB and httpx clients; only Telegram's HTTP is stubbed
(respx: every unrouted call fails the test, and a client built wrong — an
unknown keyword — fails before any route is reached).
"""

from __future__ import annotations

import asyncio
import json
import re

import httpx
import pytest

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connector_revoke import revoke_connection, snapshot_connection
from app.services.telegram_channels import connect
from tests.factories import make_connection, make_user
from tests.support.fakes.http import mock_http  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

TOKEN = "123456:test-only"
BOT_ID = 123456
API = f"https://api.telegram.org/bot{TOKEN}"
CHAT = -1001234567890


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_redis):  # noqa: F811
    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr(settings, "postory_telegram_bot_token", TOKEN)
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)


def _ok(result) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def _chat_row(db, user, **meta) -> SocialConnection:
    row = make_connection(db, user, platform="telegram", platform_user_id=str(CHAT), platform_username=None,
                          access_token=f"bot:{BOT_ID}", platform_display_name="Old title",
                          platform_auth_meta=json.dumps({"chat_type": "supergroup", **meta}))
    db.commit()
    return row


# ─── disconnect ──────────────────────────────────────────────────────────────


def test_disconnecting_the_last_row_makes_the_bot_leave(db, mock_http):  # noqa: F811
    """The real path: ``connector_revoke`` swallows every error, so a client
    built wrong (``httpx.post(transport=…)``) would leave the bot in the
    chat silently — the route below would never be called."""
    user = make_user(db, is_admin=True)
    row = _chat_row(db, user)
    target = snapshot_connection(row)
    db.delete(row)
    db.commit()
    leave = mock_http.post(f"{API}/leaveChat").mock(return_value=_ok(True))
    revoke_connection(target)
    assert leave.call_count == 1
    assert json.loads(leave.calls.last.request.content) == {"chat_id": CHAT}


def test_the_bot_stays_while_another_row_names_the_chat(db, mock_http):  # noqa: F811
    first, second = make_user(db, is_admin=True), make_user(db, is_admin=True)
    _chat_row(db, first)
    row = _chat_row(db, second)
    target = snapshot_connection(row)
    db.delete(row)
    db.commit()
    leave = mock_http.post(f"{API}/leaveChat").mock(return_value=_ok(True))
    revoke_connection(target)
    assert leave.call_count == 0


# ─── connect ─────────────────────────────────────────────────────────────────


def _connect_routes(mock_http, get_chat):  # noqa: F811
    mock_http.post(f"{API}/getChat").mock(side_effect=get_chat)
    mock_http.post(f"{API}/getChatMemberCount").mock(return_value=_ok(12))
    return mock_http.post(f"{API}/sendMessage").mock(return_value=_ok({"message_id": 1}))


def _code(sent) -> str:
    """The code in the bot's last message that carries one."""
    for call in reversed(sent.calls):
        found = re.search(r"Your code: (\d{6})", json.loads(call.request.content)["text"])
        if found:
            return found.group(1)
    raise AssertionError("the bot sent no code")


async def _complete(db, user, sent):
    """Telegram's half, then the web's confirm with the code the bot sent."""
    token = connect.issue(user.id, "group")
    state = connect.load(token)
    await connect._complete(db, token, state, CHAT, 777, {"status": "administrator"}, "supergroup",
                            {"first_name": "Ann"}, known_admin=True)
    if connect.load(token)["state"] == "confirm":
        await connect.confirm(db, token, user.id, _code(sent))
    return connect.load(token)


async def test_an_unread_chat_is_read_once_more_then_named_by_its_title(db, mock_http):  # noqa: F811
    user = make_user(db, is_admin=True)
    chat = {"id": CHAT, "type": "supergroup", "title": "Postory test group"}
    get_chat = [httpx.Response(400, json={"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}),
                _ok(chat), _ok(chat)]
    sent = _connect_routes(mock_http, get_chat)
    state = await _complete(db, user, sent)
    assert state["state"] == "connected"
    row = db.query(SocialConnection).filter_by(user_id=user.id, platform="telegram").one()
    assert (row.platform_display_name, row.platform_username) == ("Postory test group", None)


async def test_a_chat_still_unread_fails_the_connect_and_stores_nothing(db, mock_http):  # noqa: F811
    user = make_user(db, is_admin=True)
    sent = _connect_routes(mock_http, [httpx.ConnectError("down"), httpx.ConnectError("down"),
                                       httpx.ConnectError("down"), httpx.ConnectError("down"),
                                       httpx.ConnectError("down"), httpx.ConnectError("down")])
    state = await _complete(db, user, sent)
    assert (state["state"], state["code"]) == ("failed", connect.CONNECT_FAILED)
    assert db.query(SocialConnection).filter_by(user_id=user.id, platform="telegram").count() == 0
    assert json.loads(sent.calls.last.request.content)["text"] == connect.SAY_FAILED[connect.CONNECT_FAILED]


# ─── the bot's membership updates ────────────────────────────────────────────


def _member_update(status: str, **chat) -> dict:
    member = {"user": {"id": BOT_ID, "is_bot": True}, "status": status}
    if status == "administrator":
        member["can_post_messages"] = True
    return {"chat": {"id": CHAT, "type": "supergroup", **chat}, "from": {"id": 777},
            "new_chat_member": member}


async def test_a_removed_bot_says_why_and_a_restored_one_refreshes_the_name(db, mock_http):  # noqa: F811
    user = make_user(db, is_admin=True)
    row = _chat_row(db, user)
    await connect._on_member_change(db, _member_update("kicked", title="New title"))
    db.refresh(row)
    assert (row.token_status, connect.lost_reason(row), row.platform_display_name) == (
        "revoked", connect.BOT_REMOVED, "New title")

    restricted = _member_update("restricted", title="New title")
    restricted["new_chat_member"].update(is_member=True, can_send_messages=False)
    row.token_status = "valid"
    db.commit()
    await connect._on_member_change(db, restricted)
    db.refresh(row)
    assert connect.lost_reason(row) == connect.LOST_BOT_CANNOT_POST

    mock_http.post(f"{API}/getChat").mock(return_value=_ok({"id": CHAT, "type": "supergroup", "title": "Renamed",
                                                            "username": "renamed_chat"}))
    await connect._on_member_change(db, _member_update("administrator", title="Renamed", username="renamed_chat"))
    db.refresh(row)
    assert (row.token_status, connect.lost_reason(row)) == ("valid", None)
    assert (row.platform_display_name, row.platform_username) == ("Renamed", "renamed_chat")
    assert "lost_reason" not in connect.meta(row)


# ─── who a connect goes to (the review of 12-19) ─────────────────────────────
#
# A connect token is a link: whoever issues it can hand it to another chat's
# admin. Telegram alone must never connect that admin's chat to the issuer.

VICTIM = 555
STALE = 111
ANONYMOUS_ADMIN_BOT = 1087968824


def _customer(db, email: str):
    """A user who claims what they connect (neither an admin nor a test user)."""
    return make_user(db, email=email, is_test_user=False, plan="pro", subscription_status="active")


def _members(mock_http, statuses: dict[int, str]):  # noqa: F811
    """``getChatMember`` by the user asked about; the bot is the channel's posting admin."""
    def answer(request):
        user_id = json.loads(request.content)["user_id"]
        if user_id == BOT_ID:
            return _ok({"user": {"id": BOT_ID}, "status": "administrator", "can_post_messages": True})
        return _ok({"user": {"id": user_id}, "status": statuses.get(user_id, "left")})
    return mock_http.post(f"{API}/getChatMember").mock(side_effect=answer)


def _channel_routes(mock_http, title="Victim news"):  # noqa: F811
    mock_http.post(f"{API}/getChat").mock(return_value=_ok({"id": CHAT, "type": "channel", "title": title}))
    mock_http.post(f"{API}/getChatMemberCount").mock(return_value=_ok(40))
    mock_http.post(f"{API}/deleteMessages").mock(return_value=_ok(True))
    return mock_http.post(f"{API}/sendMessage").mock(return_value=_ok({"message_id": 1}))


def _said(sent) -> list[tuple[int, str]]:
    return [(body["chat_id"], body["text"]) for body in (json.loads(c.request.content) for c in sent.calls)]


@pytest.fixture()
def _bot_name(monkeypatch):
    from app.services import telegram_link

    async def name(**kwargs):
        return "postory_bot"

    monkeypatch.setattr(telegram_link, "resolve_bot_username", name)


def _start(token: str, tg_user: int = VICTIM) -> dict:
    return {"message": {"message_id": 1, "chat": {"id": tg_user, "type": "private"},
                        "from": {"id": tg_user, "first_name": "Vic", "username": "vic"},
                        "text": f"/start {token}", "entities": [{"type": "bot_command", "offset": 0, "length": 6}]}}


def _bot_made_admin(adder: int = VICTIM) -> dict:
    return {"my_chat_member": {
        "chat": {"id": CHAT, "type": "channel", "title": "Victim news"},
        "from": {"id": adder, "first_name": "Vic", "username": "vic"},
        "new_chat_member": {"user": {"id": BOT_ID, "is_bot": True}, "status": "administrator",
                            "can_post_messages": True},
    }}


def _telegram_rows(db):
    db.expire_all()
    return db.query(SocialConnection).filter_by(platform="telegram", platform_user_id=str(CHAT)).all()


async def test_a_handed_token_connects_nothing_until_its_own_user_types_the_code(db, mock_http, _bot_name):  # noqa: F811
    """The issuer hands the start link to another channel's admin: the admin's
    Start and add name the issuer's account and connect nothing; only the
    issuer's own session with the code the bot sent the admin connects."""
    issuer = _customer(db, "issuer@example.com")
    other = _customer(db, "other@example.com")
    sent = _channel_routes(mock_http)
    _members(mock_http, {VICTIM: "creator"})
    token = connect.issue(issuer.id, "channel")

    assert await connect.handle_update(db, _start(token)) is True
    (to, pick), = _said(sent)
    assert to == VICTIM and "i\u2022\u2022\u2022@example.com" in pick  # the account the chat would go to

    await connect.handle_update(db, _bot_made_admin())
    assert _telegram_rows(db) == []  # Telegram alone connects nothing
    state = connect.status_of(token, issuer.id)
    assert state["state"] == "confirm"
    assert (state["chat"]["title"], state["connector"]["name"], state["connector"]["username"]) == (
        "Victim news", "Vic", "vic")
    to, held = _said(sent)[-1]
    assert to == VICTIM and "i\u2022\u2022\u2022@example.com" in held and "Victim news" in held
    code = _code(sent)
    assert code not in json.dumps(state)  # the web never reads the code back

    assert await connect.confirm(db, token, other.id, code) is None  # another account: not its token
    with pytest.raises(connect.WrongCode):
        await connect.confirm(db, token, issuer.id, "000000" if code != "000000" else "111111")
    assert _telegram_rows(db) == []

    # The honest end: the issuer is the admin and types the code.
    await connect.confirm(db, token, issuer.id, code)
    assert connect.load(token)["state"] == "connected"
    (row,) = _telegram_rows(db)
    assert row.user_id == issuer.id and connect.meta(row)["connected_by"] == VICTIM
    assert _said(sent)[-1] == (VICTIM, connect.SAY_CONNECTED.format(title="Victim news",
                                                                     account="i\u2022\u2022\u2022@example.com"))


async def test_wrong_codes_fail_the_connect_at_the_fifth(db, mock_http, _bot_name):  # noqa: F811
    issuer = _customer(db, "issuer@example.com")
    sent = _channel_routes(mock_http)
    _members(mock_http, {VICTIM: "administrator"})
    token = connect.issue(issuer.id, "channel")
    await connect.handle_update(db, _start(token))
    await connect.handle_update(db, _bot_made_admin())
    code = _code(sent)
    wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
    for left in (4, 3, 2, 1):
        with pytest.raises(connect.WrongCode) as raised:
            await connect.confirm(db, token, issuer.id, wrong)
        assert raised.value.left == left
    state = await connect.confirm(db, token, issuer.id, wrong)
    assert (state["state"], state["code"]) == ("failed", connect.CONFIRM_FAILED)
    with pytest.raises(connect.NotPending):
        await connect.confirm(db, token, issuer.id, code)
    assert _telegram_rows(db) == []


async def test_a_group_goes_to_the_one_who_started_the_bot_never_to_its_message(db, mock_http, _bot_name):  # noqa: F811
    """A group's ``/start@bot <token>`` (an anonymous admin's too) names the chat
    only: the connector is who pressed Start in the bot, checked as an admin,
    and the code goes to them in private, never to the group."""
    issuer = _customer(db, "issuer@example.com")
    sent = _channel_routes(mock_http)
    mock_http.post(f"{API}/getChat").mock(return_value=_ok({"id": CHAT, "type": "supergroup", "title": "Team"}))
    _members(mock_http, {VICTIM: "administrator"})
    command = {"message_id": 9, "chat": {"id": CHAT, "type": "supergroup", "title": "Team"},
               "from": {"id": ANONYMOUS_ADMIN_BOT, "first_name": "Group"}, "sender_chat": {"id": CHAT},
               "entities": [{"type": "bot_command", "offset": 0, "length": 18}]}

    unstarted = connect.issue(issuer.id, "group")
    await connect.handle_update(db, {"message": {**command, "text": f"/start@postory_bot {unstarted}"}})
    assert connect.load(unstarted)["code"] == connect.NOT_STARTED
    assert sent.call_count == 0

    token = connect.issue(issuer.id, "group")
    await connect.handle_update(db, _start(token))
    await connect.handle_update(db, {"message": {**command, "text": f"/start@postory_bot {token}"}})
    assert connect.load(token)["state"] == "confirm"
    assert {to for to, _ in _said(sent)} == {VICTIM}  # nothing said in the group
    await connect.confirm(db, token, issuer.id, _code(sent))
    (row,) = _telegram_rows(db)
    assert row.user_id == issuer.id and connect.meta(row)["connected_by"] == VICTIM


async def test_a_group_starter_who_is_not_its_admin_connects_nothing(db, mock_http, _bot_name):  # noqa: F811
    """The issuer presses Start themselves and gets a real admin to post the
    command: the starter is checked, not the message's sender."""
    issuer = _customer(db, "issuer@example.com")
    sent = _channel_routes(mock_http)
    _members(mock_http, {VICTIM: "administrator"})  # 999, the starter, is not
    token = connect.issue(issuer.id, "group")
    await connect.handle_update(db, _start(token, tg_user=999))
    await connect.handle_update(db, {"message": {
        "message_id": 9, "chat": {"id": CHAT, "type": "supergroup", "title": "Team"},
        "from": {"id": VICTIM, "first_name": "Vic"}, "text": f"/start@postory_bot {token}",
        "entities": [{"type": "bot_command", "offset": 0, "length": 18}]}})
    assert connect.load(token)["code"] == connect.NOT_CHAT_ADMIN
    assert _telegram_rows(db) == []
    assert all("Your code" not in text for _, text in _said(sent))


# ─── a connection that outlived its connector's admin rights ─────────────────


def _channel_row(db, user, connected_by: int) -> SocialConnection:
    row = make_connection(db, user, platform="telegram", platform_user_id=str(CHAT), platform_username=None,
                          access_token=f"bot:{BOT_ID}", platform_display_name="Victim news",
                          platform_auth_meta=json.dumps({"chat_type": "channel", "connected_by": connected_by}))
    db.commit()
    return row


async def _connect_as(db, mock_http, user, admin: int = VICTIM) -> dict:  # noqa: F811
    sent = _channel_routes(mock_http)
    token = connect.issue(user.id, "channel")
    await connect.handle_update(db, _start(token, tg_user=admin))
    await connect.handle_update(db, _bot_made_admin(adder=admin))
    return await connect.confirm(db, token, user.id, _code(sent))


@pytest.fixture()
def _sessions_table(db):
    """The ADK ``sessions`` table a disconnect scrubs (not Alembic's: absent
    from the test database; its shape as in ``test_connectors_disconnect``)."""
    from sqlalchemy import text

    db.execute(text(
        "CREATE TABLE IF NOT EXISTS sessions ("
        "app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
        "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, "
        "create_time TIMESTAMP NOT NULL, update_time TIMESTAMP NOT NULL, "
        "PRIMARY KEY (app_name, user_id, id))"
    ))
    db.flush()


async def test_a_connect_replaces_the_row_of_a_former_admin(db, mock_http, _bot_name, _sessions_table):  # noqa: F811
    former, owner = _customer(db, "former@example.com"), _customer(db, "owner@example.com")
    stale = _channel_row(db, former, connected_by=STALE)
    stale_id = stale.id
    _members(mock_http, {VICTIM: "creator", STALE: "member"})
    state = await _connect_as(db, mock_http, owner)
    assert state["state"] == "connected"
    rows = _telegram_rows(db)
    assert [(r.user_id, connect.meta(r)["connected_by"]) for r in rows] == [(owner.id, VICTIM)]
    assert db.get(SocialConnection, stale_id) is None


async def test_a_connect_leaves_a_current_admins_row_and_is_refused(db, mock_http, _bot_name):  # noqa: F811
    holder, other = _customer(db, "holder@example.com"), _customer(db, "other@example.com")
    held = _channel_row(db, holder, connected_by=STALE)
    _members(mock_http, {VICTIM: "creator", STALE: "administrator"})
    state = await _connect_as(db, mock_http, other)
    assert (state["state"], state["code"]) == ("failed", connect.ACCOUNT_TAKEN)
    (row,) = _telegram_rows(db)
    assert row.id == held.id and row.token_status == "valid"


def _publish_path(monkeypatch):
    from app.services.connectors import instagram_publish
    from app.services.publish import media_selection

    monkeypatch.setattr(instagram_publish, "part_in_flight", lambda db, cid, post_id=None: ("sp:1#0", frozenset()))
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **k: [])


async def _publish(db, row):
    from app.services.telegram_channels.publish import publish_to_telegram

    return await publish_to_telegram(db, user_id=row.user_id, connection_id=row.id, text="Hello", post_id=None,
                                     delivery_post_id="d1", reply_to=None, media_ids=None)


async def test_a_publish_through_a_former_admins_row_is_refused_and_marks_it_lost(db, mock_http, monkeypatch):  # noqa: F811
    from app.services.coded_http_error import CodedHTTPException

    _publish_path(monkeypatch)
    row = _channel_row(db, _customer(db, "former@example.com"), connected_by=STALE)
    _members(mock_http, {STALE: "left"})
    send = mock_http.post(f"{API}/sendMessage").mock(return_value=_ok({"message_id": 41}))
    with pytest.raises(CodedHTTPException) as refused:
        await _publish(db, row)
    assert (refused.value.status_code, refused.value.code) == (401, "telegram_connector_not_admin")
    assert send.call_count == 0
    db.refresh(row)
    assert (row.token_status, connect.lost_reason(row)) == ("revoked", connect.CONNECTOR_NOT_ADMIN)


async def test_a_publish_through_a_current_admins_row_goes_out_and_asks_once(db, mock_http, monkeypatch):  # noqa: F811
    _publish_path(monkeypatch)
    row = _channel_row(db, _customer(db, "holder@example.com"), connected_by=STALE)
    asked = _members(mock_http, {STALE: "administrator"})
    send = mock_http.post(f"{API}/sendMessage").mock(return_value=_ok({"message_id": 41}))
    assert (await _publish(db, row))["post_id"] == "41t"
    monkeypatch.setattr("app.services.connectors.instagram_publish.part_in_flight",
                        lambda db, cid, post_id=None: ("sp:1#1", frozenset()))
    await _publish(db, row)
    assert (send.call_count, asked.call_count) == (2, 1)  # the second part trusts the first answer
    db.refresh(row)
    assert row.token_status == "valid"


async def test_the_bots_return_never_revives_a_former_admins_row(db, mock_http):  # noqa: F811
    row = _channel_row(db, _customer(db, "former@example.com"), connected_by=STALE)
    _members(mock_http, {STALE: "left"})
    mock_http.post(f"{API}/getChat").mock(return_value=_ok({"id": CHAT, "type": "channel", "title": "Victim news"}))
    await connect._on_member_change(db, {**_bot_made_admin(adder=STALE)["my_chat_member"]} | {
        "new_chat_member": {"user": {"id": BOT_ID}, "status": "kicked"}})
    await connect._on_member_change(db, _bot_made_admin(adder=777)["my_chat_member"])
    db.refresh(row)
    assert (row.token_status, connect.lost_reason(row)) == ("revoked", connect.CONNECTOR_NOT_ADMIN)
