"""The user's default account for AI apps.

One default per Postory user (``users.mcp_default_connection_id``), shared by
every grant. Every account-scoped tool resolves: the named ``connection_id``,
else the default (when the tool reaches its platform), else the sole account,
else ``account_choice_required``. ``set_default_account`` sets and clears it on
the user's words; ``list_accounts`` marks it.

The read side of the order over every listing read is
``test_multi_account.py``; this file pins the setting, the sharing, the
lifecycle (a disconnect clears it) and the write and scan paths.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import server  # noqa: F401  (registers every tool in the manifest)
from app.mcp.accounts import ACCOUNT_CHOICE_HINT, ACCOUNT_CHOICE_HINT_HAS_DEFAULT
from app.mcp.registry import TOOL_MANIFEST
from app.models.mcp_oauth import McpAuditEvent
from app.models.user import User
from tests.factories import (
    make_bluesky_connection,
    make_linkedin_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _tool(name: str):
    return TOOL_MANIFEST[name].fn


def _stored(db, user):
    db.expire_all()
    return db.get(User, user.id).mcp_default_connection_id


@pytest.fixture()
def three(db, monkeypatch):
    """X, Threads and Bluesky — a user's own setup — and a stranger."""
    user = make_user(db)
    x = make_x_connection(
        db, user, platform_user_id="1", platform_username="xme", created_at=_CONNECTED_AT
    )
    threads = make_threads_connection(
        db, user, platform_user_id="t1", created_at=_CONNECTED_AT + timedelta(days=1)
    )
    bluesky = make_bluesky_connection(
        db, user, platform_user_id="did:plc:me", created_at=_CONNECTED_AT + timedelta(days=2)
    )
    stranger = make_user(db)
    theirs = make_x_connection(db, stranger, platform_user_id="9", platform_username="them")
    # Slots for every account: on Free's one the others would be suspended.
    monkeypatch.setattr(
        "app.services.plan_limits.connections.social_account_limit",
        lambda _db, _user, **_kw: 5, raising=False,  # the open edition has no cap
    )
    as_caller(monkeypatch, db, user)
    return user, x, threads, bluesky, theirs


_NAMES = {"x": "X", "threads": "Threads", "bluesky": "Bluesky"}


def _ref(conn) -> dict:
    return {"connection_id": str(conn.id), "platform": conn.platform,
            "handle": conn.platform_username,
            "label": f"@{conn.platform_username} · {_NAMES[conn.platform]}"}


# --------------------------------------------------------------------------- #
# set_default_account — set, change, clear, refuse
# --------------------------------------------------------------------------- #
async def test_set_change_and_clear_the_default(db, fake_redis, three):
    user, x, threads, bluesky, _ = three
    set_default = _tool("set_default_account")

    body = await set_default(connection_id=str(bluesky.id))
    assert body["default_account"] == _ref(bluesky)
    assert body["acting_as"]["bluesky"] == bluesky.platform_username
    assert _stored(db, user) == bluesky.id

    # "change my default to X"; the same call twice leaves the same state.
    assert (await set_default(connection_id=str(x.id)))["default_account"] == _ref(x)
    assert (await set_default(connection_id=str(x.id)))["default_account"] == _ref(x)
    assert _stored(db, user) == x.id

    # "no default"
    assert (await set_default(clear=True))["default_account"] is None
    assert _stored(db, user) is None
    assert (await set_default(clear=True))["default_account"] is None

    # A write: one audit row per call, like every other tool.
    rows = db.query(McpAuditEvent).filter(
        McpAuditEvent.tool == "set_default_account", McpAuditEvent.user_id == user.id
    ).count()
    assert rows == 5


async def test_another_users_or_a_non_publishing_account_is_refused(db, fake_redis, three):
    user, x, _threads, _bluesky, theirs = three
    # A network with no provider (each new network has one now; a preview one has its own refusal).
    instagram = make_threads_connection(db, user, platform="myspace", platform_user_id="ig1")
    await _tool("set_default_account")(connection_id=str(x.id))

    with pytest.raises(ToolError) as raised:
        await _tool("set_default_account")(connection_id=str(theirs.id))
    assert _error(raised)["code"] == "not_found"

    body = await _tool("set_default_account")(connection_id=str(instagram.id))
    assert body["code"] == "unsupported_platform"

    # Nothing changed by either refusal.
    assert _stored(db, user) == x.id


async def test_a_linkedin_account_can_be_the_default(db, fake_redis, three):
    """LinkedIn Personal publishes over MCP, so it may be the
    default; its label is the member's name, never an @handle."""
    user, *_ = three
    linkedin = make_linkedin_connection(db, user, platform_user_id="li1",
                                        platform_username="Jo Smith")

    body = await _tool("set_default_account")(connection_id=str(linkedin.id))

    assert body["default_account"]["platform"] == "linkedin"
    assert body["default_account"]["label"] == "Jo Smith · LinkedIn"
    assert _stored(db, user) == linkedin.id


@pytest.mark.parametrize("kwargs", [{}, {"clear": True, "connection_id": "x"}])
async def test_set_default_needs_exactly_one_of_its_arguments(db, fake_redis, three, kwargs):
    _user, x, *_ = three
    if "connection_id" in kwargs:
        kwargs = {**kwargs, "connection_id": str(x.id)}
    with pytest.raises(ToolError) as raised:
        await _tool("set_default_account")(**kwargs)
    assert _error(raised)["code"] == "invalid_argument"


def test_the_tool_is_an_idempotent_destructive_drafts_write():
    spec = TOOL_MANIFEST["set_default_account"]
    assert spec.scope == "postory:drafts"
    assert spec.tool_class.value == "WRITE"
    # Destructive: it overwrites or clears the user's saved preference
    # (directory review; test_tool_manifest.DESTRUCTIVE_TOOLS).
    assert spec.idempotent is True and spec.destructive is True


async def test_the_default_is_the_users_and_every_grant_shares_it(
    db, fake_redis, monkeypatch, three
):
    """Set in one AI app, used in another: it is on the user, not the grant."""
    user, _x, threads, _bluesky, _ = three
    await _tool("set_default_account")(connection_id=str(threads.id))

    as_caller(monkeypatch, db, user)  # a second grant, another client
    listed = await _tool("list_accounts")()
    assert listed["default_account"] == _ref(threads)
    draft = (await _tool("create_draft")(parts=[{"text": "hello"}]))["draft"]
    assert draft["connection_id"] == str(threads.id)


async def test_another_users_default_never_reaches_this_one(db, fake_redis, monkeypatch, three):
    user, _x, _threads, _bluesky, theirs = three
    stranger = db.get(User, theirs.user_id)
    stranger.mcp_default_connection_id = theirs.id
    db.flush()

    with pytest.raises(ToolError) as raised:
        await _tool("create_draft")(parts=[{"text": "hello"}])
    assert _error(raised)["code"] == "account_choice_required"


# --------------------------------------------------------------------------- #
# The disconnect clears it
# --------------------------------------------------------------------------- #
async def test_deleting_the_default_account_clears_it(db, fake_redis, three):
    """Disconnecting an account deletes its row
    (``connectors.lifecycle.disconnect_connection``); the FK clears the default
    so no stale id is ever left behind, and the next unnamed call asks again."""
    user, _x, threads, _bluesky, _ = three
    await _tool("set_default_account")(connection_id=str(threads.id))

    db.delete(threads)
    db.flush()
    assert _stored(db, user) is None

    with pytest.raises(ToolError) as raised:
        await _tool("create_draft")(parts=[{"text": "hello"}])
    body = _error(raised)
    assert body["code"] == "account_choice_required"
    assert str(threads.id) not in {a["connection_id"] for a in body["accounts"]}
    assert (await _tool("list_accounts")())["default_account"] is None


def test_deleting_a_user_with_a_default_still_works(db, r2):
    """The FK runs both ways between ``users`` and ``social_connections``: the
    account-deletion purge must still remove both (``user_deletion``)."""
    from app.services.user_deletion import purge_user_data

    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1")
    user.mcp_default_connection_id = conn.id
    db.flush()

    purge_user_data(db, user)
    db.flush()
    db.expire_all()
    assert db.get(User, user.id) is None


# --------------------------------------------------------------------------- #
# Resolution order on writes and scans
# --------------------------------------------------------------------------- #
async def test_a_write_takes_named_then_default_then_asks(db, fake_redis, three):
    user, x, threads, bluesky, _ = three
    create = _tool("create_draft")

    with pytest.raises(ToolError) as raised:
        await create(parts=[{"text": "one"}])
    body = _error(raised)
    assert body["code"] == "account_choice_required"
    assert body["accounts"] == [_ref(x), _ref(threads), _ref(bluesky)]
    assert body["can_set_default"] is True
    assert body["hint"] == ACCOUNT_CHOICE_HINT
    assert "set_default_account" in body["hint"]

    await _tool("set_default_account")(connection_id=str(bluesky.id))
    by_default = await create(parts=[{"text": "two"}])
    assert by_default["draft"]["connection_id"] == str(bluesky.id)
    assert by_default["acting_as"]["bluesky"] == bluesky.platform_username

    named = await create(parts=[{"text": "three"}], connection_id=str(x.id))
    assert named["draft"]["connection_id"] == str(x.id)
    assert named["acting_as"]["x"] == "xme"


async def test_a_draft_that_names_its_account_beats_the_default(db, fake_redis, three):
    """Publish and schedule are addressed by the draft: its own account wins;
    only an untargeted draft falls to the default."""
    from tests.factories import make_post

    user, x, threads, _bluesky, _ = three
    await _tool("set_default_account")(connection_id=str(threads.id))
    on_x = make_post(db, user, content="x draft", social_connection_id=x.id)
    untargeted = make_post(db, user, content="no account")
    db.flush()

    on_x_preview = await _tool("preflight_publish")(post_id=str(on_x.id))
    assert on_x_preview["preview"]["account"]["connection_id"] == str(x.id)
    untargeted_preview = await _tool("preflight_publish")(post_id=str(untargeted.id))
    assert untargeted_preview["preview"]["account"]["connection_id"] == str(threads.id)




async def test_a_sole_account_is_never_asked_about(db, fake_redis, monkeypatch):
    user = make_user(db)
    only = make_x_connection(db, user, platform_user_id="1", platform_username="solo")
    as_caller(monkeypatch, db, user)

    listed = await _tool("list_accounts")()
    assert listed["default_account"] is None
    assert "write_choice" not in listed
    draft = (await _tool("create_draft")(parts=[{"text": "hi"}]))["draft"]
    assert draft["connection_id"] == str(only.id)


# --------------------------------------------------------------------------- #
# list_accounts
# --------------------------------------------------------------------------- #
async def test_list_accounts_marks_the_default_and_drops_the_question(db, fake_redis, three):
    _user, x, threads, bluesky, _ = three
    from app.mcp.tools_accounts import WRITE_CHOICE

    before = await _tool("list_accounts")()
    assert before["default_account"] is None
    assert [a["is_default"] for a in before["accounts"]] == [False, False, False]
    assert before["write_choice"] == WRITE_CHOICE
    assert "set_default_account" in WRITE_CHOICE

    await _tool("set_default_account")(connection_id=str(threads.id))
    after = await _tool("list_accounts")()
    assert after["default_account"] == _ref(threads)
    assert {a["handle"]: a["is_default"] for a in after["accounts"]} == {
        x.platform_username: False,
        threads.platform_username: True,
        bluesky.platform_username: False,
    }
    assert "write_choice" not in after
