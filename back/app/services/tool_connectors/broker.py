"""The broker: the one place a user's connector tool is called (``back`` role only).

The agent-worker holds no TOKEN_ENCRYPTION_KEY, so the chat's toolset
asks here over ``POST /internal/tool-connectors/call`` (``api/routes/
tool_connectors_internal.py``, HMAC-signed) with ids only; everything else this
module reads from the database itself (plan: Broker transport).

:func:`call_tool` — one model tool call, claimed once by its ``call_id``
(insert-first on ``tool_connector_calls.call_id``; a retry gets the stored
outcome, a call whose outcome is unknown is never run again). Then: the chat is
the user's and a turn of it is running (``broker_checks``), the connection is
active in that chat, enabled and ``connected``, the tool is in the APPROVED
snapshot and not ``off``, the turn made fewer than 10 calls. A fresh token
(``tokens``), a live ``tools/list`` and that tool's hash against the approved
one — a difference refuses (``tool_changed``), flips the connection to
``review`` with the live list as ``pending_snapshot`` and writes a
``tool_changed`` event; nothing is called (our own service's change,
``catalog.own_service``, becomes the approved snapshot instead, and the call is
prepared again under it, once). Then the policy: a read-only tool on
``always`` runs; a destructive tool, any tool on ``ask``, and a write on
``always`` in a chat that already took outside text in (the "lethal trifecta":
the caller's ``turn_tainted`` — a page, a search, a stranger's reply, a document
in this turn or an earlier one, a connector's answer this turn, ``outside_text`` —
or the call log: connector data this turn, a read's in this chat) answer ``needs_approval``
with a stored pending call and run nothing; so does a write this chat already
sent with the same arguments (``broker_checks.same_write``): its row names the
connection, the tool and the arguments' hash before anything is sent.

:func:`approve_pending` — the card's Approve/Deny, from a NEW turn with a NEW
``call_id``: the pending row goes ``pending`` -> ``approved`` -> ``executing``
-> ``done`` (one winner, by compare-and-set), runs exactly the stored call once
and keeps its outcome for any retry; ``denied``, ``expired`` and ``stale`` end
it. A changed tool hash or connection identity since the card makes it
``stale`` (``approval_stale``): a card made under snapshot H1 never authorizes a
call under H2.

A write whose ``tools/call`` was sent and then failed without proof that the
server did nothing (``mcp_client.McpCallUnknown``), and any failure of ours
after the send, is ``outcome_unknown``: stored so, replayed so, never re-run —
the model is told not to repeat it. A 401 gets one forced refresh, then
Reconnect; a 403 refuses this call only (``forbidden``). Every string from the
server or the model is cleaned of NUL and lone surrogates (``mcp_client.clean``).

Every call writes its ``tool_connector_calls`` row (arguments redacted and both
sides cut to 16 KB) and a content-free product analytics ``connector_call``. The result
reaches the model cut to ~20 KB inside ``<untrusted_tool_result>``
(``broker_results``). No token is in any outcome, row, event or log line.

Files: a native audio, image or video item of an answer is saved straight to the
user's Media (``broker_files``) and its line says so; the outcome's
``saved_files`` lists them. Each https link of an answer is kept whole in the
row's ``result_json.links`` (and the outcome's ``links``, so the chat knows the
links of its own calls) and named to the model by a ref
(``broker_results.refs_line``) the chat's ``save_file`` resolves. A replay
rebuilds both from the row.
"""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Iterator

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import database
from app.models.tool_connector import ToolConnection, ToolConnectorCall, ToolConnectorPendingCall
from app.services import analytics
from app.services.loop_safe_locks import run_off_loop
from app.services.tool_connectors import broker_checks as checks
from app.services.tool_connectors import broker_files as files
from app.services.tool_connectors import broker_results as results
from app.services.tool_connectors import catalog, logs, mcp_client, naming, outbound, snapshot, tokens, widgets
from app.services.tool_connectors import errors as E
from app.services.tool_connectors.errors import ToolConnectorError

logger = logging.getLogger(__name__)

MAX_CALLS_PER_TURN = 10
#: Reading a video or making a file takes a server minutes; the chat's whole turn has 540 s.
CALL_DEADLINE_S = 180.0
MAX_ARGS_BYTES = 64 * 1024
PENDING_TTL = timedelta(hours=1)

# Outcomes (what the caller branches on) and the call log's statuses.
OK, NEEDS_APPROVAL, REFUSED, ERROR, UNKNOWN, DENIED = (
    "ok", "needs_approval", "refused", "error", "outcome_unknown", "denied")
STARTED, TOOL_ERROR, TIMEOUT = "started", "tool_error", "timeout"

#: One line per code for the model (facts only); the caller may show its own.
MESSAGES = {
    "session_not_owned": "This chat is not the user's.",
    "turn_not_running": "No reply of this chat is running.",
    "connector_not_found": "This connector is not connected.",
    "connector_not_active": "This connector is not loaded in this chat yet; call use_connector first.",
    "connector_disabled": "This connector is turned off in Settings.",
    "reconnect_needed": "This connector needs to be reconnected in Settings → Connectors.",
    "review_needed": "This connector's tools changed; the user must review them in Settings → Connectors.",
    "connector_error": "This connector is not working right now.",
    "unknown_tool": "This connector has no such tool.",
    "tool_off": "The user turned this tool off.",
    "turn_limit": f"A reply may call connectors at most {MAX_CALLS_PER_TURN} times.",
    "args_too_large": "The arguments are too large.",
    "tool_changed": "This tool changed since the user approved it, so it is unavailable until they review it.",
    "tool_updated": "This connector's tools were just updated: call the tool you need again, as it is described now.",
    "needs_approval": "The user must approve this call in the chat first.",
    "approval_stale": "This approval no longer matches the tool or the connection; ask again.",
    "approval_expired": "This approval expired; ask again.",
    "already_decided": "This approval was already used.",
    "pending_not_found": "No such approval.",
    "call_id_conflict": "This call id is taken.",
    "user_not_found": "No such user.",
    "tool_timeout": "The connector did not answer in time. Nothing was changed there: call it once more, the answer may be ready by now.",
    "server_error": "The connector's server gave an invalid answer.",
    "unreachable": "The connector's server could not be reached.",
    "unsafe_url": "The connector's server address is not allowed.",
    "too_large": "The connector's answer was too large.",
    "refresh_unavailable": "The connector's sign-in server is not answering; try again later.",
    "outcome_unknown": "This call's outcome is unknown: it may have taken effect. It is not run again; do not repeat "
                       "it, tell the user to check in the connected app.",
    "forbidden": "The connector's server refused this call; the user may lack access to it.",
    "encryption_unavailable": "Connectors are not available right now.",
    "connector_changed": "This connector was reconnected meanwhile; call it again.",
}

_TOKEN_CODES = {
    E.RECONNECT_NEEDED: "reconnect_needed", E.REFRESH_UNAVAILABLE: "refresh_unavailable",
    E.NOT_FOUND: "connector_not_found", E.ENCRYPTION_UNAVAILABLE: "encryption_unavailable",
    E.IDENTITY_CHANGED: "connector_changed",
}
_OUTBOUND_CODES = {
    outbound.UNSAFE_HOST: "unsafe_url", outbound.NOT_HTTPS: "unsafe_url", outbound.TOO_LARGE: "too_large",
    outbound.REDIRECT_REFUSED: "unreachable", outbound.UNREACHABLE: "unreachable",
    outbound.ENCODED: "server_error",
}
_STATUS_CODES = {"reconnect": "reconnect_needed", "review": "review_needed", "error": "connector_error"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


@contextmanager
def _session() -> Iterator[Session]:
    db = database.SessionLocal()
    try:
        yield db
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _outcome(outcome: str, code: str | None = None, **extra: Any) -> dict:
    return {"outcome": outcome, "code": code, "message": MESSAGES.get(code) if code else None, **extra}


class Refusal(Exception):
    def __init__(self, code: str, connection: ToolConnection | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.connection_id = connection.id if connection is not None else None
        self.connection_name = connection.name if connection is not None else None


class _ToolChanged(Exception):
    def __init__(self, live: list[dict]) -> None:
        super().__init__("tool_changed")
        self.live = live


class _Failure(Exception):
    def __init__(self, status: str, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Prepared:
    """A call the checks allowed: plain values, no ORM row crosses an await."""

    connection_id: uuid.UUID
    connection_name: str
    provider_slug: str
    server_url: str
    identity: str | None
    tool: dict
    model_tool: str
    needs_approval: bool

    @property
    def kind(self) -> str:
        return "read" if snapshot.is_read_only(self.tool) and not snapshot.is_destructive(self.tool) else "write"


def _needs_approval(tool: dict, tainted: bool) -> bool:
    if snapshot.is_destructive(tool) or tool.get("policy") != snapshot.ALWAYS:
        return True
    return tainted and not snapshot.is_read_only(tool)


def _usable(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, active: list[str],
            model_tool: str | None = None, tool_name: str | None = None) -> tuple[ToolConnection, dict]:
    """The connection and its approved tool (by model name or server name), or a Refusal."""
    conn = db.query(ToolConnection).filter(
        ToolConnection.id == connection_id, ToolConnection.user_id == user_id).one_or_none()
    if conn is None:
        raise Refusal("connector_not_found")
    if str(conn.id) not in active:
        raise Refusal("connector_not_active", conn)
    if not conn.is_enabled:
        raise Refusal("connector_disabled", conn)
    if conn.status != "connected":
        raise Refusal(_STATUS_CODES.get(conn.status, "connector_error"), conn)
    tools = {t["name"]: t for t in conn.tools_snapshot or []}
    if tool_name is None:
        tool_name = naming.server_tool_name(conn.provider_slug, conn.id, model_tool or "", list(tools))
    tool = tools.get(tool_name or "")
    if tool is None:
        raise Refusal("unknown_tool", conn)
    if tool.get("policy") == snapshot.OFF:
        raise Refusal("tool_off", conn)
    return conn, tool


def _prepared(conn: ToolConnection, tool: dict, needs_approval: bool) -> Prepared:
    return Prepared(
        connection_id=conn.id, connection_name=conn.name, provider_slug=conn.provider_slug,
        server_url=conn.server_url, identity=conn.identity, tool=dict(tool),
        model_tool=naming.model_tool_name(conn.provider_slug, conn.id, tool["name"]), needs_approval=needs_approval,
    )


def _turn_checks(db: Session, user_id: uuid.UUID, session_id: str, turn_id: str, call_id: uuid.UUID) -> list[str]:
    active = checks.session_connectors(db, user_id, session_id)
    if active is None:
        raise Refusal("session_not_owned")
    if not checks.turn_in_flight(user_id, session_id, turn_id):
        raise Refusal("turn_not_running")
    if checks.calls_in_turn(db, user_id, turn_id, besides=call_id) >= MAX_CALLS_PER_TURN:
        raise Refusal("turn_limit")
    return active


# --- the call log ---------------------------------------------------------------


def _claim(user_id: uuid.UUID, call_id: uuid.UUID, session_id: str, turn_id: str, tool: str) -> dict | None:
    """Insert-first claim of ``call_id``: None when this request owns it, else the stored outcome."""
    with _session() as db:
        db.add(ToolConnectorCall(
            user_id=user_id, call_id=call_id, session_id=session_id[:128], turn_id=turn_id[:128],
            tool=tool[:128], kind="read", decision="auto", status=STARTED,
        ))
        try:
            db.commit()
            return None
        except IntegrityError:
            db.rollback()
        row = db.query(ToolConnectorCall).filter(ToolConnectorCall.call_id == call_id).one_or_none()
        if row is None:  # the user's row is missing (the foreign key refused)
            return _outcome(REFUSED, "user_not_found", call_id=str(call_id))
        return _replay(db, row, user_id)


def _replay(db: Session, row: ToolConnectorCall, user_id: uuid.UUID) -> dict:
    """What a retry of a claimed ``call_id`` gets: the stored outcome, never a new run."""
    call_id = str(row.call_id)
    if row.user_id != user_id:
        return _outcome(REFUSED, "call_id_conflict", call_id=call_id)
    if row.status in (STARTED, TIMEOUT, UNKNOWN):
        return _outcome(UNKNOWN, "outcome_unknown", call_id=call_id)
    if row.status in (OK, TOOL_ERROR):
        stored = row.result_json or {}
        text = stored.get("text") if isinstance(stored.get("text"), str) else ""
        total = stored.get("bytes") if isinstance(stored.get("bytes"), int) else row.result_size
        tool = stored.get("tool") if isinstance(stored.get("tool"), str) else row.tool
        wrapped, truncated = results.wrap(row.connection_name or "", tool, text, total=total,
                                          refs=results.refs_line(row.call_id, stored.get("links")))
        extra = {k: stored[k] for k in ("saved_files", "links") if isinstance(stored.get(k), list) and stored[k]}
        if stored.get("widget"):
            extra["widget"] = True
        return _outcome(OK, None, call_id=call_id, result=wrapped, truncated=truncated,
                        is_error=row.status == TOOL_ERROR, replayed=True, **extra)
    if row.status in (NEEDS_APPROVAL, "approved", "expired", "stale"):  # a card, open or ended
        pending = db.query(ToolConnectorPendingCall).filter(
            ToolConnectorPendingCall.origin_call_id == row.call_id).one_or_none()
        return _outcome(NEEDS_APPROVAL, "needs_approval", call_id=call_id, replayed=True,
                        pending=_pending_view(pending, row.connection_name or "") if pending else None)
    if row.status == DENIED:
        return _outcome(DENIED, None, call_id=call_id, replayed=True)
    return _outcome(ERROR if row.status == ERROR else REFUSED, row.error_code, call_id=call_id, replayed=True)


def _finish(call_id: uuid.UUID, *, status: str, code: str | None = None, prep: Prepared | None = None,
            connection_id: uuid.UUID | None = None, connection_name: str | None = None,
            decision: str | None = None, args: dict | None = None, text: str | None = None,
            duration_ms: int | None = None, model_tool: str | None = None, links: list | None = None,
            saved_files: list | None = None, ids: dict | None = None, widget: dict | None = None) -> None:
    with _session() as db:
        row = db.query(ToolConnectorCall).filter(ToolConnectorCall.call_id == call_id).one()
        if prep is not None:
            row.connection_id, row.connection_name = prep.connection_id, prep.connection_name
            row.tool, row.kind = prep.tool["name"][:128], prep.kind
        elif connection_id is not None:
            row.connection_id, row.connection_name = connection_id, connection_name
        row.status, row.error_code = status, code
        if decision:
            row.decision = decision
        if args is not None:
            row.args_json = logs.clip(results.redact(args))
        if text is not None:
            row.result_json = results.stored(text, model_tool or row.tool, logs.CONTENT_LIMIT_BYTES,
                                             links=links, saved_files=saved_files, ids=ids, widget=widget,
                                             widget_of=prep.provider_slug if prep and widget else None)
            row.result_size = len(text.encode("utf-8"))
        row.duration_ms = duration_ms
        db.commit()
        user_id, kind, tool_decision = row.user_id, row.kind, row.decision
    analytics.capture(distinct_id=user_id, event="connector_call", properties={
        "provider": prep.provider_slug if prep else None, "kind": kind, "decision": tool_decision,
        "status": status, "error_code": code, "duration_ms": duration_ms,
    })


# --- talking to the server ----------------------------------------------------------


def _checker(prep: Prepared, expected_hash: str):
    def check(raw_tools: list[dict]) -> None:
        live = snapshot.live(raw_tools)
        now = next((t for t in live if t["name"] == prep.tool["name"]), None)
        if now is None or now["hash"] != expected_hash:
            raise _ToolChanged(live)
    return check


def _ssrf_event(prep: Prepared, user_id: uuid.UUID, host: str | None) -> None:
    with _session() as db:
        logs.record(db, user_id, logs.SSRF_REFUSED, connection_id=prep.connection_id, detail=f"refused {host or '?'}")
        db.commit()


def _failure(prep: Prepared, exc: Exception) -> "_Failure":
    """What a failure of the exchange is for the caller (a write sent and then lost
    is ``outcome_unknown``; a read keeps what went wrong, it is safe to call again)."""
    if isinstance(exc, mcp_client.McpCallUnknown):
        if prep.kind == "write":
            return _Failure(UNKNOWN, "outcome_unknown")
        exc = exc.original
    if isinstance(exc, ToolConnectorError):
        return _Failure(REFUSED, _TOKEN_CODES.get(exc.code, "connector_error"))
    if isinstance(exc, outbound.OutboundRefused):
        if exc.reason == outbound.TIMEOUT:
            return _Failure(TIMEOUT, "tool_timeout")
        return _Failure(ERROR, _OUTBOUND_CODES.get(exc.reason, "unreachable"))
    if isinstance(exc, mcp_client.McpAuthRequired):
        return _Failure(REFUSED, "forbidden" if exc.status != 401 else "reconnect_needed")
    if isinstance(exc, mcp_client.McpServerError):
        return _Failure(ERROR, "server_error")
    logger.exception("Tool connector call failed unexpectedly: connection=%s tool=%s",
                     prep.connection_id, prep.tool.get("name"))
    return _Failure(ERROR, "connector_error")


async def _talk(prep: Prepared, user_id: uuid.UUID, fn):
    """``fn(auth)`` with a fresh credential; a 401 gets one forced refresh, a second
    401 is Reconnect, a 403 refuses this call only. Every failure becomes a
    :class:`_Failure` (``_ToolChanged`` passes through)."""
    try:
        auth = await tokens.fresh_auth(prep.connection_id, expect_identity=prep.identity)
        try:
            return await fn(auth)
        except mcp_client.McpAuthRequired as exc:
            if exc.status != 401:
                raise
            auth = await tokens.fresh_auth(prep.connection_id, stale_bearer=auth.bearer or "",
                                           expect_identity=prep.identity)
            try:
                return await fn(auth)
            except mcp_client.McpAuthRequired as again:
                if again.status != 401:
                    raise
                await tokens.mark_reconnect(prep.connection_id, "server refused a fresh token")
                raise _Failure(REFUSED, "reconnect_needed") from None
    except (_ToolChanged, _Failure):
        raise
    except Exception as exc:
        if isinstance(exc, outbound.OutboundRefused) and exc.ssrf:
            await run_off_loop(_ssrf_event, prep, user_id, exc.host)
        raise _failure(prep, exc) from None


def _flag_changed(prep: Prepared, user_id: uuid.UUID, live: list[dict]) -> str:
    """The live list differs on this tool: ``review``, the list kept for it, an event; our own service's list is
    the approved one from now on. The refusal's code."""
    with _session() as db:
        row = db.query(ToolConnection).filter(ToolConnection.id == prep.connection_id).with_for_update().one_or_none()
        if row is None or row.identity != prep.identity:
            db.commit()
            return "tool_changed"
        change = snapshot.diff(row.tools_snapshot or [], live)
        if snapshot.take_update(row, live):
            row.tools_checked_at = _now()
            db.commit()
            return "tool_updated"
        row.pending_snapshot = live
        row.status = "review"
        row.tools_checked_at = _now()
        parts = [f"{k}: {', '.join(v)}" for k, v in change.items() if v]
        logs.record(db, user_id, logs.TOOL_CHANGED, connection_id=row.id,
                    detail=("; ".join(parts) or f"changed: {prep.tool['name']}")[:255])
        db.commit()
        return "tool_changed"


async def _execute(prep: Prepared, user_id: uuid.UUID, args: dict, *, call_id: uuid.UUID, decision: str,
                   expected_hash: str, deadline_s: float = CALL_DEADLINE_S,
                   reshape: Callable[[dict], Awaitable[dict]] | None = None) -> dict:
    """The live check and ``tools/call`` in one session; the row finished either way,
    and nothing raises: a failure of ours after the call may have run is
    ``outcome_unknown``. ``reshape``: our own change of the answer before its files
    are saved (:func:`call_confirmed`)."""
    started = time.monotonic()
    status, code, text, outcome = OK, None, None, None
    links: list[dict] = []
    saved: list[dict] = []
    ids: dict = {}
    widget: dict | None = None  # what the service's own card draws of this answer (``widgets``)
    check, listed = _checker(prep, expected_hash), []

    def checked(raw_tools: list[dict]) -> None:
        listed[:] = raw_tools
        check(raw_tools)

    async def run(auth: mcp_client.ServerAuth) -> tuple[dict, dict | None]:
        answer = await mcp_client.call_checked(prep.server_url, auth, prep.tool["name"], args, checked, deadline_s=deadline_s)
        return answer, await widgets.keep(prep.provider_slug, prep.server_url, auth, listed, prep.tool["name"], answer)

    try:
        result, widget = await _talk(prep, user_id, run)
        if reshape is not None:
            result = await reshape(result)
    except _ToolChanged as changed:
        status, code = REFUSED, "tool_changed"
        try:
            code = await run_off_loop(_flag_changed, prep, user_id, changed.live)
        except Exception:
            logger.exception("Tool connector review flag failed: connection=%s", prep.connection_id)
    except _Failure as failure:
        status, code = failure.status, failure.code
    except Exception:  # pragma: no cover - _talk turns every failure into one of the above
        logger.exception("Tool connector call failed: connection=%s", prep.connection_id)
        status, code = UNKNOWN, "outcome_unknown"
    else:
        notes: dict[int, str] = {}
        try:
            entry = catalog.entry(prep.provider_slug)
            notes, saved = await run_off_loop(files.save_native, result, user_id, prep.connection_name,
                                              images=entry is None or entry.saves_images)
        except Exception:  # save_native raises nothing it knows of; the answer is the user's all the same
            logger.exception("Tool connector files not saved: connection=%s", prep.connection_id)
        try:
            text = results.result_text(result, notes)
            links = results.links(result, skip=frozenset(notes))
            ids = results.job_ids(result) if prep.kind == "write" else {}
            wrapped, truncated = results.wrap(prep.connection_name, prep.model_tool, text,
                                              refs=results.refs_line(call_id, links))
            is_error = result.get("isError") is True
            status = TOOL_ERROR if is_error else OK
            outcome = _outcome(OK, None, call_id=str(call_id), result=wrapped, truncated=truncated,
                               is_error=is_error, **({"saved_files": saved} if saved else {}),
                               **({"links": links} if links else {}), **({"widget": True} if widget else {}))
        except Exception:
            logger.exception("Tool connector result unreadable: connection=%s", prep.connection_id)
            status, code, text = UNKNOWN, "outcome_unknown", None
    if outcome is None:
        kind = ERROR if status in (ERROR, TIMEOUT) else UNKNOWN if status == UNKNOWN else REFUSED
        outcome = _outcome(kind, code, call_id=str(call_id))
    ms = int((time.monotonic() - started) * 1000)
    try:
        await run_off_loop(lambda: _finish(call_id, status=status, code=code, prep=prep, decision=decision,
                                           args=args, text=text, duration_ms=ms, model_tool=prep.model_tool,
                                           links=links, saved_files=saved, ids=ids, widget=widget))
    except Exception:
        # The row stays ``started``, which a retry reads as ``outcome_unknown``; an
        # answer that ran is still the user's answer.
        logger.exception("Tool connector call log failed: connection=%s", prep.connection_id)
    return outcome


# --- one model call ----------------------------------------------------------------


def _prepare(user_id: uuid.UUID, connection_id: uuid.UUID, model_tool: str, args: dict, session_id: str,
             turn_id: str, call_id: uuid.UUID, turn_tainted: bool) -> Prepared:
    with _session() as db:
        active = _turn_checks(db, user_id, session_id, turn_id, call_id)
        conn, tool = _usable(db, user_id, connection_id, active, model_tool=model_tool)
        if len(results.canonical(args).encode("utf-8")) > MAX_ARGS_BYTES:
            raise Refusal("args_too_large", conn)
        tainted = turn_tainted or checks.turn_took_data(db, user_id, turn_id) \
            or checks.chat_took_data(db, user_id, session_id)
        prep = _prepared(conn, tool, _needs_approval(tool, tainted))
        if prep.kind == "read" or prep.needs_approval:
            db.rollback()
            return prep
        args_hash = results.args_hash(args)
        checks.lock_chat(db, session_id)
        if checks.same_write(db, user_id, session_id, prep.connection_id, prep.tool["name"], args_hash, besides=call_id):
            db.rollback()
            return replace(prep, needs_approval=True)
        db.query(ToolConnectorCall).filter(ToolConnectorCall.call_id == call_id).update({
            "connection_id": prep.connection_id, "connection_name": prep.connection_name,
            "tool": prep.tool["name"][:128], "kind": prep.kind, "args_hash": args_hash}, synchronize_session=False)
        db.commit()
        return prep


def _pending_view(row: ToolConnectorPendingCall, connector: str) -> dict:
    return {
        "id": str(row.id), "connection_id": str(row.connection_id), "connector": connector, "tool": row.tool,
        "args": row.args_json, "status": row.status, "expires_at": row.expires_at.isoformat(),
    }


def _create_pending(prep: Prepared, user_id: uuid.UUID, args: dict, session_id: str, turn_id: str,
                    call_id: uuid.UUID) -> dict:
    with _session() as db:
        row = ToolConnectorPendingCall(
            user_id=user_id, connection_id=prep.connection_id, connection_identity=prep.identity,
            session_id=session_id, origin_turn_id=turn_id, origin_call_id=call_id, tool=prep.tool["name"],
            tool_hash=prep.tool["hash"], args_json=args, args_hash=results.args_hash(args), status="pending",
            expires_at=_now() + PENDING_TTL,
        )
        db.add(row)
        db.commit()
        view = _pending_view(row, prep.connection_name)
        return {**view, "destructive": snapshot.is_destructive(prep.tool), "read_only": snapshot.is_read_only(prep.tool),
                "model_tool": prep.model_tool}


async def call_tool(*, user_id: uuid.UUID, connection_id: uuid.UUID, tool_name: str, args: dict,
                    session_id: str, turn_id: str, call_id: uuid.UUID, turn_tainted: bool = False) -> dict:
    """One model tool call (``tool_name`` is the model-facing ``<prefix>__<tool>``)."""
    args = mcp_client.clean(args)
    tool_name, session_id, turn_id = mcp_client.clean(tool_name), mcp_client.clean(session_id), mcp_client.clean(turn_id)
    replay = await run_off_loop(_claim, user_id, call_id, session_id, turn_id, tool_name)
    if replay is not None:
        return replay

    async def run() -> dict:
        return await _run_call(user_id, connection_id, tool_name, args, session_id, turn_id, call_id, turn_tainted)

    outcome = await run()
    # Our own service's tools changed since the last call: nothing ran, and the call goes again under the new list.
    return await run() if outcome.get("code") == "tool_updated" else outcome


async def _run_call(user_id: uuid.UUID, connection_id: uuid.UUID, tool_name: str, args: dict, session_id: str,
                    turn_id: str, call_id: uuid.UUID, turn_tainted: bool) -> dict:
    """:func:`call_tool` once its ``call_id`` is claimed."""
    try:
        prep = await run_off_loop(_prepare, user_id, connection_id, tool_name, args, session_id, turn_id,
                                  call_id, turn_tainted)
    except Refusal as refusal:
        code, conn_id, conn_name = refusal.code, refusal.connection_id, refusal.connection_name
        await run_off_loop(lambda: _finish(call_id, status=REFUSED, code=code, connection_id=conn_id,
                                           connection_name=conn_name, args=args))
        return _outcome(REFUSED, code, call_id=str(call_id))
    if not prep.needs_approval:
        return await _execute(prep, user_id, args, call_id=call_id, decision="auto", expected_hash=prep.tool["hash"])
    return await _ask(prep, user_id, args, session_id, turn_id, call_id)


async def _ask(prep: Prepared, user_id: uuid.UUID, args: dict, session_id: str, turn_id: str,
               call_id: uuid.UUID) -> dict:
    """A call that needs the user's yes: the card is made only for a tool that is
    still what the user approved (the same live check as a run), nothing is called."""
    started = time.monotonic()
    check = _checker(prep, prep.tool["hash"])

    async def listed(auth):
        check(await mcp_client.list_tools(prep.server_url, auth))

    status, code = NEEDS_APPROVAL, "needs_approval"
    try:
        await _talk(prep, user_id, listed)
    except _ToolChanged as changed:
        status, code = REFUSED, await run_off_loop(_flag_changed, prep, user_id, changed.live)
    except _Failure as failure:
        status, code = failure.status, failure.code
    ms = int((time.monotonic() - started) * 1000)
    if status != NEEDS_APPROVAL:
        await run_off_loop(lambda: _finish(call_id, status=status, code=code, prep=prep, args=args, duration_ms=ms))
        return _outcome(ERROR if status in (ERROR, TIMEOUT) else REFUSED, code, call_id=str(call_id))
    pending = await run_off_loop(_create_pending, prep, user_id, args, session_id, turn_id, call_id)
    await run_off_loop(lambda: _finish(call_id, status=NEEDS_APPROVAL, code=code, prep=prep, decision="pending",
                                       args=args, duration_ms=ms))
    return _outcome(NEEDS_APPROVAL, code, call_id=str(call_id), pending=pending)


# --- one confirmed call of our own operation ------------------------------------------


async def call_confirmed(*, user_id: uuid.UUID, connection_id: uuid.UUID, identity: str | None, tool_name: str,
                         tool_hash: str, args: dict, call_id: uuid.UUID, deadline_s: float = CALL_DEADLINE_S,
                         reshape: Callable[[dict], Awaitable[dict]] | None = None) -> dict:
    """One call a Postory operation makes outside a chat, after the user's yes to exactly it (``generate_voice``).
    The operation picks the tool and builds its arguments from its own fields: nothing
    an AI app sends names a connector's tool, so this is no way to reach one. The same
    claim, live hash check, log row and saved files as a chat's call; a connection or a tool that is no longer what
    the yes was for refuses (``connector_changed``, ``tool_changed``). A ``call_id`` used before answers what it did."""
    args = mcp_client.clean(args)
    turn_id = f"confirmed:{call_id}"
    replay = await run_off_loop(_claim, user_id, call_id, "", turn_id, tool_name)
    if replay is not None:
        return replay

    def _prepare_confirmed() -> Prepared:
        with _session() as db:
            conn, tool = _usable(db, user_id, connection_id, [str(connection_id)], tool_name=tool_name)
            if conn.identity != identity:
                raise Refusal("connector_changed", conn)
            if tool["hash"] != tool_hash:
                raise Refusal("tool_changed", conn)
            prep = _prepared(conn, tool, False)
            db.rollback()
            return prep

    try:
        prep = await run_off_loop(_prepare_confirmed)
    except Refusal as refusal:
        code, conn_id, conn_name = refusal.code, refusal.connection_id, refusal.connection_name
        await run_off_loop(lambda: _finish(call_id, status=REFUSED, code=code, connection_id=conn_id,
                                           connection_name=conn_name, args=args))
        return _outcome(REFUSED, code, call_id=str(call_id))
    return await _execute(prep, user_id, args, call_id=call_id, decision="approved", expected_hash=tool_hash,
                          deadline_s=deadline_s, reshape=reshape)


def confirmed_outcome(user_id: uuid.UUID, call_id: uuid.UUID) -> tuple[str, str, dict] | None:
    """``(row status, its tool, what a retry gets)`` of a :func:`call_confirmed` already claimed, else None."""
    with _session() as db:
        row = db.query(ToolConnectorCall).filter(
            ToolConnectorCall.call_id == call_id, ToolConnectorCall.user_id == user_id).one_or_none()
        return (row.status, row.tool, _replay(db, row, user_id)) if row is not None else None
