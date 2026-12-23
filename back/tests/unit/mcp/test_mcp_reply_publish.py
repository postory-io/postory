"""``answer_replies`` — the one tool that sends a reply. Two calls, one tool.

What is pinned here is the contract a user's complaint is about ("some
drafts, some 10 min and so on"): a user who approves three replies gets three
replies, the first now and the rest a minute apart, and nothing about the
handshake depends on how long they took to say yes.

* **call 1 sends nothing**, in either approval mode. It mints one token over the
  whole batch and leaves N drafts behind;
* **call 2 sends**, and the times are measured from the CONSUMPTION, not from
  the preview — so the clock is advanced five minutes between the two calls in
  the batch test, and ``mcp_approvals._reconfirm`` still has to match;
* the refusals an agent can act on: a chat token after the user turned browser
  approval on, a browser token before the decision, a duplicate ``reply_to``;
* **both durable retries** — a repeated call 1 reuses its drafts, a repeated
  call 2 rebuilds its answer from the rows rather than from a cache.

The reply RULES (who may be answered) are ``test_mcp_reply_to.py``'s and
``test_reply_target_rules.py``'s; the pace lane is ``reply_pacing``'s own tests.
Both pace lanes are stubbed here by the autouse ``_mcp_guards_off``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.x_received_reply import XReceivedReply
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import dispatched, solo  # noqa: F401

pytestmark = pytest.mark.db

NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)


def _error(raised) -> dict:
    """The error body an MCP client receives (``errors.to_tool_error``)."""
    return json.loads(str(raised.value))


def _received(db, connection, pid: str, **kw) -> XReceivedReply:
    """One reply somebody left on this account's post."""
    row = XReceivedReply(
        user_id=connection.user_id,
        social_connection_id=connection.id,
        platform_post_id=pid,
        conversation_id="4000",
        parent_post_id="4000",
        parent_kind="post",
        parent_text="my post",
        root_is_mine=True,
        author_id=f"9{pid}",
        author_username=kw.pop("author_username", f"fan{pid}"),
        text=kw.pop("text", "nice one!"),
        posted_at=NOW - timedelta(hours=3),
        **kw,
    )
    db.add(row)
    db.flush()
    return row


def _items(*pairs) -> list[dict]:
    return [{"reply_to": ref, "text": text} for ref, text in pairs]


def _tasks(db, user) -> list[PublishTask]:
    db.expire_all()
    return db.query(PublishTask).filter(PublishTask.user_id == user.id).all()


def _queued(db, user) -> list[ScheduledPost]:
    db.expire_all()
    return (
        db.query(ScheduledPost)
        .filter(ScheduledPost.user_id == user.id)
        .order_by(ScheduledPost.scheduled_at)
        .all()
    )


def _drafts(db, user) -> list[Post]:
    db.expire_all()
    return db.query(Post).filter(Post.user_id == user.id).all()


def _browser_mode(db, user) -> None:
    user.mcp_require_browser_approval = True
    db.commit()


def _proposal_id(body: dict) -> str:
    from urllib.parse import parse_qs, urlparse

    return parse_qs(urlparse(body["approval_url"]).query)["proposal"][0]


# --------------------------------------------------------------------------- #
# call 1 — mints, sends nothing
# --------------------------------------------------------------------------- #
async def test_first_call_in_chat_mode_mints_and_sends_nothing(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")

    body = await answer_replies(items=_items(("5001", "thanks!"), ("5002", "ha")))

    assert body["will_send"] == 2 and body["refused"] == 0
    # The public status says a chat yes is still needed — never
    # "approved" before the user has seen this priced preview.
    assert body["approval_required"] is False
    assert body["approval_status"] == "needs_chat_yes" and "approved_via" not in body
    assert body["note"].startswith("The user has NOT yet agreed to this batch")
    from app.mcp import confirm_store
    from app.services.publish_credits import publish_cost

    # A price is named only where a post costs credits (the open edition's is 0).
    assert ("cost.credits_total" in body["note"]) is (publish_cost(user) > 0)
    assert "at least a minute" in body["note"]
    assert body["confirmation_token"] and "approval_url" not in body
    assert body["spacing_seconds"] == 60
    assert [line["offset_seconds"] for line in body["items"]] == [0, 60]

    approved = confirm_store.peek(body["confirmation_token"])["cost"]
    assert body["cost"]["credits_per_delivery"] == approved["credits_per_delivery"]
    assert body["cost"]["credits_per_delivery"] == publish_cost(user)
    assert body["cost"]["credits_total"] == approved["credits_total"]
    assert body["cost"]["credits_total"] == 2 * publish_cost(user)
    assert "credits_available" not in body["cost"]
    # Real drafts, and nothing on its way to X.
    assert len(_drafts(db, user)) == 2
    assert dispatched == [] and _tasks(db, user) == [] and _queued(db, user) == []


async def test_first_call_in_browser_mode_mints_a_proposal_and_sends_nothing(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _browser_mode(db, user)
    _received(db, connection, "5001")
    _received(db, connection, "5002")

    body = await answer_replies(items=_items(("5001", "thanks!"), ("5002", "ha")))

    assert body["approval_required"] is True and body["approval_status"] == "pending"
    assert "/ai-apps/approve?proposal=" in body["approval_url"]
    assert "approved_via" not in body
    assert dispatched == [] and _queued(db, user) == []


# --------------------------------------------------------------------------- #
# call 2 — sends
# --------------------------------------------------------------------------- #
async def test_one_reply_is_one_publish_task_and_no_scheduled_row(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")

    plan = await answer_replies(items=_items(("5001", "thanks!")))
    sent = await answer_replies(confirmation_token=plan["confirmation_token"])

    assert sent["sent"] == 1 and sent["queued"] == 0 and sent["failed"] == 0
    assert sent["results"][0]["kind"] == "sent"
    assert sent["results"][0]["reply_to"] == "5001"
    assert sent["results"][0]["preview"]["reply_to"]["author"] == "fan5001"
    assert sent["results"][0]["preview"]["reply_to"]["text"] == "nice one!"
    assert sent["results"][0]["preview"]["parts"][0]["text"] == "thanks!"
    from app.mcp.widgets import PAYLOAD_KEY, widget_result

    card = widget_result("answer_replies", sent, {})[0][PAYLOAD_KEY]
    assert card["lines"][0]["reply_to"] == {"author": "fan5001", "text": "nice one!"}
    assert card["lines"][0]["parts"][0]["text"] == "thanks!"
    assert "note" not in card["lines"][0]
    assert len(_tasks(db, user)) == 1
    # A single reply goes out NOW — nothing is queued for it.
    assert _queued(db, user) == []
    assert len(dispatched) == 1


async def test_three_replies_are_stamped_from_the_consumption_not_the_preview(
    db, fake_redis, solo, dispatched, monkeypatch
):
    """The user thinks about it for five minutes, then approves.

    The proposal stores OFFSETS, so the two queued rows are +60 s and +120 s
    from the moment of APPROVAL. If they were minted as absolute times at the
    preview, the first would already be overdue here — and if they were
    recomputed at consumption, ``mcp_approvals._reconfirm`` below would have
    read the batch as ``changed`` and the Allow would have failed.
    """
    from app.mcp import reply_send_ops
    from app.mcp.tools_reply import answer_replies
    from app.services.mcp_approvals import decide_approval

    user, connection, _grant = solo
    _browser_mode(db, user)
    for pid in ("5001", "5002", "5003"):
        _received(db, connection, pid)

    plan = await answer_replies(
        items=_items(("5001", "one"), ("5002", "two"), ("5003", "three"))
    )
    assert plan["will_send"] == 3

    later = datetime.now(timezone.utc) + timedelta(minutes=5)
    monkeypatch.setattr(reply_send_ops, "now", lambda: later)
    # The approval page re-checks every item; nothing may read as `changed`.
    decision = decide_approval(db, user, _proposal_id(plan), allow=True)
    assert decision["state"] == "approved", decision
    assert decision["spacing_seconds"] == 60

    sent = await answer_replies(confirmation_token=plan["confirmation_token"])

    assert sent["sent"] == 1 and sent["queued"] == 2 and sent["failed"] == 0
    assert [line["kind"] for line in sent["results"]] == ["sent", "queued", "queued"]
    assert [line["index"] for line in sent["results"]] == [0, 1, 2]
    rows = _queued(db, user)
    assert len(rows) == 2
    offsets = [row.scheduled_at.replace(tzinfo=timezone.utc) - later for row in rows]
    assert offsets == [timedelta(seconds=60), timedelta(seconds=120)]
    # One direct delivery, and it is the FIRST item's.
    assert len(dispatched) == 1
    assert str(rows[0].post_id) != sent["results"][0]["post_id"]


async def test_queued_replies_are_mcp_provenance(db, fake_redis, solo, dispatched):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")

    plan = await answer_replies(items=_items(("5001", "one"), ("5002", "two")))
    await answer_replies(confirmation_token=plan["confirmation_token"])

    rows = _queued(db, user)
    assert len(rows) == 1
    assert rows[0].created_via == "mcp"


# --------------------------------------------------------------------------- #
# the refusals an agent can act on
# --------------------------------------------------------------------------- #
async def test_chat_token_is_refused_once_browser_approval_is_turned_on(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    plan = await answer_replies(items=_items(("5001", "thanks!")))

    _browser_mode(db, user)
    with pytest.raises(ToolError) as raised:
        await answer_replies(confirmation_token=plan["confirmation_token"])

    assert _error(raised)["code"] == "browser_approval_required"
    assert dispatched == []


async def test_browser_token_before_the_decision_is_approval_pending(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _browser_mode(db, user)
    _received(db, connection, "5001")
    plan = await answer_replies(items=_items(("5001", "thanks!")))

    with pytest.raises(ToolError) as raised:
        await answer_replies(confirmation_token=plan["confirmation_token"])

    assert _error(raised)["code"] == "approval_pending"
    assert dispatched == []


async def test_a_batch_whose_reply_changed_while_it_waits_asks_for_a_new_preview(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _browser_mode(db, user)
    _received(db, connection, "5001")
    _received(db, connection, "5002")
    plan = await answer_replies(items=_items(("5001", "one"), ("5002", "two")))
    # A newer preview rewrites the second reply's draft.
    newer = await answer_replies(items=_items(("5002", "two, reworded")))

    with pytest.raises(ToolError) as raised:
        await answer_replies(confirmation_token=plan["confirmation_token"])
    body = _error(raised)
    assert body["code"] == "draft_changed" and "answer_replies again" in body["message"]
    with pytest.raises(ToolError) as raised:
        await answer_replies(confirmation_token=newer["confirmation_token"])
    assert _error(raised)["code"] == "approval_pending"
    assert dispatched == [] and _queued(db, user) == []


async def test_the_same_reply_twice_in_one_batch_is_refused_before_anything_is_written(
    db, fake_redis, solo
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")

    with pytest.raises(ToolError) as raised:
        await answer_replies(items=_items(("5001", "one"), ("5001", "two")))

    body = _error(raised)
    assert body["code"] == "invalid_argument"
    assert body.get("field") == "items[1].reply_to"
    # Refused at parse time: not one draft was created.
    assert _drafts(db, user) == []


async def test_a_refused_item_drops_out_and_the_survivors_keep_contiguous_slots(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5003")

    body = await answer_replies(
        items=_items(("5001", "one"), ("4999", "nobody"), ("5003", "three"))
    )

    assert body["will_send"] == 2 and body["refused"] == 1
    assert [line["will_send"] for line in body["items"]] == [True, False, True]
    assert body["items"][1]["error"]["code"]
    # No minute-wide hole where the refused item would have been.
    assert [line["offset_seconds"] for line in body["items"] if line["will_send"]] == [0, 60]

    sent = await answer_replies(confirmation_token=body["confirmation_token"])
    assert [line["index"] for line in sent["results"]] == [0, 1]
    assert sent["sent"] == 1 and sent["queued"] == 1


async def test_an_x_reply_over_280_on_a_known_free_account_is_refused_alone(
    db, fake_redis, solo, dispatched
):
    """Signal x-reply-over-280-preflight: a reply follows the same X limit as a
    post (`post_length.publish_limit`, `list_accounts` limits.text_max). X told
    us this account is free, so 281+ is refused for that item only, naming the
    limit and the length; the rest of the batch still goes."""
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    connection.subscription_type = "none"
    db.commit()
    _received(db, connection, "5001")
    _received(db, connection, "5002")
    long_text = "a" * 300

    body = await answer_replies(items=_items(("5001", long_text), ("5002", "thanks!")))

    assert body["will_send"] == 1 and body["refused"] == 1
    refused, ok = body["items"]
    assert refused["will_send"] is False and ok["will_send"] is True
    error = refused["error"]
    assert error["code"] == "preflight_failed"
    assert "text_too_long" in [issue["code"] for issue in error["issues"]]
    assert (error["length"], error["limit"]) == (300, 280)
    assert "300" in error["message"] and "280" in error["message"]
    assert body["confirmation_token"]


async def test_an_x_reply_over_280_on_an_unread_tier_warns_like_a_post(
    db, fake_redis, solo, dispatched
):
    """An account whose X subscription is not read may be Premium Basic: like a
    post, the reply passes with the over_280 warning (only 25,000+ refuses)."""
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    assert connection.subscription_type is None
    _received(db, connection, "5001")

    body = await answer_replies(items=_items(("5001", "a" * 300)))

    assert body["will_send"] == 1
    assert "over_280" in [w["code"] for w in body["items"][0]["warnings"]]


async def test_a_reply_rewritten_by_a_newer_preview_names_the_batch_remedy(
    db, fake_redis, solo, dispatched
):
    """(call:2316–2322): a second preview rewrote a reply the first had
    previewed, and the first token was confirmed. The changed item fails as
    draft_changed and must send the model back to answer_replies — the
    single-post preflight_publish is refused by the slot this batch just took."""
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    for pid in ("5001", "5002", "5003"):
        _received(db, connection, pid)

    first = await answer_replies(
        items=_items(("5001", "one"), ("5002", "two"), ("5003", "three"))
    )
    # The newer preview reuses the same drafts and rewrites two of them.
    await answer_replies(items=_items(("5002", "two, warmer"), ("5003", "three, warmer")))

    sent = await answer_replies(confirmation_token=first["confirmation_token"])

    assert sent["sent"] == 1 and sent["queued"] == 0 and sent["failed"] == 2
    assert [line["ok"] for line in sent["results"]] == [True, False, False]
    for line in sent["results"][1:]:
        error = line["error"]
        assert error["code"] == "draft_changed"
        assert "answer_replies" in error["message"]
        assert "Call preflight_publish" not in error["message"]
    assert "2 replies were not sent" in sent["note"]
    assert "answer_replies" in sent["note"]
    # Nothing queued or charged for the changed items.
    assert _queued(db, user) == []
    assert len(dispatched) == 1


# --------------------------------------------------------------------------- #
# both durable retries
# --------------------------------------------------------------------------- #
async def test_repeating_the_first_call_reuses_its_drafts_and_mints_a_fresh_token(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")
    items = _items(("5001", "one"), ("5002", "two"))

    first = await answer_replies(items=items)
    second = await answer_replies(items=items)

    assert len(_drafts(db, user)) == 2, "a repeat must not create a second draft"
    assert [line["post_id"] for line in second["items"]] == [
        line["post_id"] for line in first["items"]
    ]
    # A fresh token over the same drafts: the first one may be the response that
    # was lost, and a token cannot be handed back twice.
    assert second["confirmation_token"] != first["confirmation_token"]
    assert dispatched == []


async def test_repeating_the_first_call_with_new_words_rewrites_the_same_draft(
    db, fake_redis, solo
):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")

    await answer_replies(items=_items(("5001", "one")))
    await answer_replies(items=_items(("5001", "warmer one")))

    drafts = _drafts(db, user)
    assert len(drafts) == 1, "a reworded retry must not leave a second draft"
    assert drafts[0].content == "warmer one"


async def test_a_replayed_second_call_rebuilds_its_answer_from_the_rows(
    db, fake_redis, solo, dispatched, monkeypatch
):
    """The response was lost. The retry must not send anything a second time.

    The token is already spent, so nothing in Redis can answer this — the
    reconstruction reads the delivery rows the derived idempotency keys created.
    ``confirm_store.peek`` is made to raise here so a Redis fast path could not
    quietly be what passes the test.
    """
    from app.mcp import reply_send_ops
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")

    plan = await answer_replies(items=_items(("5001", "one"), ("5002", "two")))
    token = plan["confirmation_token"]
    first = await answer_replies(confirmation_token=token)
    assert first["sent"] == 1 and first["queued"] == 1
    task = _tasks(db, user)[0]
    task.status = "success"
    db.commit()

    monkeypatch.setattr(
        reply_send_ops.confirm_store, "peek", lambda _token: None
    )
    again = await answer_replies(confirmation_token=token)

    assert again["replayed"] is True
    assert again["sent"] == 1 and again["queued"] == 1
    assert [line["post_id"] for line in again["results"]] == [
        line["post_id"] for line in first["results"]
    ]
    assert [line["reply_to"] for line in again["results"]] == ["5001", "5002"]
    assert [line["preview"]["parts"][0]["text"] for line in again["results"]] == ["one", "two"]
    # Nothing was created a second time.
    assert len(_tasks(db, user)) == 1 and len(_queued(db, user)) == 1
    assert len(dispatched) == 1


async def test_replayed_inflight_reply_waits_for_its_outcome(
    db, fake_redis, solo, dispatched, monkeypatch
):
    from app.mcp import reply_send_ops
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    plan = await answer_replies(items=_items(("5001", "one")))
    token = plan["confirmation_token"]
    await answer_replies(confirmation_token=token)

    waited = []

    async def completed(_caller, pending, *, started):
        waited.append(pending)
        return {"status": "success", "permalink": "https://x.com/me/status/9001"}

    monkeypatch.setattr(reply_send_ops.confirm_store, "peek", lambda _token: None)
    monkeypatch.setattr("app.mcp.tools_reply.publish_outcome.await_outcome", completed)
    replay = await answer_replies(confirmation_token=token)

    assert replay["replayed"] is True
    assert waited and waited[0]["task_id"] == replay["results"][0]["task_id"]
    assert replay["results"][0]["status"] == "success"
    assert replay["results"][0]["permalink"] == "https://x.com/me/status/9001"


async def test_replayed_reply_reads_terminal_failure_and_permalink_from_delivery(
    db, fake_redis, solo, dispatched, monkeypatch
):
    from app.mcp import reply_send_ops
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")
    plan = await answer_replies(items=_items(("5001", "one"), ("5002", "two")))
    token = plan["confirmation_token"]
    await answer_replies(confirmation_token=token)
    task = _tasks(db, user)[0]
    scheduled = _queued(db, user)[0]
    task.status = "failed"
    task.last_error = "X refused this reply."
    scheduled.status = "published"
    scheduled.platform_post_url = "https://x.com/me/status/9002"
    db.commit()

    monkeypatch.setattr(reply_send_ops.confirm_store, "peek", lambda _token: None)
    replay = await answer_replies(confirmation_token=token)

    assert replay["replayed"] is True
    assert (replay["sent"], replay["queued"], replay["failed"]) == (0, 1, 1)
    assert replay["results"][0]["ok"] is False
    assert replay["results"][0]["status"] == "failed"
    assert replay["results"][0]["last_error"]
    assert replay["results"][0]["last_error"] != "X refused this reply."
    assert replay["results"][1]["status"] == "published"
    assert replay["results"][1]["permalink"] == "https://x.com/me/status/9002"


# --------------------------------------------------------------------------- #
# the contract the approval page reads
# --------------------------------------------------------------------------- #
async def test_spacing_seconds_reaches_the_approval_endpoint(db, fake_redis, solo):
    """``McpApprovalResponse.spacing_seconds``, through the service the route calls.

    ``mcp_approvals._load`` builds its body from an ALLOWLIST, so a field added
    to the schema alone would be dropped here and the page would render three
    replies as three publish-now deliveries.
    """
    from app.mcp.tools_reply import answer_replies
    from app.schemas.mcp_approval import McpApprovalResponse
    from app.services.mcp_approvals import get_approval

    user, connection, _grant = solo
    _browser_mode(db, user)
    _received(db, connection, "5001")
    _received(db, connection, "5002")

    plan = await answer_replies(items=_items(("5001", "one"), ("5002", "two")))
    body = get_approval(db, user, _proposal_id(plan))

    assert McpApprovalResponse.model_validate(body).spacing_seconds == 60
    assert len(body["items"]) == 2


async def test_a_publish_proposal_carries_no_spacing(db, fake_redis, solo):
    """The field is the reply kind's alone — the page's sentence must not appear
    over an ordinary publish. (A delivery batch has no proposal.)"""
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_publish import preflight_publish
    from app.schemas.mcp_approval import McpApprovalResponse
    from app.services.mcp_approvals import get_approval

    user, _connection, _grant = solo
    _browser_mode(db, user)
    draft = await create_draft(parts=[{"text": "a post"}])
    plan = await preflight_publish(post_id=draft["draft"]["id"])
    body = get_approval(db, user, _proposal_id(plan))

    assert McpApprovalResponse.model_validate(body).spacing_seconds is None


# --------------------------------------------------------------------------- #
# the bell row the user actually reads
# --------------------------------------------------------------------------- #
def _bell(db, user) -> list:
    from app.models.notification import Notification
    from app.services.publish.approval_notify import TYPE_APPROVAL_PENDING

    db.expire_all()
    return (
        db.query(Notification)
        .filter(
            Notification.user_id == user.id,
            Notification.type == TYPE_APPROVAL_PENDING,
        )
        .order_by(Notification.created_at)
        .all()
    )


async def test_a_waiting_reply_batch_says_replies_and_is_the_only_bell_row(
    db, fake_redis, solo
):
    """A reply batch says replies, says ``from`` the user's account (the reply
    goes out from them), and never says "scheduled": the first is sent on
    approval. A schedule batch beside it makes no row at all (was:
    a second "Waiting to schedule N posts" row QA saw stacked on this one).

    ``describe()`` flattens the raw ``replies`` kind to the wire ``bulk`` on
    purpose — every surface reads that one literal.
    """
    from app.mcp.tools_bulk import bulk_deliveries
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_reply import answer_replies

    user, connection, grant_id = solo
    _browser_mode(db, user)
    for pid in ("6001", "6002", "6003"):
        _received(db, connection, pid)

    await answer_replies(
        items=_items(("6001", "one"), ("6002", "two"), ("6003", "three"))
    )
    drafts = [(await create_draft(parts=[{"text": f"a post {n}"}]))["draft"]["id"]
              for n in range(2)]
    at = datetime.now(timezone.utc) + timedelta(hours=2)
    await bulk_deliveries(
        action="schedule",
        items=[{"post_id": draft_id, "scheduled_at": (at + timedelta(minutes=20 * n)).isoformat()}
               for n, draft_id in enumerate(drafts)],
    )

    rows = {row.dedup_key: row for row in _bell(db, user)}
    assert set(rows) == {f"approval:replies:{grant_id}"}
    replies = rows[f"approval:replies:{grant_id}"]
    assert replies.body == (
        "Waiting to send 3 replies from @me. "
        "Nothing is sent until you approve it in Postory; then the first goes "
        "out right away and the rest follow about a minute apart."
    )
    # The wire kind is untouched: the bell, /ai-apps and the approval page all
    # read this one literal and none of them knows a `replies` value.
    assert replies.data["kind"] == "bulk" and replies.data["count"] == 3


async def test_a_single_reply_batch_is_singular_and_has_no_rest_to_follow(
    db, fake_redis, solo
):
    """``answer_replies`` with one item still mints a proposal, so "1 replies"
    and a promise about "the rest" are both reachable copy."""
    from app.mcp.tools_reply import answer_replies

    user, connection, grant_id = solo
    _browser_mode(db, user)
    _received(db, connection, "6101")

    await answer_replies(items=_items(("6101", "just one")))

    row = {row.dedup_key: row for row in _bell(db, user)}[f"approval:replies:{grant_id}"]
    assert row.body == (
        "Waiting to send 1 reply from @me. "
        "Nothing is sent until you approve it in Postory; then it goes out right away."
    )
