"""The runs half of the refresh surface: read one, list them, cancel one.

``import_ops.py`` starts a refresh; this module is everything
an agent does afterwards — watch the run, list what ran, stop one. It imports
the money helpers from there rather than restating them.

Two things here are not obvious:

* **``get_import_run`` long-polls, and the wait is the TOOL's, not this
  module's.** A 1,000-item import takes minutes and an agent that polls a tool
  every second burns its own turn budget, so the call itself waits (``wait_s``,
  capped at :data:`MAX_WAIT_S`, under the tool's own 30 s timeout). The waiting
  lives in the async tool body (``tools_import.get_import_run``), which
  ``await``s :data:`POLL_INTERVAL_S` and re-enters :func:`run_get` for each
  poll: every poll is its own short session, opened for one read and closed.
  It used to be a single ``anyio.to_thread.run_sync`` that slept INSIDE the
  worker thread, which pinned one of the 40 shared threads for the whole 25
  seconds — four waiting agents and a tenth of the pool was asleep. Awaiting
  instead also makes the wait cancellable, so the tool's own timeout and a
  client that disconnects now actually end it. The old rule that the read
  transaction must be rolled back before each wait is satisfied by
  construction: there is no transaction between two polls at all.
* **``fail_stale_runs`` runs first**, exactly as ``GET /{id}/data`` does. A run
  whose worker died leaves a hold nothing else settles, and it would otherwise
  be reported as live to an agent that then refuses to start anything.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from app.mcp import identity
from app.mcp.common import (
    bad_cursor,
    decode_cursor,
    encode_cursor,
    iso,
    page_envelope,
    ARCHIVE_PLATFORMS,
    read_connections,
)
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.mcp.import_ops import _credits, _session, pending_charge
from app.edition_text import sold

#: The longest ``get_import_run`` will wait, in seconds. The tool's own timeout
#: is 30 s, so this leaves room for the queries around the wait.
MAX_WAIT_S = 25
#: How often the row is re-read while waiting — the tool awaits this between
#: calls to :func:`run_get`. A second is the resolution the drawer polls at,
#: and an import's steps are minutes long.
POLL_INTERVAL_S = 1.0

#: ``list_import_runs`` paging.
LIST_CAP = 50
LIST_DEFAULT = 20

#: The drawer's own words for a failed run (`dataRunLabels.ts` ERROR_LABEL), so
#: an agent reporting a failure and the Activity tab beside it say the same
#: thing. An unknown code degrades to its words rather than to a raw slug.
#:
#: **Every key here is a code something actually writes.** The map was the web
#: twin's, and that twin carries HTTP codes and `credit_limit` no writer of
#: `error_code` in this product emits — while four codes that ARE written had no
#: words at all and reached the user as a slug. The written set is
#: `grep -rn "error_code=" app/services/x_data app/services/account_voice.py app/tasks/x_import.py`:
#: cancelled · stale · internal · fetch_failed · enqueue_failed · timeout ·
#: at_capacity · user_unavailable · voice_not_built. Keep it that way — a key for a code nobody writes is dead
#: weight, and a written code with no key is the failure a user cannot read.
_ERROR_LABEL = {
    "at_capacity": "provider busy",
    "cancelled": "cancelled",
    "enqueue_failed": "could not start",
    "fetch_failed": "X did not return the data",
    "internal": "something went wrong on our side",
    # Two codes, one outcome the user sees: `stale` is the reaper finding a run
    # whose worker died, `timeout` is the task giving up on itself.
    "stale": "timed out",
    "timeout": "timed out",
    # X answered for the account itself: protected, suspended or withheld.
    "user_unavailable": "X isn't showing this account's posts publicly",
    # Threads refused the token: the user reconnects it.
    "token_expired": "the account needs reconnecting",
    # A writing-profile rebuild whose model call built nothing (`account_voice._land`).
    "voice_not_built": "the writing profile could not be built" + sold("; nothing was charged"),
}


def error_label(code: Optional[str], platform: Optional[str] = "x") -> Optional[str]:
    if not code:
        return None
    # X is read through Postory's data provider (the generic label); another
    # network through its own API, which the label then names.
    if code == "fetch_failed" and platform and platform != "x":
        from app.mcp.accounts import platform_name

        return f"{platform_name(platform)} did not return the data"
    return _ERROR_LABEL.get(code) or code.replace("_", " ")


def _owned_run(db, caller, run_id: UUID):
    """The run, scoped to the CALLER's own rows.

    Scoped on ``user_id`` rather than on the connection, and the refusal is the
    uniform ``not_found``: a run id that belongs to someone else must not be
    distinguishable from one that does not exist.

    The connection is joined for its handle alone — ``get_import_run`` and
    ``cancel_import`` take no ``connection_id`` (their docstrings say so), which
    is exactly when an agent cannot otherwise tell which account it is on. An
    outer join: ``XImportRun.social_connection_id`` is nullable.
    """
    from app.models.social_connection import SocialConnection
    from app.models.x_import import XImportRun

    row = (
        db.query(XImportRun, SocialConnection.platform_username, SocialConnection.platform)
        .outerjoin(
            SocialConnection, SocialConnection.id == XImportRun.social_connection_id
        )
        .filter(XImportRun.id == run_id, XImportRun.user_id == caller.user_id)
        .one_or_none()
    )
    if row is None:
        raise McpFailure("That run was not found.", code="not_found")
    run, handle, platform = row
    identity.note_handle(handle, platform or "x")
    return run


def trim_run(run) -> dict:
    """``read.serialize_run`` trimmed to what an agent can act on.

    The drawer's payload carries progress pages, requested counts and the
    result JSON; an agent needs what the run is, how far it got, what it
    brought back and what it cost.

    And only the parts of that which are TRUE of this run — a page of 20 runs
    is read by a model, and every key it has to read past is a key it pays for.
    A finished run's ``progress`` is always "done, 100 %" and its ``started_at``
    is a timestamp nothing can act on, so both are dropped once the run is
    terminal; a null ``error_code`` is absent rather than null; and ``new`` and
    ``seen`` list only the streams with a number in them.

    Two deliberate exceptions. ``new`` itself is always present, ``{}`` and
    all: "this run brought nothing" is a fact an agent has to be able to state,
    and an absent key would read as "not known". And ``new`` is NOT filtered by
    the run's ``streams`` — a walk over ``received_replies`` legitimately saves
    posts and replies alongside them, and hiding those would contradict the
    archive the next tool reads.
    """
    from app.services.x_data import metrics_refresh, metrics_window, read, runs

    row = read.serialize_run(run, detail=False)
    terminal = row["status"] in runs.TERMINAL_STATUSES
    # A writing-profile rebuild walks no stream: no mode, streams or `new`.
    rebuild = row["kind"] == "voice"
    body = {
        "id": row["id"],
        "kind": row["kind"],
        "trigger": row["trigger"],
        "mode": row["mode"],
        "status": row["status"],
        "streams": row["streams"],
    }
    if rebuild:
        del body["mode"], body["streams"]
    if not terminal:
        body["progress"] = {
            "step": row["progress"]["step"],
            "pct": row["progress"]["pct"],
        }
        # A stop asked of a walk still running: true until it lands.
        if getattr(run, "cancel_requested", False):
            body["cancel_requested"] = True
    if not rebuild:
        body["new"] = {
            stream: row[f"new_{stream}"]
            for stream in ("posts", "replies", "received_replies")
            if row[f"new_{stream}"]
        }
    metrics = metrics_refresh.summary(getattr(run, "result_json", None))
    if metrics:
        body["metrics_refresh"] = metrics
    # An update's window pass: held items whose counts it re-read, free.
    window = metrics_window.refreshed_counts(getattr(run, "result_json", None))
    if window:
        body["counts_refreshed"] = window
    skipped = _skipped(getattr(run, "result_json", None))
    if skipped:
        body["skipped"] = skipped
    body["credits_reserved"] = _credits(row["credit_budget"])
    # A live run has charged nothing YET: its 0 would read as "free".
    charge = None if terminal else pending_charge(row["credit_budget"])
    if charge:
        body["charge"] = charge
    else:
        body["credits_charged"] = _credits(row["credits_charged"])
    if row["error_code"]:
        body["error_code"] = row["error_code"]
    body["created_at"] = iso(row["created_at"])
    if not terminal:
        body["started_at"] = iso(row["started_at"])
    body["completed_at"] = iso(row["completed_at"])
    return body


#: A Threads account that never granted reading replies (``_skipped``).
REPLIES_SKIPPED = (
    "Threads has not given Postory permission to read this account's replies, "
    "so this run skips them; reconnecting Threads grants it"
)


def _skipped(result_json) -> dict:
    """``{stream: why}`` for a stream the walk skipped on purpose (a Threads
    account that never granted reading replies)."""
    from app.services.x_data.pages_platform import REPLY_PERMISSION_MISSING

    out = {}
    for stream in ("replies", "received_replies"):
        block = (result_json or {}).get(stream) if isinstance(result_json, dict) else None
        if isinstance(block, dict) and block.get("stop_reason") == REPLY_PERMISSION_MISSING:
            out[stream] = f"{REPLIES_SKIPPED}."
    return out


def _duration_s(run) -> Optional[int]:
    start = run.started_at or run.created_at
    if start is None or run.completed_at is None:
        return None
    return max(0, int((run.completed_at - start).total_seconds()))


def _result(db, caller, run) -> dict:
    """What a finished run cost — ONLY what is not already in the body.

    ``trim_run`` above puts ``new``, ``seen``, ``credits_reserved``,
    ``credits_charged`` and ``error_code`` at the top level of the SAME body,
    so restating them here was every one of those numbers twice in one
    response (measured 2026-09-17). What is left is what only a settled run can
    say: what the hold gave back, what the user has now, how long it took, and
    a failure's plain words.

    The ``result`` KEY itself still appears on every terminal run, empty of
    duplicates or not: ``tools_import.get_import_run`` polls on
    ``"result" not in body``, so its presence IS the terminal test.
    """
    from app.models.user import User
    from app.services.plan_limits import credits_remaining

    reserved = float(run.credit_budget or 0)
    charged = float(run.credits_charged or 0)
    user = db.query(User).filter(User.id == caller.user_id).first()
    body = {
        # What the hold gave back. A run almost always settles well below its
        # ceiling, and the difference is the number a user asks about.
        "credits_returned": _credits(max(0.0, reserved - charged)),
        # None when the plan has no ceiling — `null`, never a number.
        "credits_available_after": _credits(
            credits_remaining(db, user) if user is not None else None
        ),
        "duration_s": _duration_s(run),
    }
    # The drawer's own words for the code `trim_run` already carries; absent on
    # a run that did not fail, like the code itself.
    if run.error_code:
        from app.models.social_connection import SocialConnection

        platform = (
            db.query(SocialConnection.platform)
            .filter(SocialConnection.id == run.social_connection_id)
            .scalar()
        )
        body["error_label"] = error_label(run.error_code, platform)
    return body


def run_get(caller, run_id: UUID, repair: bool = True) -> dict:
    """One import run — ONE read, in its own session, never a wait.

    ``get_import_run``'s ``wait_s`` is implemented by the tool calling this
    repeatedly with an ``await`` in between (module docstring), so what this
    has to be is cheap and short: open a session, read the row, close it. That
    is what lets a 25-second wait cost about half a millisecond of a worker
    thread per second waited instead of the whole 25 seconds of one.

    ``repair`` is the read-repair the drawer's ``GET /{connection_id}/data``
    does. It is worth its query on the FIRST read of a call — a run whose
    worker died would otherwise be reported as live — and worth nothing on the
    polls after it, which is the second the reaper's own window is measured in
    minutes; the tool passes ``False`` for those, which is exactly what the old
    in-thread loop did (it repaired once, then re-read).
    """
    from app.services.x_data import runs

    db = _session()
    try:
        run = _owned_run(db, caller, run_id)
        if repair:
            # The rollback is what makes the re-read see the repair rather than
            # the snapshot this session opened on its first statement.
            runs.fail_stale_runs(db, connection_id=run.social_connection_id)
            db.rollback()
            run = _owned_run(db, caller, run_id)

        body = trim_run(run)
        if run.status in runs.TERMINAL_STATUSES:
            body["result"] = _result(db, caller, run)
        return body
    finally:
        db.close()


def _decode(cursor: Optional[str]) -> Optional[tuple[datetime, UUID]]:
    payload = decode_cursor(cursor)
    if not payload:
        return None
    try:
        return datetime.fromisoformat(str(payload["ca"])), UUID(str(payload["id"]))
    except (KeyError, TypeError, ValueError):
        raise bad_cursor()


def run_list(
    caller,
    connection_id: Optional[UUID],
    *,
    limit: int,
    cursor: Optional[str],
    kind: Optional[str] = None,
    trigger: Optional[str] = None,
) -> dict:
    """The drawer's Activity tab: what ran, when, what it brought and cost."""
    from app.models.x_import import XImportRun

    db = _session()
    try:
        # One account's run history: named, default, sole, or ask
        # (`accounts._one_account`).
        connection = read_connections(
            db, caller, connection_id, platforms=ARCHIVE_PLATFORMS
        )[0]
        query = db.query(XImportRun).filter(
            XImportRun.social_connection_id == connection.id
        )
        if kind:
            query = query.filter(XImportRun.kind == kind)
        if trigger:
            query = query.filter(XImportRun.trigger == trigger)
        position = _decode(cursor)
        if position is not None:
            # The same keyset `GET /{connection_id}/data/runs` pages on, so the
            # two histories cannot disagree about the order of two runs created
            # in the same millisecond.
            at, last_id = position
            query = query.filter(
                (XImportRun.created_at < at)
                | ((XImportRun.created_at == at) & (XImportRun.id < last_id))
            )
        rows = (
            query.order_by(XImportRun.created_at.desc(), XImportRun.id.desc())
            .limit(limit + 1)
            .all()
        )
        has_more = len(rows) > limit
        page = rows[:limit]
        next_cursor = (
            encode_cursor({"ca": iso(page[-1].created_at), "id": str(page[-1].id)})
            if has_more and page
            else None
        )
        return page_envelope(
            [trim_run(row) for row in page],
            has_more=has_more,
            next_cursor=next_cursor,
        )
    finally:
        db.close()


def run_cancel(caller, run_id: UUID) -> dict:
    """Stop a live refresh. A pending run dies at once; a running one at its
    next page — its saved rows stay, and it settles at 0 (``execute``).

    The write gate runs here even though cancelling costs nothing: the HTTP
    cancel is behind ``get_current_active_user``, so a blocked account, an
    unverified email or a paused AI access stops it there. A tool that skipped
    the gate would be the one way to move a run row on an account every other
    surface has closed. Ownership first, so a foreign id stays ``not_found``
    whatever the caller's own account state is.
    """
    from app.services.x_data import runs

    db = _session()
    try:
        run = _owned_run(db, caller, run_id)
        require_writer(db, caller)
        if run.status not in runs.ACTIVE_STATUSES:
            raise McpFailure(
                "That run has already finished, so there is nothing to stop.",
                code="already_finished",
                run_status=run.status,
            )
        run = runs.request_cancel(db, run)
        body = trim_run(run)
        if run.status in runs.ACTIVE_STATUSES and run.kind == "voice":
            # A rebuild is one model call with no page to stop at.
            body["note"] = (
                "A writing-profile rebuild that has started cannot stop: it ends in about a "
                "minute and is charged 1 credit only if the profile is built."
            )
        elif run.status in runs.ACTIVE_STATUSES:
            # A running walk stops at its next page: the status stays true
            # (still running) and the answer says what was asked and what lands;
            # ``trim_run`` already carries ``cancel_requested``.
            body["note"] = (
                "Cancel requested: the refresh stops at its next page, keeps what it "
                "saved and charges 0 credits. A run on its last step may land first; "
                "get_import_run shows how it landed and what it cost."
            )
            body["hint_id"] = "refresh_cancel_requested"
        return body
    finally:
        db.close()


__all__ = [
    "LIST_CAP",
    "LIST_DEFAULT",
    "MAX_WAIT_S",
    "POLL_INTERVAL_S",
    "error_label",
    "run_cancel",
    "run_get",
    "run_list",
    "trim_run",
]
