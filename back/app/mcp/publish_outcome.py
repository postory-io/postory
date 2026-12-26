"""What ``publish_draft`` answers: the delivery's real outcome, not "queued".

Beside ``publish_ops.py``, on the seam the call has: that module starts a delivery — token, guards, locks, dispatch — and this
one waits for it to land and says what happened.

Why the tool waits at all: answered ``pending`` with "call get_publish_status",
a model does not poll — the worker can fail the row on a dead token a moment
later while the model tells the user the post is on its way. A model cannot be relied on to
poll, so the answer itself carries the outcome in the common case, and a
``pending`` answer says in words that nothing is confirmed.

The rules that are easy to get wrong:

* **the wait is awaited in the tool body, never slept inside a worker
  thread** — ``tools_import.get_import_run``'s pattern: each poll is one short
  session on a worker thread, the sleep between two polls holds no thread, no
  session and no lock. ``run_publish`` has returned — and released
  ``account_pace_lock`` / ``delivery_lock`` — before the first poll;
* **the deadline counts from the start of the call.** ``registry`` wraps the
  tool in ``anyio.fail_after`` at the PUBLISH class's 15 s; a wait that ran into
  it would lose the answer to a ``TimeoutError`` after the post went out. So the
  wait is :data:`MAX_WAIT_S` after the dispatch and never past
  :data:`DEADLINE_S` from the start, leaving room for the last read and the
  audit;
* **the final read is ``delivery_ops.run_get_status``** — the same body, the
  same sanitised ``last_error`` and the same reconnect action
  ``get_publish_status`` gives, so the two tools cannot disagree about one row;
* **credits are reported only when they were charged.** Settlement charges a
  delivery after the platform accepted it (``tasks/publisher/settlement.
  record_publish_task_outcome`` → ``charge_publish_credit``); nothing is held at
  dispatch and a failed delivery — a partial thread included — is never
  charged (``services/publish_credits`` module docstring). So ``credits`` rides
  on ``success`` only.
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

import anyio
import anyio.to_thread

from app.edition_text import sold
from app.mcp.errors import McpFailure
from app.services.publish_failure_codes import may_be_live

logger = logging.getLogger(__name__)

#: How long the tool waits for the worker after the dispatch, in seconds. The
#: worker settles an ordinary post — or refuses a dead token — in well under
#: one; a thread takes a few.
MAX_WAIT_S = 10.0
#: Hard ceiling from the start of the call. The PUBLISH class times out at
#: 15 s (``registry.DEFAULT_TIMEOUTS``); 4 s is left for the final read.
DEADLINE_S = 11.0
#: Between two status polls. One indexed primary-key read per poll.
POLL_INTERVAL_S = 0.4

#: ``PublishTask.status`` is ``pending -> publishing -> success | failed``
#: (``models/publish_task.py``). A partial thread is ``failed`` with
#: ``published_part_count > 0`` — there is no separate status for it.
TERMINAL_STATUSES = frozenset({"success", "failed"})

#: ``{platform}`` is the delivery's platform name (X, Threads, Bluesky, LinkedIn).
SUCCESS_NOTE = "Published: the post is live on {platform}. Give the user the permalink."
SUCCESS_NO_LINK_NOTE = (
    "Published: the post is live on {platform}. The permalink is not recorded "
    "yet; get_publish_status with this task_id returns it."
)
FAILED_NOTE = (
    "NOT published: the delivery failed. Tell the user it failed and why "
    "(last_error). Never say it was posted or is on its way. No credits were "
    "charged."
)
#: The network never said whether it made the post (``may_be_live``).
UNCONFIRMED_NOTE = (
    "NOT confirmed: {platform} never said whether the post went out, so it may "
    "already be live. Tell the user exactly that and ask them to check the "
    "account. Do not publish it again unless they say it is not there."
)
#: A replay (same idempotency key) of a failure that a later delivery of
#: this post to that account replaced (``mcp/superseded``): it went out there.
SUPERSEDED_NOTE = (
    "This attempt failed, but the post went out on {platform} on this account "
    "later: tell the user it is published there, never that it failed or was "
    "not posted. Do not publish it again. list_published has its permalink."
)
#: What a delivery that went out still has to tell its owner, by its ``delivery_note``
#: (``async_delivery.SHOWN_NOTES``); the app says the same on the post's row.
DELIVERY_NOTES = {
    "thumbnail_refused": (
        "YouTube did not accept the cover, so the video shows a frame YouTube picked. Tell the user: a "
        "channel can have its own covers once its phone number is verified in YouTube Studio; then they can "
        "set the cover there. Do not publish the video again for it."
    ),
}
RECONNECT_NOTE = (
    " The {platform} account must be reconnected first: show the user "
    "reconnect_url and hint, then call preflight_publish again once they have."
)
PARTIAL_NOTE = (
    " {done} of {total} parts went out, so the thread is incomplete: send the "
    "user to recovery_url to resume it. Do not publish again."
)
#: A thread with delays (plan decision 2): answered once part 1 is live, with
#: the rest and about when each goes out. Credits, if it costs any, are charged at the end.
WAITING_NOTE = (
    "Part 1 is live on {platform}; the remaining parts go out on their own at the "
    "times in remaining_parts. Give the user the permalink and those times. {charged}"
    "Do not publish again."
)
PENDING_NOTE = (
    "NOT confirmed yet: the delivery is still in progress. Do not tell the user "
    "it was posted. Call get_publish_status with this task_id before reporting "
    "any outcome, and do not publish again."
)


def _row_status(caller, task_id: UUID) -> Optional[str]:
    """The row's status — ``waiting`` for a chain whose next part waits on its
    cursor (part 1 is live: as far as this call waits). A network still processing
    an upload parks on the same cursor with nothing live: keep polling. Its own
    short session."""
    from app.database import SessionLocal
    from app.models.publish_task import PublishTask

    db = SessionLocal()
    try:
        row = (
            db.query(PublishTask.status, PublishTask.next_part_at, PublishTask.published_part_count)
            .filter(PublishTask.id == task_id, PublishTask.user_id == caller.user_id)
            .first()
        )
        if row is None:
            return None
        parked = row.status == "publishing" and row.next_part_at is not None
        return "waiting" if parked and row.published_part_count else row.status
    finally:
        db.close()


def outcome_body(dispatch: dict, status: Optional[dict]) -> dict:
    """The answer: ``dispatch`` (``publish_ops._dispatch_body``) with the row's
    real state from ``status`` (``run_get_status``'s body) merged in.

    ``status`` is None when the final read could not be made — then nothing is
    confirmed, and the answer says so.
    """
    from app.mcp.accounts import platform_name

    body = {key: value for key, value in dispatch.items() if key not in ("note", "credits")}
    state = (status or {}).get("status") or dispatch.get("status") or "pending"
    name = platform_name((status or {}).get("platform") or "x")
    body["status"] = state
    if status is not None and status.get("remaining_parts"):
        body["status"] = "waiting"
        body["permalink"] = status.get("permalink")
        body["platform_post_ids"] = list(status.get("platform_post_ids") or [])
        body["published_part_count"] = int(status.get("published_part_count") or 0)
        body["part_count"] = status.get("part_count")
        body["next_part_at"] = status.get("next_part_at")
        body["remaining_parts"] = status["remaining_parts"]
        charged = sold("Credits are charged when the thread finishes. ") if dispatch.get("credits") else ""
        body["note"] = WAITING_NOTE.format(platform=name, charged=charged)
        return body
    if status is None or state not in TERMINAL_STATUSES:
        body["note"] = PENDING_NOTE
        body["hint_id"] = "publish_pending"
        return body
    if state == "success":
        body["permalink"] = status.get("permalink")
        body["platform_post_ids"] = list(status.get("platform_post_ids") or [])
        if dispatch.get("credits") is not None:
            # The approved price — what settlement charges an MCP delivery
            # (`publish_ops.approved_credits`). Absent on a replay, as before.
            body["credits"] = dispatch["credits"]
        note = SUCCESS_NOTE if body["permalink"] else SUCCESS_NO_LINK_NOTE
        body["note"] = note.format(platform=name)
        extra = DELIVERY_NOTES.get(status.get("delivery_note"))
        if extra:
            body["delivery_note"] = status["delivery_note"]
            body["note"] += f" {extra}"
        if not body["permalink"]:
            body["hint_id"] = "published_no_link"
        return body

    body["last_error"] = status.get("last_error")
    if status.get("superseded") is True:
        # History, not work: no reconnect, partial recovery or retry for it.
        body["superseded"] = True
        body["platform"] = status.get("platform") or "x"
        body["note"] = SUPERSEDED_NOTE.format(platform=name)
        body["hint_id"] = "publish_superseded"
        return body
    body["needs_reconnect"] = bool(status.get("needs_reconnect"))
    unconfirmed = may_be_live(status.get("failure_code"), status.get("media_reason"))
    note = UNCONFIRMED_NOTE.format(platform=name) if unconfirmed else FAILED_NOTE
    done = int(status.get("published_part_count") or 0)
    if body["needs_reconnect"]:
        body["reconnect_url"] = status.get("reconnect_url")
        body["hint"] = status.get("hint")
        # Which account to reconnect, as a slug: the /api/v1 note names it too.
        body["platform"] = status.get("platform") or "x"
        note += RECONNECT_NOTE.format(platform=name)
        # The one assembled note that names a tool: /api/v1 words it as routes
        # (``api/v1_rest_text.py``), by this id, never by the words.
        if not unconfirmed:
            body["hint_id"] = "publish_failed_reconnect_partial" if done > 0 else "publish_failed_reconnect"
    if done > 0:
        from app.mcp.links import draft_url

        total = status.get("part_count") or done
        body["published_part_count"] = done
        body["part_count"] = total
        body["platform_post_ids"] = list(status.get("platform_post_ids") or [])
        if status.get("permalink"):
            body["permalink"] = status["permalink"]
        # The same recovery `publish_guards.require_no_partial_delivery` hands
        # out when the next publish of this post is refused.
        body["recovery_url"] = draft_url(dispatch["post_id"])
        note += PARTIAL_NOTE.format(done=done, total=total)
    body["note"] = note
    return body


def read_outcome(caller, dispatch: dict) -> dict:
    """One full read of the row, shaped as the answer. Worker-thread body."""
    from app.mcp import delivery_ops

    # A chain waiting between parts answers `waiting` with `remaining_parts`
    # from the status read itself (`publish/status._mark_waiting`).
    status = delivery_ops.run_get_status(caller, UUID(dispatch["task_id"]))
    return outcome_body(dispatch, status)


async def await_outcome(caller, dispatch: dict, *, started: float) -> dict:
    """Poll the row until it is terminal or the wait runs out, then answer.

    ``started`` is ``anyio.current_time()`` at the start of the tool call. A
    replayed idempotency key comes through here too: a row that has already
    landed answers on the first poll, and one still in flight gets the same
    wait a fresh dispatch does — the caller retrying a lost response wants the
    outcome just as much.
    """
    task_id = UUID(dispatch["task_id"])
    deadline = min(anyio.current_time() + MAX_WAIT_S, started + DEADLINE_S)
    state = dispatch.get("status")
    while state not in TERMINAL_STATUSES and state != "waiting":
        try:
            state = await anyio.to_thread.run_sync(_row_status, caller, task_id)
        except Exception:  # noqa: BLE001 — a failed poll ends the wait, not the call
            logger.error(
                "MCP publish outcome poll failed for task %s", task_id, exc_info=True
            )
            break
        if state in TERMINAL_STATUSES or state == "waiting" or anyio.current_time() >= deadline:
            break
        await anyio.sleep(POLL_INTERVAL_S)
    try:
        return await anyio.to_thread.run_sync(read_outcome, caller, dispatch)
    except McpFailure:
        # The row is the caller's own and was just written; a refusal here
        # means scope moved under the call. Nothing is confirmed — say so.
        return outcome_body(dispatch, None)
    except Exception:  # noqa: BLE001 — the post may be live; never lose the answer
        logger.error(
            "MCP publish outcome read failed for task %s", task_id, exc_info=True
        )
        return outcome_body(dispatch, None)


__all__ = [
    "DEADLINE_S",
    "MAX_WAIT_S",
    "POLL_INTERVAL_S",
    "TERMINAL_STATUSES",
    "await_outcome",
    "outcome_body",
    "read_outcome",
]
