"""The reply TARGET on the MCP surface — who wrote it, what it refuses, what reads it.

``reply_to`` stopped WORKING on ``create_draft`` / ``update_draft`` and the
batch draft tool: a reply is drafted by ``answer_replies``
(``tools_reply.py``) or by the web composer, and by nothing else. The two draft
tools still DECLARE it, and always refuse it, because a client caches the tool
catalog and an app connected before the change keeps sending the old shape
(``errors.RETIRED_PARAMS``). So this file is no longer about attaching a target
— it is about the target once it exists, plus the refusal that stands where it
used to be. Four promises, the
same four as before, re-pointed at where each one now lives:

* **the target and the snapshot the user was shown come back on every shape
  that shows a draft** — the ``answer_replies`` plan line, ``get_draft``, a
  ``list_drafts(include_replies=True)`` row, and the publish preview the
  approval page renders;
* **a refusal reaches the agent with the CORE's typed code.**
  ``errors.error_body`` maps a plain ``HTTPException`` by status, so without the
  conversion in ``mcp/reply_target_ops.py`` every one of these would arrive as
  ``conflict`` or ``validation_failed`` and no client could branch on it;
* **an invalid reply draft SAVES and ``preflight_publish`` refuses it.** That is
  the deliberate move: the draft tools no longer run the reply rules, because
  they no longer take a target, so the rules run where the delivery is decided
  (``collect_reply_target_issues``). What used to be "refused before anything is
  saved" is now "saved, and refused before anything is sent";
* **a draft with no target behaves exactly as it did before this package**: no
  new key anywhere, the same preview bytes, and its leading ``@mention`` kept.

Two things are pinned here that live nowhere else:

* **the edit-time strip** (``drafts_ops.update`` -> ``drafts_ops._stored_target``).
  An AI app that rewrites a reply draft and re-types ``@handle`` the way a human
  would would otherwise send the handle twice;
* **the reply PACE lane, for real** — the only cases in the MCP suite that run
  it. The autouse ``_mcp_guards_off`` stubs BOTH lanes, so they request
  ``real_mcp_guards``.

The delivery path (X actually receiving it) is the publisher's own tests; the
connector is never reached from here. The ``answer_replies`` handshake itself is
``test_mcp_reply_publish.py``; the rules underneath are
``tests/test_reply_target_rules.py``.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.x_received_reply import XReceivedReply
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import _soon, dispatched, solo  # noqa: F401

pytestmark = pytest.mark.db

NOW = datetime(2026, 9, 19, 12, 0, tzinfo=timezone.utc)
TARGET = "5001"
OTHER = "5002"
#: A reply Postory holds under ITS id, not X's — an ``upe:<uuid>`` copy from the
#: legacy backfill. There is no X status id to answer it with.
NO_X_ID = "upe:7f2c1a90-0000-4000-8000-000000000001"


def _error(raised) -> dict:
    """The error body an MCP client receives (``errors.to_tool_error``)."""
    return json.loads(str(raised.value))


def _received(db, connection, pid: str = TARGET, **kw) -> XReceivedReply:
    """One reply somebody left on this account's post."""
    row = XReceivedReply(
        user_id=connection.user_id,
        social_connection_id=connection.id,
        platform_post_id=pid,
        conversation_id=kw.pop("conversation_id", "4000"),
        parent_post_id=kw.pop("parent", "4000"),
        parent_kind="post",
        parent_text="my post",
        root_is_mine=True,
        author_id="900",
        author_username=kw.pop("author_username", "fan"),
        text=kw.pop("text", "nice one!"),
        posted_at=NOW - timedelta(hours=3),
        permalink=kw.pop("permalink", None),
        **kw,
    )
    db.add(row)
    db.flush()
    return row


def _post(db, draft) -> Post:
    """The row behind a draft id (a string, or a body carrying one)."""
    post_id = draft["id"] if isinstance(draft, dict) else draft
    db.expire_all()
    return db.query(Post).filter(Post.id == uuid.UUID(str(post_id))).one()


def _drafts(db) -> int:
    db.expire_all()
    return db.query(Post).count()


async def _answer(ref: str = TARGET, text: str = "thanks!") -> dict:
    """``answer_replies`` call 1 — the one MCP route that makes a reply draft.

    Call 1 only: it writes the draft and sends nothing, which is exactly the
    fixture every case below wants. Its own handshake is
    ``test_mcp_reply_publish.py``'s.
    """
    from app.mcp.tools_reply import answer_replies

    body = await answer_replies(items=[{"reply_to": ref, "text": text}])
    assert body["will_send"] == 1, body
    return body["items"][0]


def _web_reply(db, user, connection, *, ref: str = TARGET, content: str = "thanks!", **kw):
    """A reply draft made in the WEB composer — no MCP call in its history.

    The other half of the surface: ``answer_replies`` is not the only writer of
    a reply target, so every read and every gate below has to hold for a draft
    the AI app never created.
    """
    from tests.factories import make_post

    return make_post(
        db,
        user,
        content=content,
        social_connection_id=connection.id,
        reply_to_platform_post_id=ref,
        reply_to_author_username=kw.pop("author_username", "fan"),
        reply_to_text=kw.pop("reply_to_text", "nice one!"),
        **kw,
    )


# --------------------------------------------------------------------------- #
# the target, on every shape that shows a draft
# --------------------------------------------------------------------------- #
async def test_a_reply_draft_shows_its_target_and_snapshot_everywhere(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_drafts import get_draft, list_drafts

    _user, connection, _grant = solo
    _received(db, connection)

    line = await _answer()
    expected = {
        "id": TARGET,
        "url": f"https://x.com/fan/status/{TARGET}",
        "author": "fan",
        "text": "nice one!",
    }
    # The plan line the agent shows the user before they say yes.
    assert line["preview"]["reply_to"] == expected

    # The snapshot is on the POST, not derived at read time — it is what the
    # user was shown when they decided to answer.
    post = _post(db, line["post_id"])
    assert post.reply_to_platform_post_id == TARGET
    assert post.reply_to_author_username == "fan"
    assert post.reply_to_text == "nice one!"

    assert (await get_draft(post_id=line["post_id"]))["draft"]["reply_to"] == expected
    # Replies are off Drafts by default, as on the web (
    # MCP Wave A B3) — `include_replies=True` is the opt-in that lists them.
    assert (await list_drafts())["items"] == []
    row = (await list_drafts(include_replies=True))["items"][0]
    assert row["reply_to"] == expected


async def test_a_draft_with_no_target_gains_no_key_anywhere(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, get_draft, list_drafts
    from app.mcp.tools_publish import preflight_publish

    created = await create_draft(parts=[{"text": "a normal post"}])
    assert "reply_to" not in created["draft"]
    assert "reply_to" not in (await get_draft(post_id=created["draft"]["id"]))["draft"]
    assert "reply_to" not in (await list_drafts())["items"][0]
    body = await preflight_publish(post_id=created["draft"]["id"])
    assert body["ok"] is True and "reply_to" not in body["preview"]


async def test_the_publish_preview_carries_the_target_and_the_page_schema_takes_it(
    db, fake_redis, solo
):
    from app.mcp.tools_publish import preflight_publish
    from app.schemas.mcp_approval import McpApprovalPreview

    user, connection, _grant = solo
    _received(db, connection)
    draft = _web_reply(db, user, connection)
    db.commit()

    body = await preflight_publish(post_id=str(draft.id))
    assert body["ok"] is True, body.get("issues")
    assert body["preview"]["reply_to"] == {
        "id": TARGET,
        "url": f"https://x.com/fan/status/{TARGET}",
        "author": "fan",
        "text": "nice one!",
    }
    # The browser approval page renders the stored preview through this schema;
    # without the field pydantic would silently drop the key and a reply would
    # look like an ordinary post on the screen the user actually approves on.
    parsed = McpApprovalPreview(**body["preview"])
    assert parsed.reply_to.author == "fan"
    assert parsed.reply_to.text == "nice one!"


# --------------------------------------------------------------------------- #
# `reply_to` is declared only to be REFUSED, and never advertised
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("tool", ["create_draft", "update_draft"])
async def test_the_draft_tools_declare_reply_to_but_do_not_advertise_it(tool):
    """Declared on purpose: an AI app caches the tool catalog it
    fetched when it connected, and dropping the parameter made FastMCP answer
    ``extra_forbidden`` — a chat session spent five attempts on it before
    pasting x.com links instead. So the signature keeps it and the tool refuses
    it in our own words (the call test below).

    Not advertised since 2026-10-23: a form client (Zapier) rendered it as a
    field labelled "Retired — use answer_replies." in every create_draft step.
    """
    import inspect

    from app.mcp.registry import TOOL_MANIFEST
    from app.mcp.server import mcp

    schema = (await mcp.get_tool(tool)).parameters
    assert "reply_to" not in (schema.get("properties") or {})
    assert "reply_to" not in (schema.get("required") or [])
    assert "reply_to" in inspect.signature(TOOL_MANIFEST[tool].fn).parameters
    assert schema.get("additionalProperties") is False


@pytest.mark.parametrize("tool", ["bulk_drafts", "bulk_deliveries"])
async def test_the_batch_tools_never_took_reply_to_and_still_do_not(tool):
    """The shim above is per-tool and deliberately narrow: no batch tool ever
    served a reply target, so nothing there needs answering for."""
    from app.mcp.server import mcp

    schema = (await mcp.get_tool(tool)).parameters
    assert "reply_to" not in (schema.get("properties") or {})
    for name, definition in (schema.get("$defs") or {}).items():
        assert "reply_to" not in (definition.get("properties") or {}), name
        # Without this an unknown key would be accepted and silently dropped.
        assert definition.get("additionalProperties") is False, name
    assert schema.get("additionalProperties") is False


async def test_create_draft_answers_a_retired_reply_to_in_our_own_words(
    db, fake_redis, solo
):
    """Through the SERVER, the way a client calls it. No draft is written.

    Three things the refusal has to carry, because the agent cannot work any of
    them out: the tool that replaced it, that the app's tool list is STALE (so
    "I do not see answer_replies" is explained rather than contradicted), and
    that only the USER can fix it by reconnecting.
    """
    from fastmcp.exceptions import ToolError

    from app.mcp.server import mcp

    _user, connection, _grant = solo
    _received(db, connection)
    before = _drafts(db)

    with pytest.raises(ToolError) as raised:
        await mcp.call_tool(
            "create_draft", {"parts": [{"text": "thanks!"}], "reply_to": TARGET}
        )

    body = json.loads(str(raised.value))
    assert body["code"] == "parameter_retired"
    assert body["parameter"] == "reply_to" and body["use_tool"] == "answer_replies"
    assert "answer_replies" in body["message"] and "cached" in body["message"]
    assert "reconnect" in body["message"].lower()
    assert "extra_forbidden" not in json.dumps(body)
    assert _drafts(db) == before


async def test_a_draft_without_reply_to_is_untouched_by_the_shim(db, fake_redis, solo):
    """An omitted retired parameter is not a refusal — a client that never
    learned ``reply_to`` must keep working exactly as it did."""
    from app.mcp.server import mcp

    _user, _connection, _grant = solo
    before = _drafts(db)

    await mcp.call_tool("create_draft", {"parts": [{"text": "an ordinary draft"}]})

    assert _drafts(db) == before + 1


# --------------------------------------------------------------------------- #
# the typed refusals
# --------------------------------------------------------------------------- #
async def test_a_target_postory_holds_without_an_x_id_is_refused(
    db, fake_redis, solo, dispatched
):
    """The received-reply store also holds ``upe:<uuid>`` copies of our own.

    Without this the agent would be allowed to write the draft and the user to
    approve it, and X would refuse ``in_reply_to_tweet_id`` at delivery. The
    code is the CORE's, not a bare ``validation_failed`` — that is what
    ``reply_target_ops.failure`` is for.
    """
    from app.mcp.tools_reply import answer_replies

    _user, connection, _grant = solo
    _received(db, connection, NO_X_ID)
    before = _drafts(db)

    body = await answer_replies(items=[{"reply_to": NO_X_ID, "text": "thanks!"}])

    assert body["will_send"] == 0 and body["refused"] == 1
    error = body["items"][0]["error"]
    assert error["code"] == "reply_target_unavailable"
    assert "without its X id" in error["message"]
    # A refused item writes nothing: the rules run before `create_post`.
    assert _drafts(db) == before


async def test_a_reply_turned_into_a_thread_saves_and_preflight_refuses_it(
    db, fake_redis, solo, dispatched
):
    """Where "refused before anything is saved" WENT.

    ``update_draft`` no longer runs the reply rules — it cannot, it no longer
    takes a target — so a second part is stored like any other edit and the
    refusal moves to the delivery gate. That is the module's stated property
    ("an invalid draft saves, carrying its issues"), and the draft the user
    sees afterwards is still a reply.
    """
    from app.mcp.tools_drafts import get_draft, update_draft
    from app.mcp.tools_publish import preflight_publish

    _user, connection, _grant = solo
    _received(db, connection)
    line = await _answer()

    await update_draft(
        post_id=line["post_id"],
        parts=[{"text": "thanks!"}, {"text": "and more"}],
    )
    full = (await get_draft(post_id=line["post_id"]))["draft"]
    assert len(full["parts"]) == 2, "the thread is stored now, not refused"
    assert full["reply_to"]["id"] == TARGET, "and it is still a reply"

    body = await preflight_publish(post_id=line["post_id"])
    assert body["ok"] is False
    assert "reply_multipart" in [issue["code"] for issue in body["issues"]]


async def test_a_reply_draft_in_a_community_is_refused_at_preflight(
    db, fake_redis, solo
):
    """X refuses a request carrying both a community and a reply target.

    Left to the platform this fails at DELIVERY, after the credit is reserved,
    so the preflight has to hold it — with the typed code, not a bare 400.
    """
    from app.mcp.tools_publish import preflight_publish

    user, connection, _grant = solo
    _received(db, connection)
    draft = _web_reply(db, user, connection, community_id="77")
    db.commit()

    body = await preflight_publish(post_id=str(draft.id))
    assert body["ok"] is False
    assert "reply_with_community" in [issue["code"] for issue in body["issues"]]


# --------------------------------------------------------------------------- #
# the @handle X adds itself (6-AT)
# --------------------------------------------------------------------------- #
async def test_answer_replies_stores_a_reply_without_the_handle_x_prepends(
    db, fake_redis, solo, dispatched
):
    """Prod 2026-09-19: "@author Thanks!" went out as "@author @author Thanks!"."""
    _user, connection, _grant = solo
    _received(db, connection)

    line = await _answer(text="@Fan @fan thank you!")
    assert _post(db, line["post_id"]).content == "thank you!"


async def test_a_draft_with_no_target_keeps_its_leading_mention(db, fake_redis, solo):
    """``_stored_target`` returns ``None`` for a top-level draft, so nothing strips.

    Both halves matter: at create (where there is no target to key on) and on an
    EDIT of a draft that answers nobody — the edit-time strip reads the draft's
    own stored target, so a top-level draft must come through untouched however
    the text is written.
    """
    from app.mcp.tools_drafts import create_draft, update_draft

    _user, connection, _grant = solo
    _received(db, connection)
    for text in ("@someone hi", "@fan hi"):
        created = await create_draft(parts=[{"text": text}])
        assert _post(db, created["draft"]).content == text

    draft = (await create_draft(parts=[{"text": "plain"}]))["draft"]
    await update_draft(post_id=draft["id"], parts=[{"text": "@fan yo"}])
    assert _post(db, draft).content == "@fan yo"


async def test_update_strips_the_handle_using_the_drafts_stored_target(
    db, fake_redis, solo, dispatched
):
    """The edit-time strip — the one path nothing else covers.

    ``answer_replies`` strips at SAVE, but an AI app that reworks the draft
    afterwards re-types the handle the way a human writes a reply. Nothing is
    passed in on an edit (the target is not editable over MCP), so the strip
    keys off the draft's OWN stored target through
    ``drafts_ops._stored_target`` — and it must leave a mention that is not the
    answered author's, and one that is not leading, exactly where it is.
    """
    from app.mcp.tools_drafts import get_draft, update_draft

    _user, connection, _grant = solo
    _received(db, connection)
    line = await _answer()

    await update_draft(
        post_id=line["post_id"], parts=[{"text": "@FAN new words @fan"}]
    )
    full = (await get_draft(post_id=line["post_id"]))["draft"]
    # Leading `@fan` (case-insensitively, however many times) is X's to add; the
    # one inside the sentence is the writer's.
    assert full["parts"][0]["text"] == "new words @fan"
    assert _post(db, line["post_id"]).content == "new words @fan"
    # Editing the text of a reply keeps it a reply.
    assert full["reply_to"]["id"] == TARGET

    # A leading mention of somebody ELSE is the writer's choice, kept as typed.
    await update_draft(
        post_id=line["post_id"], parts=[{"text": "@other @fan hi"}]
    )
    assert _post(db, line["post_id"]).content == "@other @fan hi"


# --------------------------------------------------------------------------- #
# batches
# --------------------------------------------------------------------------- #
# `test_bulk_create_answers_each_reply_once` was deleted here: a
# bulk item can no longer carry a reply target at all (the schema case above
# proves it), so "each reply answered once in a batch" is now `answer_replies`'
# own property — `test_mcp_reply_publish.py::
# test_the_same_reply_twice_in_one_batch_is_refused_before_anything_is_written`
# refuses the duplicate at parse time, before a single draft is written.
#
# `test_update_sets_replaces_and_clears_the_target` went the same way: there is
# no MCP route that sets, replaces or clears a target on an existing draft.
# What survives of it is above — editing a reply draft's text keeps it a reply.


async def test_a_retimed_reply_refusal_keeps_the_core_code(db, fake_redis, solo):
    """The one delivery path whose reply gate RAISES into an MCP tool.

    ``reschedule`` re-affirms a queued reply through
    ``services/publish/retime.validate_retime``, whose gate raises an
    ``HTTPException`` for its web caller. Mapped by status alone that is 409 ->
    ``conflict``, which no client can tell from a dozen other refusals; the agent
    has to know the target was answered so it can offer to cancel instead.
    """
    from app.mcp.tools_bulk import bulk_deliveries
    from tests.factories import make_scheduled_post

    user, connection, _grant = solo
    # Answered by hand on X after the delivery was queued.
    _received(db, connection, answered_reply_id="9001", answered_at=NOW)
    post = _web_reply(db, user, connection, status="scheduled")
    row = make_scheduled_post(
        db,
        user,
        post,
        connection,
        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2),
        created_via="mcp",
        confirmed_settings={"credits_per_delivery": 1.5},
        resolved_parts=[{"text": "thanks!", "media": []}],
    )
    db.commit()

    body = await bulk_deliveries(
        action="reschedule",
        items=[{"scheduled_post_id": str(row.id), "scheduled_at": _soon(180)}],
    )

    assert body["applied"] == 0 and body["refused"] == 1
    assert body["results"][0]["error"]["code"] == "reply_target_answered"


async def test_bulk_deliveries_refuse_to_schedule_a_reply(db, fake_redis, solo):
    from app.mcp.tools_bulk import bulk_deliveries

    user, connection, _grant = solo
    _received(db, connection)
    draft = _web_reply(db, user, connection)
    db.commit()

    body = await bulk_deliveries(
        action="schedule", items=[{"post_id": str(draft.id), "scheduled_at": _soon()}]
    )
    # Answering somebody is a per-reply decision the user reads first, so
    # `answer_replies` is the only way to send one.
    assert body["applied"] == 0 and body["refused"] == 1
    assert body["results"][0]["error"]["code"] == "reply_one_at_a_time"
    assert "answer_replies" in body["results"][0]["error"]["message"]


# --------------------------------------------------------------------------- #
# the reply PACE lane, for real (`real_mcp_guards`)
# --------------------------------------------------------------------------- #
# The autouse `_mcp_guards_off` stubs BOTH lanes, so every other MCP test runs
# neither. These two are the whole proof that the split did what it was for:
# `pace_ops.require_pace_for` reads the post's reply target and sends it to the
# reply lane, and the post lane no longer counts or refuses replies.
def _delivered(db, user, connection, post, *, ago: timedelta):
    """One Postory delivery that already went out, ``ago`` before now.

    A ``success`` publish task is what ``pacing.account_delivery_instants``
    counts at its ``completed_at``; whether it counts on the POST lane or the
    REPLY lane is decided by its post's ``reply_to_platform_post_id``.
    """
    from tests.factories import make_publish_task

    return make_publish_task(
        db,
        user,
        post=post,
        connection=connection,
        status="success",
        completed_at=datetime.now(timezone.utc) - ago,
    )


async def test_a_reply_is_not_held_to_the_ten_minute_post_gap(
    db, fake_redis, solo, dispatched, real_mcp_guards
):
    """The point of the split, and nothing else proved it.

    Two minutes after a post, the POST lane refuses anything
    (``posting_too_often``, 10 minutes). A reply is on its own lane, so it goes
    out — end to end, through the real handshake.
    """
    from app.mcp.tools_publish import preflight_publish, publish_draft
    from tests.factories import make_post

    user, connection, _grant = solo
    _received(db, connection)
    posted = make_post(
        db, user, content="a post from two minutes ago",
        social_connection_id=connection.id,
    )
    _delivered(db, user, connection, posted, ago=timedelta(minutes=2))
    reply = _web_reply(db, user, connection)
    db.commit()

    body = await preflight_publish(post_id=str(reply.id))
    assert body["ok"] is True, body.get("issues")
    # The reply lane's own keys, and no post count — a reply is not on the post
    # budget, so there is none to report (`pace_ops.cost_fields`).
    # No earlier reply on the account: the one previewed is not counted.
    assert body["cost"]["account_replies_in_24h"] == 0, body["cost"]
    assert body["cost"].get("account_posts_in_24h") is None

    sent = await publish_draft(
        post_id=str(reply.id), confirmation_token=body["confirmation_token"]
    )
    assert sent["status"] == "pending", sent
    assert len(dispatched) == 1


async def test_a_reply_thirty_seconds_after_another_reply_is_refused(
    db, fake_redis, solo, dispatched, real_mcp_guards
):
    """The 60-second floor, at the check that actually decides.

    The token is minted while the account is clear, then another reply goes out
    — so the refusal comes from the second check, under ``account_pace_lock``,
    right before the insert. A refusal there costs the user nothing: nothing is
    dispatched and the approval is not burnt.
    """
    from app.mcp.tools_publish import preflight_publish, publish_draft

    user, connection, _grant = solo
    _received(db, connection)
    _received(db, connection, OTHER, author_username="other", text="and this")
    reply = _web_reply(db, user, connection)
    db.commit()

    body = await preflight_publish(post_id=str(reply.id))
    assert body["ok"] is True, body.get("issues")

    earlier = _web_reply(
        db, user, connection, ref=OTHER, content="an earlier answer",
        author_username="other", reply_to_text="and this",
    )
    _delivered(db, user, connection, earlier, ago=timedelta(seconds=30))
    db.commit()

    with pytest.raises(ToolError) as raised:
        await publish_draft(
            post_id=str(reply.id), confirmation_token=body["confirmation_token"]
        )

    refusal = _error(raised)
    assert refusal["code"] == "replying_too_often"
    assert refusal["next_allowed_at"], "the agent is told when to try again"
    assert dispatched == []
