"""A dead X token always reaches the agent with the Accounts link and one
instruction to show the user (``app/mcp/reconnect.py``).

One case per surface the agent learns about it from: the preflight issue, the
publish refused after a token was minted, the HTTP 409 reauth body, a delivery
that failed on the account, and the account listing — whose link is the
network's reconnect flow, the one ``get_connect_link`` answers.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastmcp.exceptions import ToolError

from app.config import settings
from app.mcp.errors import error_body
from app.services import x_read_capacity
from tests.factories import make_publish_task, make_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _error,
    _token,
    dispatched,
    solo,
)

pytestmark = pytest.mark.db


def _expected() -> dict:
    url = f"{settings.frontend_url.rstrip('/')}/accounts"
    return {
        "reconnect_url": url,
        "hint": (
            f"Go to {url} and click Reconnect on that account to update its token. "
            "Until then drafts and the stored archive stay readable; publishing waits."
        ),
    }


def _kill(db, connection) -> None:
    connection.token_status = "expired"
    db.flush()
    db.commit()


async def test_preflight_issue_carries_the_link(db, fake_redis, solo, dispatched):
    from app.mcp.tools_publish import preflight_publish

    user, connection, _grant = solo
    post = make_post(db, user)
    _kill(db, connection)

    body = await preflight_publish(post_id=str(post.id))

    assert body["ok"] is False
    assert [i["code"] for i in body["issues"]] == ["reconnect_required"]
    assert {k: body[k] for k in ("reconnect_url", "hint")} == _expected()


async def test_a_healthy_preflight_carries_no_link(db, fake_redis, solo, dispatched):
    from app.mcp.tools_publish import preflight_publish

    user, _connection, _grant = solo
    body = await preflight_publish(post_id=str(make_post(db, user).id))

    assert body["ok"] is True
    assert "reconnect_url" not in body and "hint" not in body


async def test_publish_refused_after_the_token_died_carries_the_link(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_publish import publish_draft

    user, connection, _grant = solo
    post = make_post(db, user)
    token = await _token(post)
    _kill(db, connection)

    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    body = _error(raised)

    assert body["code"] == "preflight_failed"
    assert {k: body[k] for k in ("reconnect_url", "hint")} == _expected()
    assert dispatched == []


def test_the_reauth_409_body_carries_the_link():
    body = error_body(HTTPException(409, detail={
        "code": "x_reauth_required", "message": "Reconnect your X account.",
    }))
    assert body["code"] == "x_reauth_required"
    assert {k: body[k] for k in ("reconnect_url", "hint")} == _expected()

    other = error_body(HTTPException(409, detail={"code": "something_else", "message": "m"}))
    assert "reconnect_url" not in other


def test_a_coded_reconnect_409_keeps_its_code_and_the_link():
    """`delivery_rearm.reconnect_required` (a CodedHTTPException, plain-string
    detail) used to reach the agent as a generic `conflict` — schedule_post raises
    it when the account dies between the preflight and the insert."""
    from types import SimpleNamespace

    from app.services.delivery_rearm import reconnect_required

    body = error_body(reconnect_required(SimpleNamespace(platform_username="dead_one", platform="threads")))

    assert body["code"] == "reconnect_required"
    assert {k: body[k] for k in ("reconnect_url", "hint")} == _expected()
    # The handle rides as data, never inside our sentence (errors module docstring).
    assert body["handle"] == "dead_one" and body["platform"] == "threads"
    assert "dead_one" not in body["message"]


def test_any_other_coded_409_keeps_its_own_code_and_words():
    from app.services.coded_http_error import THREAD_PART_LIVE, CodedHTTPException

    body = error_body(CodedHTTPException(409, "Part of this thread is already live.", code=THREAD_PART_LIVE))

    assert body == {"code": "thread_part_live", "message": "Part of this thread is already live."}


async def test_status_of_a_delivery_on_a_dead_account_carries_the_link(
    db, fake_redis, solo
):
    from app.mcp.tools_publish import get_publish_status

    user, connection, _grant = solo
    row = make_publish_task(db, user, connection=connection, status="failed",
                            last_error="HTTP 401 token expired")
    _kill(db, connection)

    body = await get_publish_status(task_id=str(row.id))

    assert body["needs_reconnect"] is True
    assert {k: body[k] for k in ("reconnect_url", "hint")} == _expected()


async def test_list_accounts_marks_the_dead_account_with_the_link(db, fake_redis, solo):
    from app.mcp.tools_accounts import list_accounts

    _user, connection, _grant = solo
    _kill(db, connection)

    (account,) = (await list_accounts())["accounts"]

    assert (account["needs_reconnect"], account["can_publish"]) == (True, False)
    # The listing knows the network, so its link is that network's
    # reconnect flow, the one get_connect_link answers for this account.
    url = (f"{settings.frontend_url.rstrip('/')}/settings/channels?connect={connection.platform}"
           f"&reconnect=1&account={connection.id}")
    assert account["reconnect_url"] == url
    assert account["hint"].startswith(f"Give the user {url} (get_connect_link answers it too)")
    # In the cloud an X account still refreshes its data (its data provider
    # reads it without the user's token); only posting waits.
    # Where X reads with the account's own token, the refresh waits too.
    assert connection.platform == "x"
    assert account["hint"].endswith(_X_WAITS)


_X_WAITS = ("publishing and data refreshes wait." if x_read_capacity.READS_WITH_ACCOUNT_TOKEN
            else "and data refreshes still work; publishing waits.")


@pytest.mark.parametrize("platform,tail", [
    ("x", _X_WAITS),
    ("bluesky", "and data refreshes still work; publishing waits."),
    ("threads", "publishing and data refreshes wait."),
    ("linkedin", "Until then drafts stay readable; publishing waits."),
])
def test_the_reconnect_hint_says_what_waits_on_each_network(platform, tail):
    from app.mcp.reconnect import reconnect_action

    assert reconnect_action(platform)["hint"].endswith(tail)


# get_connect_link serves the reconnect too.
async def test_connect_link_reconnects_the_dead_account_on_that_network(db, fake_redis, solo):
    from app.mcp.tools_accounts import get_connect_link

    _user, connection, _grant = solo
    _kill(db, connection)

    body = await get_connect_link(network=connection.platform)

    assert body["connect_url"].endswith(
        f"/settings/channels?connect={connection.platform}&reconnect=1&account={connection.id}")
    assert body["reconnect"]["connection_id"] == str(connection.id)
    assert body["reconnect"]["needs_reconnect"] is True and body["reconnect"]["label"]
    assert "reconnects that account" in body["note"]


async def test_connect_link_names_the_account_asked_for(db, fake_redis, solo):
    from app.mcp.tools_accounts import get_connect_link

    _user, connection, _grant = solo

    body = await get_connect_link(network=connection.platform, connection_id=str(connection.id))

    assert body["connect_url"].endswith(f"&reconnect=1&account={connection.id}")
    assert body["reconnect"] == {"connection_id": str(connection.id), "label": body["reconnect"]["label"],
                                 "needs_reconnect": False}


async def test_connect_link_refuses_an_account_the_user_does_not_have(db, fake_redis, solo):
    import uuid

    from app.mcp.tools_accounts import get_connect_link

    _user, connection, _grant = solo
    with pytest.raises(ToolError) as raised:
        await get_connect_link(network=connection.platform, connection_id=str(uuid.uuid4()))

    assert _error(raised)["code"] == "not_found"


async def test_a_healthy_network_gets_the_plain_connect_link(db, fake_redis, solo):
    from app.mcp.tools_accounts import get_connect_link

    _user, connection, _grant = solo

    body = await get_connect_link(network=connection.platform)

    assert body["connect_url"].endswith(f"/settings/channels?connect={connection.platform}")
    # A new account's link; its `note`, if any, is the channel limit's (test_channel_limit).
    assert "reconnect" not in body and "&reconnect=1" not in body["connect_url"]
