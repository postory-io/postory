"""Every account the server hands a model carries its ``label``.

(prod Claude): with X, Threads and Bluesky connected and
no default, Claude asked "For which accounts should I save the drafts?" with
"All three / X only / X + Threads / Bluesky only" — bare network names, which
cannot even tell two X accounts apart. The server now names each account
("@handle · X") in ONE helper (``default_account.label``) and hands that
string out everywhere an account is offered — ``list_accounts``, the
``account_choice_required`` refusal, ``default_account``, ``acting_as`` — and
its fixed instruction says to ask with exactly those labels, one option per
account. No sentence of ours carries a network list any more.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import server  # noqa: F401  (registers every tool in the manifest)
from app.mcp.accounts import ACCOUNT_CHOICE_HINT, ACCOUNT_CHOICE_HINT_HAS_DEFAULT
from app.mcp.default_account import label, label_for
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.server import MCP_INSTRUCTIONS
from app.mcp.tools_accounts import WRITE_CHOICE
from tests.factories import (
    make_bluesky_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)

#: A network list in our own words.
_NETWORK_WORD = re.compile(r"\b(X|Threads|Bluesky)\b")


def _tool(name: str):
    return TOOL_MANIFEST[name].fn


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def owner(db, monkeypatch):
    """An owner's setup plus a second X account: four accounts, two on X."""
    user = make_user(db)
    x = make_x_connection(
        db, user, platform_user_id="1", platform_username="postory_io", created_at=_AT
    )
    x2 = make_x_connection(
        db, user, platform_user_id="2", platform_username="janet_dev",
        created_at=_AT + timedelta(days=1),
    )
    threads = make_threads_connection(
        db, user, platform_user_id="t1", platform_username="postory.io",
        created_at=_AT + timedelta(days=2),
    )
    bluesky = make_bluesky_connection(
        db, user, platform_user_id="did:plc:me", platform_username="postory.bsky.social",
        created_at=_AT + timedelta(days=3),
    )
    monkeypatch.setattr(
        "app.services.plan_limits.connections.social_account_limit",
        lambda _db, _user, **_kw: 5, raising=False,  # the open edition has no cap
    )
    as_caller(monkeypatch, db, user)
    return user, x, x2, threads, bluesky


_FOUNDER_LABELS = [
    "@postory_io · X",
    "@janet_dev · X",
    "@postory.io · Threads",
    "@postory.bsky.social · Bluesky",
]


# --------------------------------------------------------------------------- #
# The one helper
# --------------------------------------------------------------------------- #
def test_the_label_is_handle_and_network():
    assert label_for("x", "postory_io") == "@postory_io · X"
    assert label_for("x", "@postory_io") == "@postory_io · X"  # never "@@"
    assert label_for("threads", "postory.io") == "@postory.io · Threads"
    assert label_for("bluesky", "me.bsky.social") == "@me.bsky.social · Bluesky"
    assert label_for("x", None) is None and label_for("x", "  ") is None
    assert label_for("discord", None, "Tea Club") == "Tea Club · Discord"
    assert label_for("x", "acme", "Acme Inc") == "@acme · X"


def test_an_account_without_a_handle_is_still_told_apart():
    one = SimpleNamespace(id=uuid4(), platform="x", platform_username=None,
                          platform_display_name=None)
    two = SimpleNamespace(id=uuid4(), platform="x", platform_username=None,
                          platform_display_name=None)
    named = SimpleNamespace(id=uuid4(), platform="threads", platform_username="",
                            platform_display_name="Postory")
    assert label(one) != label(two)
    assert label(one).endswith(" · X")
    assert label(named) == "Postory · Threads"


# --------------------------------------------------------------------------- #
# list_accounts and the refusal: same labels, one per account
# --------------------------------------------------------------------------- #
async def test_list_accounts_labels_every_account_two_on_x_too(db, fake_redis, owner):
    listed = await _tool("list_accounts")()
    assert [a["label"] for a in listed["accounts"]] == _FOUNDER_LABELS
    assert listed["write_choice"] == WRITE_CHOICE


async def test_the_refusal_offers_each_account_by_its_label(db, fake_redis, owner):
    with pytest.raises(ToolError) as raised:
        await _tool("create_draft")(parts=[{"text": "hello"}])
    body = _error(raised)
    assert body["code"] == "account_choice_required"
    assert [a["label"] for a in body["accounts"]] == _FOUNDER_LABELS
    assert body["hint"] == ACCOUNT_CHOICE_HINT


async def test_three_accounts_one_per_network_are_labelled(db, fake_redis, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="a", created_at=_AT)
    make_threads_connection(db, user, platform_user_id="t", platform_username="b",
                            created_at=_AT + timedelta(days=1))
    make_bluesky_connection(db, user, platform_user_id="did:plc:c",
                            platform_username="c.bsky.social",
                            created_at=_AT + timedelta(days=2))
    monkeypatch.setattr(
        "app.services.plan_limits.connections.social_account_limit",
        lambda _db, _user, **_kw: 5, raising=False,  # the open edition has no cap
    )
    as_caller(monkeypatch, db, user)
    expected = ["@a · X", "@b · Threads", "@c.bsky.social · Bluesky"]

    assert [a["label"] for a in (await _tool("list_accounts")())["accounts"]] == expected
    with pytest.raises(ToolError) as raised:
        await _tool("get_voice_profile")()  # a fact of one account: still asks
    assert [a["label"] for a in _error(raised)["accounts"]] == expected




# --------------------------------------------------------------------------- #
# The words: one fixed line, no network list
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "text", [ACCOUNT_CHOICE_HINT, ACCOUNT_CHOICE_HINT_HAS_DEFAULT, WRITE_CHOICE]
)
def test_the_question_names_no_network_and_asks_by_label(text):
    assert not _NETWORK_WORD.search(text), text
    assert "one option per account" in text
    assert "label" in text
    assert "all only if" in text


def test_only_the_user_without_a_default_is_offered_one():
    assert "set_default_account" in ACCOUNT_CHOICE_HINT
    assert "set_default_account" in WRITE_CHOICE
    assert "set_default_account" not in ACCOUNT_CHOICE_HINT_HAS_DEFAULT


def test_the_instructions_ask_by_label():
    assert "one option per label" in MCP_INSTRUCTIONS
    assert "all of them: extra, done if picked" in MCP_INSTRUCTIONS
    assert "or all)" not in MCP_INSTRUCTIONS


def test_no_tool_text_names_a_network_list_to_ask_from():
    for name, spec in TOOL_MANIFEST.items():
        doc = spec.fn.__doc__ or ""
        assert "Bluesky or all" not in doc, name


# --------------------------------------------------------------------------- #
# The default and acting_as carry it too
# --------------------------------------------------------------------------- #
async def test_the_default_and_acting_as_carry_the_label(db, fake_redis, owner):
    _user, _x, x2, _threads, _bluesky = owner
    body = await _tool("set_default_account")(connection_id=str(x2.id))
    assert body["default_account"]["label"] == "@janet_dev · X"
    assert body["acting_as"]["label"] == "@janet_dev · X"

    listed = await _tool("list_accounts")()
    assert listed["default_account"]["label"] == "@janet_dev · X"
    assert "write_choice" not in listed

    draft = await _tool("create_draft")(parts=[{"text": "by default"}])
    assert draft["acting_as"]["x"] == "janet_dev"
    assert draft["acting_as"]["label"] == "@janet_dev · X"
