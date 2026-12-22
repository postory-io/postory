"""MCP tool: ``answer_replies`` — the one tool that sends a reply.

Replying through an AI app used to mean ``create_draft`` (which one of the ten
drafts was it?), ``preflight_publish``, ``publish_draft``, and then a ten-minute
wait per reply because a reply was paced as a post. Three tools, one reply, and
a user who could not tell what had been sent. This is one call, and it answers
up to ten received replies:

* **no ``confirmation_token``** — nothing is sent. Every item is drafted,
  preflighted and priced, and ONE confirmation comes back for the whole batch;
* **with the token** — the batch uses the next free account slots. The first reply
  is sent immediately only when idle; queued replies stay at least a minute apart
  (``services/publish/reply_pacing.py``), not the ten-minute post pace.

There is no reply draft step on this surface: a reply is written, approved and
sent in one exchange, so a "reply draft" is only something to lose track of.
``create_draft`` refuses ``reply_to``: this tool is the
only way an AI app replies. On the web a pending reply is shown under the
reply it answers (Data page), never in the Drafts tabs.

This module is the SURFACE — schema, docstring, parsing, the audit summary and
the wait for item 0's outcome. The work is ``reply_plan_ops.py`` (call 1) and
``reply_send_ops.py`` (call 2), over the design in ``reply_publish_ops.py``.
"""

from __future__ import annotations

from typing import Annotated, Optional
from uuid import UUID

import anyio
import anyio.to_thread
from pydantic import Field, TypeAdapter, ValidationError

from app.mcp import publish_outcome, reply_plan_ops, reply_send_ops, reply_target_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import invalid_argument, parse_idempotency_key, parse_uuid
from app.mcp.errors import McpFailure
from app.mcp.input_validation import InputModel, validation_issues
from app.mcp.registry import (
    SCOPE_PUBLISH, RateClass, ToolClass, default_args_summary, mcp_tool,
)
from app.mcp.reply_publish_ops import MAX_ITEMS
from app.mcp.draft_inputs import PART_TEXT_CAP
from app.mcp.tools_publish import ConnectionId, IdempotencyKey
from app.services.mcp_activity_replies import SCHEDULE_OUTCOME, TASK_OUTCOME

#: Same shape as every other token parameter on this surface — and optional
#: here, because the FIRST call is the one that has no token yet.
ReplyToken = Annotated[Optional[str], Field(max_length=128)]

#: A batch takes about a minute per item to go out; the plan call preflights
#: every one of them. The per-class 15 s would cut a batch of ten in half.
TIMEOUT_S = 30.0


class ReplyItem(InputModel):
    # One reply: who it answers, and what to say. No docstring: it was served
    # in the schema, and the tool's docstring says it (paid with it).

    reply_to: Annotated[str, Field(max_length=reply_target_ops.REPLY_TARGET_MAX_LEN)]
    text: Annotated[str, Field(min_length=1, max_length=PART_TEXT_CAP)]


ReplyItems = Annotated[list[ReplyItem], Field(min_length=1, max_length=MAX_ITEMS)]


def _items(raw) -> list[dict]:
    """The batch as plain dicts, with the refusals an agent can act on.

    A duplicate ``reply_to`` is refused HERE rather than by the claim lock: the
    lock would let the first item through and refuse the second
    ``reply_target_taken``, which reads as "somebody else got there" for a
    collision the caller made inside its own call.
    """
    if not raw:
        raise invalid_argument(
            "items must hold at least one reply, each with reply_to and text."
        )
    if len(raw) > MAX_ITEMS:
        raise McpFailure(
            f"A batch answers at most {MAX_ITEMS} replies. Send the rest in a "
            f"second answer_replies call, after this one is approved.",
            code="invalid_argument", message_id="reply_batch_max",
        )
    try:
        rows = TypeAdapter(list[ReplyItem]).validate_python(raw)
    except ValidationError as exc:
        raise McpFailure(
            "items are not shaped as expected.",
            code="invalid_argument",
            issues=validation_issues(exc, set(ReplyItem.model_fields), "items"),
        ) from None
    out, seen = [], set()
    for index, row in enumerate(rows):
        if row.reply_to in seen:
            raise McpFailure(
                f"items[{index}].reply_to is in this batch twice. One reply can "
                f"be answered once — merge the two answers into one item.",
                code="invalid_argument", field=f"items[{index}].reply_to",
            )
        seen.add(row.reply_to)
        out.append({"reply_to": row.reply_to, "text": row.text})
    return out


def _reply_summary(kwargs: dict) -> dict:
    """The audit summary: how many replies, never a word of what they said.

    ``default_args_summary`` records a list as ``{key}_count`` and a string as
    ``{key}_len``, so the reply text never reaches the audit table through it —
    and the confirmation token, a bearer credential for one batch, is taken out
    the way ``tools_publish._confirm_free_summary`` takes it out.
    """
    safe = {k: v for k, v in kwargs.items() if k != "confirmation_token"}
    out = default_args_summary(safe)
    if kwargs.get("confirmation_token"):
        out["confirmation_token_len"] = len(str(kwargs["confirmation_token"]))
    return out


#: The status words — shared with the Activity page's read-time join, which
#: must not grow a second set (``services/mcp_activity_replies.py``).
_TASK_STATUS = TASK_OUTCOME
_SCHEDULE_STATUS = SCHEDULE_OUTCOME

#: The two tables one batch writes, keyed by the result line's own ``kind``:
#: ``(id field, the word that names the table, its status vocabulary)``. Item 0
#: is a ``publish_tasks`` row and items 1..N-1 are ``scheduled_posts`` rows, so
#: an id alone would be ambiguous across two tables — the word in the KEY is
#: what tells them apart, and it says which tool takes that id:
#: ``task`` → ``get_publish_status``, ``schedule`` → ``list_scheduled``.
_DELIVERY_KINDS = {
    "sent": ("task_id", "task", _TASK_STATUS),
    "queued": ("scheduled_post_id", "schedule", _SCHEDULE_STATUS),
}


def _delivery_keys(result: dict) -> dict:
    """Every delivery this batch wrote, named individually with its outcome.

    ``delivery_03_schedule_scheduled_id`` — slot, table, resolved outcome, and
    the row's id as the value. Ids and our own vocabulary only: no reply text
    and no answered author's handle is read here at all (``mcp/audit.py``, "no
    content, ever").

    The shape is forced, and both halves of it were measured against
    ``services/mcp_activity.safe_metadata`` rather than assumed:

    * **one scalar key per delivery, never a list** — ``safe_metadata`` drops a
      list silently, so an array would look built and record nothing;
    * **the value is the bare id and the outcome rides in the KEY** — a string
      survives ``safe_metadata`` only under an id-shaped key with an id-shaped
      value, so a compound ``"task:<uuid>:posted"`` value is dropped just as
      silently, and a separate ``delivery_03_status`` key holding a word is
      dropped too. Ten ids AND ten status keys would not fit
      ``audit.MAX_SUMMARY_KEYS`` (24) either: 10 + 10 + the counts + the args
      is 29. One key per delivery is 19 at worst, with five to spare.

    A failure that never reached a table has no id to name and stays in
    ``failed``; item 0's delivery is named even when its awaited outcome is
    ``error``, because that row exists and is the one the user will ask about.
    """
    out: dict = {}
    for line in result.get("results") or []:
        if not isinstance(line, dict):
            continue
        spec = _DELIVERY_KINDS.get(line.get("kind"))
        if spec is None:
            continue
        field, table, vocab = spec
        try:
            slot = int(line["index"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= slot < MAX_ITEMS or not line.get(field):
            continue
        try:
            row_id = str(UUID(str(line[field])))
        except (TypeError, ValueError):
            continue
        outcome = vocab.get(str(line.get("status") or ""))
        name = f"delivery_{slot + 1:02d}_{table}"
        out[f"{name}_{outcome}_id" if outcome else f"{name}_id"] = row_id
    return out


def _reply_result_summary(result) -> dict:
    """What the batch did, for the activity log.

    The counts say eight replies happened; ``_delivery_keys`` says which eight,
    so the Activity row is the history of a batch and not just its arithmetic.
    Counts first: ``safe_metadata`` truncates at its 24th key, and a truncated
    tail must never be able to cost the row its totals.
    """
    if not isinstance(result, dict):
        return {}
    out = {
        key: result[key]
        for key in ("sent", "queued", "failed", "will_send", "refused", "credits")
        if result.get(key) is not None
    }
    if result.get("approval_mode"):
        out["approval_mode"] = result["approval_mode"]
    out.update(_delivery_keys(result))
    return out


def _reply_targets(kwargs: dict, result) -> dict:
    """The first accepted reply's post and delivery for audit target columns.

    A batch has up to ten posts and the columns hold one, so they name the reply
    the user sees first, whether dispatched or queued. The rest are
    reachable from it through the activity row's ``sent``/``queued`` counts and
    ``list_scheduled``.
    """
    out: dict = {}
    if not isinstance(result, dict):
        return out
    first = next(
        (line for line in result.get("results") or [] if line.get("ok")), None
    )
    if first is None:
        return out
    for key, raw in (
        ("target_post_id", first.get("post_id")),
        ("target_publish_task_id", first.get("task_id")),
        ("target_scheduled_post_id", first.get("scheduled_post_id")),
    ):
        try:
            if raw:
                out[key] = UUID(str(raw))
        except ValueError:
            continue
    return out


@mcp_tool(
    title="Answer replies",
    scope=SCOPE_PUBLISH,
    tool_class=ToolClass.PUBLISH,
    rate_class=RateClass.WRITE,
    # The confirmed call puts replies on X, Threads or Bluesky — it leaves Postory.
    open_world=True,
    # A sent reply cannot be taken back from here.
    destructive=True,
    timeout_s=TIMEOUT_S,
    summarize_args=_reply_summary,
    summarize_result=_reply_result_summary,
    extract_targets=_reply_targets,
)
async def answer_replies(
    items: Optional[ReplyItems] = None,
    connection_id: ConnectionId = None,
    confirmation_token: ReplyToken = None,
    idempotency_key: IdempotencyKey = None,
) -> dict:
    """Answer up to 10 replies the user received on {networks_with:replies}. Two
    calls, one tool.

    **First call it without `confirmation_token`.** Nothing is sent: every item
    is checked[$ and priced$], and you get a `preview` per reply
    or its `error`, [$`cost`, $]and one `confirmation_token` for
    the batch.

    - **`approval_url` returned**: the user approves the batch in Postory at that
      link, by hand; a yes in the chat does not count.
    - **no `approval_url`**: the user approves in the chat: they see every reply (who
      it answers and the exact text)[$, any `cost.credits_total`$] and that replies use the
      account queue, at least a minute apart. The second call follows a yes given
      after they saw [$that price|them$], not one given before.

    **Then call it with `confirmation_token`** (single-use, 10 minutes).
    `items` is ignored then: the approved batch is what is sent. The first
    reply is published and waited for only if its slot is free; otherwise all
    are queued at least a minute apart. Only `status: "success"` on a `sent`
    reply is live; for anything else `get_publish_status` with its `task_id` tells whether it went out. A `queued` reply is not out
    yet; `list_scheduled` shows it.

    `items` is `{reply_to, text}`: `reply_to` is the received reply's id from
    `get_replies_to_answer`, never twice in a batch. Write `text` WITHOUT a
    leading `@handle` (X adds it); the other networks send the text as
    written. It fits `list_accounts` limits.text_max like a post; one over it
    is refused alone. Repeating the first call reuses its draft, so a reworded retry is
    free; `idempotency_key` makes a retry of the second call safe.

    **Reply pace, per account, no override:** 1 minute apart
    (`replying_too_often`), 50 per 24 hours (`reply_daily_limit`), apart
    from the posting pace; every reply Postory sends counts, the web
    app included. A refusal carries `next_allowed_at`, the time it may go. Cancel queued replies with `bulk_deliveries` action `cancel`.
    """
    caller = resolve_caller()
    if confirmation_token:
        started = anyio.current_time()
        body = await anyio.to_thread.run_sync(
            reply_send_ops.run_send, caller,
            {"confirmation_token": confirmation_token,
             "idempotency_key": parse_idempotency_key(idempotency_key)},
        )
        return await _with_outcome(caller, body, started=started)
    return await anyio.to_thread.run_sync(
        reply_plan_ops.run_plan, caller,
        {"items": _items(items),
         "connection_id": parse_uuid(connection_id, "connection_id")},
    )


async def _with_outcome(caller, body: dict, *, started: float) -> dict:
    """Wait for the reply that was sent NOW, and fold its outcome into item 0.

    The wait is HERE, awaited, after ``run_send`` released its locks and its
    session — the same rule ``publish_draft`` follows. Only the first reply is
    waited for: the rest are queued rows with nothing to wait for yet.
    """
    pending = body.pop("_pending", None)
    if pending is None:
        return body
    # Kept off the dispatch: ``outcome_body`` would copy it onto item 0.
    item_credits = float(pending.pop("credits", 0) or 0)
    outcome = await publish_outcome.await_outcome(caller, pending, started=started)
    for line in body.get("results") or []:
        if line.get("index") != 0:
            continue
        line.update({
            key: value for key, value in outcome.items()
            if key not in ("index", "reply_to", "kind", "ok")
        })
        if outcome.get("status") == "failed":
            # Dispatched but not published. Counting it as sent is the lie this
            # tool exists to stop: the answer says failed, and so do the counts.
            line["ok"] = False
            body["sent"] = max(0, int(body.get("sent") or 0) - 1)
            body["failed"] = int(body.get("failed") or 0) + 1
            # No charge is made for a failed delivery, so it leaves the cost
            # the model repeats, rounded like ``_charged_credits``.
            credits = round(float(body.get("credits") or 0) - item_credits, 2)
            if credits > 0:
                body["credits"] = credits
            else:
                body.pop("credits", None)
    return body


__all__ = ["MAX_ITEMS", "ReplyItem", "answer_replies"]
