"""What the broker verifies itself before a call, from the server's own records.

The internal request carries only ids; none of them is trusted for what it
claims. Here:

* :func:`session_connectors` — the chat is this user's (ADK ``sessions`` row)
  and its ``_active_connectors`` (a list of connection ids, the AGENT stage B
  writes it from the composer popup); :func:`connection_active_in_session` is
  the one-connection form;
* :func:`turn_in_flight` — the turn is running now for this user and chat
  (``turn_queue``'s ``turn:state:{task_id}`` hash, written by the turn worker's
  claim; the turn id is the turn's task id);
* :func:`calls_in_turn`, :func:`turn_took_data` and :func:`chat_took_data` — the per-turn limit and the
  "lethal trifecta" rule (connector data in this turn or this chat), counted from the call log, never from the
  caller;
* :func:`same_write` — this chat already sent this very write (a generation the user pays for in their service is the
  usual one): it asks again instead of running twice; :func:`recent_writes` — the chat's last writes,
  with the job ids they answered, so a later turn checks on one instead of starting it anew.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, text, tuple_
from sqlalchemy.orm import Session

from app.models.tool_connector import ToolConnectorCall

APP_NAME = "postory"  # adk_session.APP_NAME, kept literal: that module imports the ADK
ACTIVE_KEY = "_active_connectors"
#: Statuses of a call that returned the connector's data into the turn.
DATA_STATUSES = ("ok", "tool_error")
#: Statuses of a write that may have run. Not ``timeout``: a write has it only when nothing was sent yet (one lost after
#: it was sent is ``outcome_unknown``, ``broker._failure``).
UNKNOWN_STATUSES = ("started", "outcome_unknown")
#: How long the same write in a chat asks again after one that ran; after one of unknown outcome it always does.
SAME_WRITE_WINDOW = timedelta(minutes=30)
#: What a turn is told of the chat's writes.
RECENT_WINDOW = timedelta(hours=24)
RECENT_LIMIT = 5


def _ran():
    """A write that ran: it answered, or answered an error that still names a job it started."""
    return (ToolConnectorCall.status == "ok") | (
        (ToolConnectorCall.status == "tool_error") & ToolConnectorCall.result_json["ids"].isnot(None))


def _has_sessions_table(db: Session) -> bool:
    return bool(db.execute(text("SELECT to_regclass('public.sessions')")).scalar())


def _ids(value) -> list[str]:
    return [str(v) for v in value if isinstance(v, str)] if isinstance(value, list) else []


def session_connectors(db: Session, user_id: uuid.UUID, session_id: str) -> list[str] | None:
    """The chat's active connection ids, or None when it is not this user's chat."""
    if not _has_sessions_table(db):
        return None
    row = db.execute(
        text("SELECT state -> :key FROM sessions WHERE app_name = :app AND user_id = :user AND id = :sid"),
        {"key": ACTIVE_KEY, "app": APP_NAME, "user": str(user_id), "sid": session_id},
    ).first()
    return None if row is None else _ids(row[0])


def connection_active_in_session(db: Session, session_id: str, connection_id: uuid.UUID | str) -> bool:
    """Whether the chat's state ``_active_connectors`` (a list of connection id
    strings) holds ``connection_id``. Ownership of the chat is checked apart
    (:func:`session_connectors`)."""
    if not _has_sessions_table(db):
        return False
    row = db.execute(
        text("SELECT state -> :key FROM sessions WHERE app_name = :app AND id = :sid"),
        {"key": ACTIVE_KEY, "app": APP_NAME, "sid": session_id},
    ).first()
    return row is not None and str(connection_id) in _ids(row[0])


def turn_in_flight(user_id: uuid.UUID, session_id: str, turn_id: str) -> bool:
    """The turn ``turn_id`` is ``running`` for this user's chat ``session_id`` now."""
    from app.services import turn_queue
    from app.services.task_redis import get_redis

    if not turn_id or turn_id.startswith("sync:"):
        return False
    record = get_redis().hgetall(turn_queue.state_key(turn_id))
    return (
        record.get("state") == turn_queue.RUNNING
        and record.get("session_id") == session_id
        and record.get("user_id") == str(user_id)
    )


def calls_in_turn(db: Session, user_id: uuid.UUID, turn_id: str, *, besides: uuid.UUID) -> int:
    """The turn's calls claimed before ``besides`` (all of them when it holds no row
    yet): of N parallel calls the first ten by claim order run, never none."""
    query = db.query(func.count(ToolConnectorCall.id)).filter(
        ToolConnectorCall.user_id == user_id, ToolConnectorCall.turn_id == turn_id,
        ToolConnectorCall.call_id != besides,
    )
    own = db.query(ToolConnectorCall.created_at, ToolConnectorCall.id).filter(
        ToolConnectorCall.call_id == besides).one_or_none()
    if own is not None:
        query = query.filter(tuple_(ToolConnectorCall.created_at, ToolConnectorCall.id) < tuple_(own.created_at, own.id))
    return int(query.scalar() or 0)


def turn_took_data(db: Session, user_id: uuid.UUID, turn_id: str) -> bool:
    """A connector's answer already entered this turn (its later writes then ask)."""
    return db.query(ToolConnectorCall.id).filter(
        ToolConnectorCall.user_id == user_id, ToolConnectorCall.turn_id == turn_id,
        ToolConnectorCall.status.in_(DATA_STATUSES),
    ).first() is not None


def chat_took_data(db: Session, user_id: uuid.UUID, session_id: str) -> bool:
    """A connector's read answered in this chat, in any turn: its text stays in the chat's history, so its later
    writes ask too. A write's own answer (a job id, a link) counts only in its turn (:func:`turn_took_data`): a chat
    of generations on "always" runs each."""
    return db.query(ToolConnectorCall.id).filter(
        ToolConnectorCall.user_id == user_id, ToolConnectorCall.session_id == session_id[:128],
        ToolConnectorCall.kind == "read", ToolConnectorCall.status.in_(DATA_STATUSES),
    ).first() is not None


def lock_chat(db: Session, session_id: str) -> None:
    """One writer of this chat's calls at a time until the transaction ends: two equal writes asked at once see each
    other (:func:`same_write`)."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"connector-writes:{session_id}"})


def same_write(db: Session, user_id: uuid.UUID, session_id: str, connection_id: uuid.UUID, tool: str, args_hash: str,
               *, besides: uuid.UUID) -> bool:
    """This chat sent the same arguments to the same tool within :data:`SAME_WRITE_WINDOW`, or once with an outcome
    nobody knows."""
    since = datetime.now(timezone.utc) - SAME_WRITE_WINDOW
    return db.query(ToolConnectorCall.id).filter(
        ToolConnectorCall.user_id == user_id, ToolConnectorCall.session_id == session_id[:128],
        ToolConnectorCall.connection_id == connection_id, ToolConnectorCall.tool == tool[:128],
        ToolConnectorCall.args_hash == args_hash, ToolConnectorCall.call_id != besides,
        ToolConnectorCall.status.in_(UNKNOWN_STATUSES)
        | (_ran() & (ToolConnectorCall.created_at > since)),
    ).first() is not None


def recent_writes(db: Session, user_id: uuid.UUID, session_id: str) -> list[dict]:
    """The chat's last writes that ran or may have, newest first: ``[{connector, tool, minutes, known, ids}]``."""
    now = datetime.now(timezone.utc)
    rows = db.query(
        ToolConnectorCall.connection_name, ToolConnectorCall.tool, ToolConnectorCall.created_at,
        ToolConnectorCall.status, ToolConnectorCall.result_json["ids"],
    ).filter(
        ToolConnectorCall.user_id == user_id, ToolConnectorCall.session_id == session_id[:128],
        ToolConnectorCall.kind == "write", _ran() | ToolConnectorCall.status.in_(UNKNOWN_STATUSES),
        ToolConnectorCall.created_at > now - RECENT_WINDOW,
    ).order_by(ToolConnectorCall.created_at.desc()).limit(RECENT_LIMIT).all()
    return [{"connector": name or "", "tool": tool, "minutes": max(0, int((now - at).total_seconds() // 60)),
             "known": status not in UNKNOWN_STATUSES, "ids": ids if isinstance(ids, dict) else {}}
            for name, tool, at, status, ids in rows]
