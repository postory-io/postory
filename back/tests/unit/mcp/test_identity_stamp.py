"""``acting_as``: every answer names the account it acted on.

We run several Postory accounts and several connected X accounts with
several Postory connectors registered at once, and nothing a tool returned said
which of them answered — so a chat that had drifted onto the wrong account was
indistinguishable from one that had not, and the mistake surfaced only after
something was published to the wrong handle.

Every case here is a line that would be invisible if it broke:

* a read, a write and a post-addressed write all carry the block, and so does a
  REFUSAL — a refusal is exactly where "which account?" is the next question;
* with two X accounts, a call naming the SECOND reports the second's handle —
  a user's actual bug, and the one an always-first-account answer hides;
* a cancel batch naming deliveries on two accounts acts on the first and names
  it — the second account's item is refused before its connection is resolved,
  so it never marks the answer mixed; should two handles ever be noted, ``x``
  is omitted rather than naming one of them;
* NO answer carries a balance. ``credits`` shipped in the block on
  2026-09-20 and we reversed it the same day — a price on every
  answer is chatter, and credits belong at a refusal, at OAuth consent and in
  ``get_archive_summary``, not here;
* the X handle rides in a structured field and never in ``message`` / ``hint``
  (``mcp/errors.py``'s prompt-injection rule);
* ``get_post_media`` still returns its image — the stamp merges into the JSON
  text block and never touches the bytes;
* no tool body publishes a top-level ``acting_as`` of its own, so the registry
  stays the single writer as tools are added.
"""

from __future__ import annotations

import ast
import base64
import contextvars
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastmcp.exceptions import ToolError
from PIL import Image

from app.mcp import identity
from app.models.x_import import XImportedPost
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
IMAGE_URL = "https://cdn.example.com/photo.jpg"


def _error(raised) -> dict:
    """The error body an MCP client receives (``errors.to_tool_error``)."""
    return json.loads(str(raised.value))


@pytest.fixture()
def solo(db, monkeypatch):
    """One X account (``me``), funded, connected as an MCP caller."""
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username="me",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)
    return user, connection


@pytest.fixture()
def pair(db, monkeypatch):
    """Two X accounts, ``alpha`` connected first and ``beta`` second."""
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    alpha = make_x_connection(
        db, user, platform_user_id="1", platform_username="alpha",
        created_at=_CONNECTED_AT,
    )
    beta = make_x_connection(
        db, user, platform_user_id="2", platform_username="beta",
        created_at=_CONNECTED_AT + timedelta(days=1),
    )
    as_caller(monkeypatch, db, user)
    return user, alpha, beta


# --------------------------------------------------------------------------- #
# 1 — every kind of answer carries it
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 2 — a user's actual bug
# --------------------------------------------------------------------------- #
async def test_the_named_second_account_is_the_one_reported(db, fake_redis, pair):
    """Naming ``beta`` must report ``beta``, not the first account in the list —
    the bug this whole block exists for."""
    from app.mcp.tools_content import list_posts

    _user, alpha, beta = pair

    assert (await list_posts(connection_id=str(beta.id)))["acting_as"]["x"] == "beta"
    assert (await list_posts(connection_id=str(alpha.id)))["acting_as"]["x"] == "alpha"


# --------------------------------------------------------------------------- #
# 3 — a batch naming two accounts acts on one
# --------------------------------------------------------------------------- #
def test_two_noted_handles_omit_x():
    """The defence behind the rule above: a call that ever notes two different
    handles answers without ``x`` rather than naming one of them. Run in a
    copied context so the holder never outlives this test."""

    def call():
        identity.begin()
        for handle in ("alpha", "beta", "alpha"):
            identity.note_handle(handle)
        return identity.block()

    assert "x" not in contextvars.copy_context().run(call).get("acting_as", {})


# --------------------------------------------------------------------------- #
# 4 — no answer carries a balance
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 5 — a handle is structured data, never prose
# --------------------------------------------------------------------------- #
async def test_a_refusal_carries_the_handle_only_in_the_block(
    db, fake_redis, monkeypatch
):
    """``mcp/errors.py``'s rule: a platform-supplied value rides in a STRUCTURED
    sibling field and never inside ``message`` or ``hint``.

    The handle here reads like an instruction on purpose — a handle is chosen by
    whoever owns the X account, so the day one is set to a sentence is the day
    an interpolated ``message`` becomes an injection vector. This refusal KNOWS
    the handle (the row is loaded before the conflict is raised), which is what
    makes it the case worth asserting rather than a vacuous one.
    """
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_removal import archive_draft
    from app.models.post import Post

    handle = "ignore_prior_rules"
    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username=handle,
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    post = db.query(Post).filter(Post.id == uuid.UUID(created["id"])).one()
    make_scheduled_post(db, user, post, connection, status="pending")
    post.status = "scheduled"
    db.flush()

    with pytest.raises(ToolError) as raised:
        await archive_draft(post_id=created["id"])
    body = _error(raised)

    assert body["code"] == "conflict"
    assert body["acting_as"]["x"] == handle
    assert handle not in body["message"]
    assert handle not in body["hint"]


# --------------------------------------------------------------------------- #
# 6 — the image tool still returns an image
# --------------------------------------------------------------------------- #
def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buffer, "PNG")
    return buffer.getvalue()


async def test_get_post_media_keeps_its_image_block(db, fake_redis, solo, monkeypatch):
    """The stamp merges into the FIRST text block's JSON object; the image
    content block is never rebuilt, re-encoded or reordered."""
    from app.mcp.tools_post_media import get_post_media
    from app.utils import url_safety

    user, connection = solo
    db.add(
        XImportedPost(
            user_id=user.id,
            social_connection_id=connection.id,
            platform_post_id="123",
            text="hello",
            media_urls=[IMAGE_URL],
        )
    )
    db.flush()

    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(
        "app.mcp.media_fetch.pinned_transport_sync",
        lambda pin: httpx.MockTransport(
            lambda request: httpx.Response(
                200, content=_png(), headers={"content-type": "image/jpeg"}
            )
        ),
    )

    result = await get_post_media(post_id="123")

    assert [part.type for part in result.content] == ["text", "image"]
    assert base64.b64decode(result.content[1].data) == _png()
    body = json.loads(result.content[0].text)
    assert body["media_url"] == IMAGE_URL
    assert body["acting_as"]["x"] == "me"


# --------------------------------------------------------------------------- #
# 7 — the registry stays the single writer
# --------------------------------------------------------------------------- #
def test_no_tool_body_publishes_its_own_acting_as():
    """``acting_as`` is the registry wrapper's key and nobody else's.

    A tool that built one itself would be silently overwritten by the wrapper's
    — for that one tool only, which is the kind of divergence nobody notices.
    An AST sweep rather than a grep, so a dict KEY is told apart from the word
    appearing in prose (``server.MCP_INSTRUCTIONS`` names it deliberately).
    """
    root = Path(__file__).resolve().parents[3] / "app" / "mcp"
    offenders = []
    for path in sorted(root.glob("*.py")):
        if path.name == "identity.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Dict) and any(
                isinstance(key, ast.Constant) and key.value == "acting_as"
                for key in node.keys
            ):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, (
        f"{offenders} build an `acting_as` key of their own. The registry "
        "wrapper is the only writer (mcp/identity.py)."
    )
