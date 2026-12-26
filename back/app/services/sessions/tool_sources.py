"""What one tool call of a chat brought into its turn, for the chat's owner to read.

A chat's tool chip opens to the outside content its call put before the model, as the model read it: a web
search's summary and sources, a link's page (an article, a social post, a YouTube video's notes), a connector
call's result (and its arguments, secrets masked). It is read from what the turn persisted, so it holds after a
reload: the call's ``function_response`` in the session's events and, for a connector write the user
approved, the approval's stored outcome (``tool_connector_pending_calls``, found through the broker call id the
toolset kept, ``CALL_IDS_KEY``). A disconnect deletes the pending call with its connection; the call log
(``tool_connector_calls``, which outlives it) then tells the card's end — the asking call's row its decision,
the approved run's row (``APPROVALS_KEY``) its result — and a call nothing tells of any more reads
``unavailable``.

* :func:`is_source` — whether a call's response carries such content (its chip gets ``source_call_id``,
  ``messages._mark_failed_tool_calls``);
* :func:`widget_view` — the card our own connector draws of the call (``tool_connectors.widgets``);
* :func:`source_view` — the one call's view (``GET /api/sessions/{id}/tool-sources/{call_id}``), cut to
  :data:`SOURCE_LIMIT_BYTES`. The route serves the session's owner alone; nothing here holds a token, a
  header, a prompt or system text: only what the call returned and, for a connector, what it was asked.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.schemas.session_tool_sources import ToolSourceResponse
from app.services.tool_connectors import broker_results, naming

#: The most of a call's text one view carries (the broker cuts a connector's answer to the same size).
SOURCE_LIMIT_BYTES = broker_results.RESULT_LIMIT_BYTES
#: The most of a connector call's arguments one view carries.
ARGS_LIMIT_BYTES = 8 * 1024
WEB_SEARCH, READ_LINK = "web_search", "read_link"
#: Pending approval statuses as the chip reads them (``ToolConnectorPendingCall.status``).
_PENDING = {"pending": "needs_approval", "approved": "running", "executing": "running", "done": "done",
            "denied": "denied", "expired": "expired", "stale": "expired"}


def is_connector(tool: str) -> bool:
    return naming.SEPARATOR in (tool or "")


def is_source(tool: str, response: Any) -> bool:
    """A call whose response holds outside content: a search's results, a read link, a connector's answer or a
    write waiting on the user (its arguments)."""
    if not isinstance(response, dict):
        return False
    if tool == WEB_SEARCH:
        return response.get("success") is True and bool(response.get("content"))
    if tool == READ_LINK:
        return response.get("success") is True and bool(response.get("text"))
    if is_connector(tool):
        return response.get("status") in ("ok", "needs_approval")
    return False


def attach_connector_names(messages: list, state: Any) -> list:
    """Each custom connector call's chip with its connection's saved name (``tool_connectors.CONNECTORS_KEY``:
    our own fact, never the server's text); a new list, copies only. A catalog connector's chip is named from
    its slug, a gone connection's stays unnamed."""
    from app.agents.shared.tool_connectors import CONNECTORS_KEY
    from app.schemas.session import MessageType

    entries = (state or {}).get(CONNECTORS_KEY) or []
    names = {naming.prefix(naming.CUSTOM, e["id"]): e.get("name") for e in entries
             if isinstance(e, dict) and e.get("id") and e.get("name") and e.get("what") is None}  # custom: no catalog line
    if not names:
        return messages
    out = list(messages)
    for i, m in enumerate(out):
        head = (m.tool_name or "").split(naming.SEPARATOR, 1)[0] if m.type == MessageType.tool_call else ""
        if head.startswith(naming.CUSTOM) and is_connector(m.tool_name or "") and names.get(head):
            out[i] = m.model_copy(update={"connector_name": names[head]})
    return out


def _cut(text: str, limit: int = SOURCE_LIMIT_BYTES) -> tuple[str, bool]:
    body, cut, _ = broker_results.cut(text or "", limit)
    return body, cut


def _unwrap_tag(text: str, tag: str) -> str:
    """``text`` without the ``<tag>`` lines ``prompt_data.wrap_user_data`` put around it."""
    head, tail = f"<{tag}>\n", f"\n</{tag}>"
    if text.startswith(head) and text.endswith(tail):
        return text[len(head):-len(tail)]
    return text


def _unwrap_connector(text: str, truncated: bool) -> str:
    """A connector's data without the broker's note, its ``<untrusted_tool_result>`` lines and cut marker
    (``broker_results.wrap``: the view says it was cut itself)."""
    open_tag = f"{broker_results.NOTE}\n<{broker_results.TAG} "
    close_tag = f"\n</{broker_results.TAG}>"
    if not (text.startswith(open_tag) and text.endswith(close_tag)):
        return text
    body = text[text.index(">\n", len(open_tag)) + 2:-len(close_tag)]
    if truncated:
        last = body.rfind("\n[Result cut: ")
        body = body[:last] if last != -1 else body
    return body


def _find(events: list, call_id: str) -> tuple[Optional[Any], Optional[Any]]:
    """The call ``call_id`` and its response among ``events``."""
    call = response = None
    for evt in events:
        for part in getattr(getattr(evt, "content", None), "parts", None) or []:
            fc, fr = getattr(part, "function_call", None), getattr(part, "function_response", None)
            if fc is not None and getattr(fc, "id", None) == call_id:
                call = fc
            if fr is not None and getattr(fr, "id", None) == call_id:
                response = fr
    return call, response


def _sources(state: dict, urls: Any) -> list[dict]:
    titles = {s.get("url"): s.get("title") for s in state.get("_kb_sources") or [] if isinstance(s, dict)}
    return [{"url": u, "title": titles.get(u) or None} for u in (urls or []) if isinstance(u, str) and u]


def _connection_name(db, user_id, tool: str) -> Optional[str]:
    from app.agents.shared import tool_connectors as tc

    for row in tc.load(db, user_id):
        if tool.startswith(naming.prefix(row.provider_slug, row.id) + naming.SEPARATOR):
            return row.name
    return None


def _approval(db, user_id, session_id: str, state: dict, call_id: str) -> Optional[Any]:
    """The pending approval a connector write of this chat made, else None."""
    from app.agents.shared.tool_connectors import CALL_IDS_KEY
    from app.models.tool_connector import ToolConnectorPendingCall

    kept = state.get(CALL_IDS_KEY) if isinstance(state.get(CALL_IDS_KEY), dict) else {}
    try:
        broker_call = uuid.UUID(str(kept.get(call_id)))
    except (TypeError, ValueError):
        return None
    return (db.query(ToolConnectorPendingCall)
            .filter(ToolConnectorPendingCall.origin_call_id == broker_call,
                    ToolConnectorPendingCall.user_id == uuid.UUID(str(user_id)),
                    ToolConnectorPendingCall.session_id == session_id)
            .one_or_none())


def _logged(db, user_id, call_id: Any, session_id: Optional[str] = None) -> Optional[Any]:
    """The call log's row of the broker call ``call_id`` (the user's, of this chat when given), else None."""
    from app.models.tool_connector import ToolConnectorCall

    try:
        key = uuid.UUID(str(call_id))
    except (TypeError, ValueError):
        return None
    query = db.query(ToolConnectorCall).filter(ToolConnectorCall.call_id == key,
                                               ToolConnectorCall.user_id == uuid.UUID(str(user_id)))
    if session_id is not None:
        query = query.filter(ToolConnectorCall.session_id == session_id)
    return query.one_or_none()


def _asked(db, user_id, state: dict, call_id: str, session_id: Optional[str] = None) -> Optional[Any]:
    """The call log's row of the write the model call ``call_id`` asked for (``CALL_IDS_KEY``), else None."""
    from app.agents.shared.tool_connectors import CALL_IDS_KEY

    kept = state.get(CALL_IDS_KEY) if isinstance(state.get(CALL_IDS_KEY), dict) else {}
    return _logged(db, user_id, kept.get(call_id), session_id) if kept.get(call_id) else None


def card_end(db, user_id, state: dict, pending_id: str) -> str:
    """An approval card's status once its pending call is gone (a disconnect took it), from the call log's
    row of the write that asked (``turn_connectors.read_approvals``): ``done`` (approved, it ran),
    ``denied``, ``expired``, ``stale``, else ``gone`` (nothing tells of it any more: it can never run)."""
    from app.agents.shared.tool_connectors import APPROVALS_KEY

    cards = state.get(APPROVALS_KEY) if isinstance(state.get(APPROVALS_KEY), dict) else {}
    entry = cards.get(pending_id) if isinstance(cards.get(pending_id), dict) else {}
    asked = _asked(db, user_id, state, entry["call"]) if entry.get("call") else None
    status = asked.status if asked is not None else None
    return {"approved": "done", "denied": "denied", "expired": "expired", "stale": "stale"}.get(status, "gone")


def _ended(db, user_id, session_id: str, state: dict, call_id: str) -> tuple[str, str, bool, Optional[str]]:
    """A write's end once its pending call is gone (its connection disconnected or deleted), from the call
    log: its status, the approved run's text (unwrapped, as the log keeps it), whether it was cut, and the
    connection's name then."""
    from app.agents.shared.tool_connectors import APPROVALS_KEY

    asked = _asked(db, user_id, state, call_id, session_id)
    name = asked.connection_name if asked is not None else None
    if asked is None or asked.status not in ("approved", "denied", "expired", "stale"):
        return "unavailable", "", False, name
    if asked.status != "approved":
        return ("denied" if asked.status == "denied" else "expired"), "", False, name
    cards = state.get(APPROVALS_KEY) if isinstance(state.get(APPROVALS_KEY), dict) else {}
    run_id = next((e.get("exec") for e in cards.values() if isinstance(e, dict) and e.get("call") == call_id), None)
    ran = _logged(db, user_id, run_id, session_id) if run_id else None
    stored = ran.result_json if ran is not None and isinstance(ran.result_json, dict) else {}
    text = stored.get("text") if isinstance(stored.get("text"), str) else None
    if ran is None or ran.status not in ("ok", "tool_error") or text is None:
        return "unavailable", "", False, name
    size = stored.get("bytes") if isinstance(stored.get("bytes"), int) else len(text.encode("utf-8"))
    return ("error" if ran.status == "tool_error" else "done"), text, size > len(text.encode("utf-8")), name


def _connector_view(db, user_id, session_id: str, state: dict, tool: str, args: dict, response: dict,
                    call_id: str) -> ToolSourceResponse:
    shown = json.dumps(broker_results.redact(args or {}), ensure_ascii=False, indent=2, default=str)
    shown, args_cut = _cut(shown, ARGS_LIMIT_BYTES)
    status, raw, truncated, name = response.get("status"), "", bool(response.get("truncated")), None
    if status == "ok":
        raw = _unwrap_connector(str(response.get("result") or ""), truncated)
        status = "error" if response.get("is_error") else "ok"
    else:
        pending = _approval(db, user_id, session_id, state, call_id)
        if pending is None:
            status, raw, truncated, name = _ended(db, user_id, session_id, state, call_id)
        else:
            status = _PENDING.get(pending.status, "needs_approval")
            if status == "needs_approval" and pending.expires_at is not None \
                    and pending.expires_at <= datetime.now(timezone.utc):
                status = "expired"  # never clicked in time: the card can no longer run it
            outcome = pending.outcome_json if isinstance(pending.outcome_json, dict) else {}
            if status == "done":
                raw = _unwrap_connector(str(outcome.get("result") or ""), bool(outcome.get("truncated")))
                truncated = bool(outcome.get("truncated"))
    text, cut = _cut(raw)
    title = _connection_name(db, user_id, tool) or name
    return ToolSourceResponse(kind="connector", tool=tool, title=title, text=text,
                              markdown=False, truncated=truncated or cut, shown_bytes=len(text.encode("utf-8")),
                              args=shown + ("\n…" if args_cut else ""), status=status)


def source_view(db, user_id, session, call_id: str) -> Optional[ToolSourceResponse]:
    """The view of the call ``call_id`` of ``session`` (the caller's own, loaded with its events); None when it
    is not one of its calls or brought nothing in."""
    call, answer = _find(getattr(session, "events", None) or [], call_id)
    tool = getattr(answer, "name", None) or getattr(call, "name", None) or ""
    response = getattr(answer, "response", None)
    if answer is None or not is_source(tool, response):
        return None
    args = dict(getattr(call, "args", None) or {}) if call is not None else {}
    state = session.state or {}
    if is_connector(tool):
        return _connector_view(db, user_id, session.id, state, tool, args, response, call_id)
    if tool == WEB_SEARCH:
        text, cut = _cut(str(response.get("content") or ""))
        return ToolSourceResponse(kind="web_search", tool=tool, title=str(args.get("query") or "")[:300] or None,
                                  text=text, markdown=True, truncated=cut, shown_bytes=len(text.encode("utf-8")),
                                  sources=_sources(state, response.get("sources")))
    text, cut = _cut(_unwrap_tag(str(response.get("text") or ""), "extracted_content"))
    url = str(response.get("url") or args.get("url") or "") or None
    return ToolSourceResponse(kind="link", tool=tool, url=url, text=text, markdown=True, truncated=cut,
                              shown_bytes=len(text.encode("utf-8")))


def widget_view(db, user_id, session, call_id: str) -> Optional[dict]:
    """The connector's own card of the call ``call_id`` of ``session`` (the caller's own): ``{html, data}``, else None."""
    from app.services.tool_connectors import widgets  # it reaches servers: never loaded with the turn worker's imports

    return widgets.view(_asked(db, user_id, session.state or {}, call_id, session.id))


__all__ = ["SOURCE_LIMIT_BYTES", "attach_connector_names", "card_end", "is_connector", "is_source", "source_view",
           "widget_view"]
