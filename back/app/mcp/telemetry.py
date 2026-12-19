"""MCP product analytics: tool calls, prompts, the protocol handshake, auth failures.

Every MCP event the backend sends goes through ``emit_event`` here, which goes
through ``app.services.analytics.capture`` — the single custom-event entry
point. Error TRACKING stays on ``logger.error`` / whitelisted ``logger.warning``
(the error-tracking log handler); nothing here ever carries an exception.

Tool calls use product analytics' canonical MCP Analytics schema (``$mcp_tool_call``,
``$mcp_initialize`` — analytics.com/docs/mcp-analytics/events)
so its tool-stats, failures and client views work, but we emit them ourselves
instead of using the ``analytics.mcp`` SDK: that SDK ships raw parameters and
responses, and this server's rule is that NO CONTENT LEAVES THE PROCESS (
``audit.py``). So ``$mcp_parameters`` is only ever the content-free
``args_summary``, and there is never a ``$mcp_response`` or ``$mcp_error_message``.

Connection lifecycle and Settings events live in ``telemetry_lifecycle.py``;
the fastmcp middleware and the OAuth-route observer in ``observe.py``.

Pre-login events have no user: their distinct_id is ``mcp_client:<client_id>``
(or ``mcp_anonymous``) with ``$process_person_profile: false`` so no phantom
persons are minted, and they always carry ``client_id`` so a funnel can join
them to the user's events once consent happens.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from app.mcp.errors import ERROR_STATUSES
from app.services import analytics
from app.services.analytics import capture
from app.mcp.analytics_names import MCP_SOURCE

logger = logging.getLogger(__name__)

SERVER_NAME = "Postory"
ANONYMOUS_ID = "mcp_anonymous"

#: How long a resolved DCR ``client_name`` is trusted in-process. A name only
#: changes on a new registration, which is a new client_id.
CLIENT_NAME_TTL_S = 600.0
#: One ``mcp_auth_rejected`` per (verified grant, reason) per process in this
#: window, so a client looping on a dead token cannot flood Analytics.
AUTH_REJECT_THROTTLE_S = 300.0
#: Failures with no verified grant — a random bearer token, an OAuth error —
#: are keyed on their reason alone: one event per window per process, carrying
#: how many were suppressed since the last one. Nothing a caller sends can mint
#: a new key.
UNVERIFIED_THROTTLE_S = 60.0
_MAX_ENTRIES = 4096
MAX_CLIENT_NAME_LEN = 80

#: What a client-supplied identifier must look like before it is sent anywhere.
#: Anything else (a pasted URL, a paragraph) is replaced, never forwarded.
_SAFE_ID = re.compile(r"\A[A-Za-z0-9_.:@+-]{1,64}\Z")
_SAFE_CODE = re.compile(r"\A[a-z0-9_]{1,64}\Z")

_lock = threading.Lock()
_client_names: "OrderedDict[str, tuple[float, Optional[str]]]" = OrderedDict()


class Throttle:
    """Per-key time windows in a bounded table. When full, the OLDEST keys are
    evicted — never the whole table, which would reset every live window."""

    def __init__(self, max_entries: int = _MAX_ENTRIES) -> None:
        self._max = max_entries
        self._lock = threading.Lock()
        self._entries: "OrderedDict[Any, list]" = OrderedDict()

    def admit(self, key: Any, window_s: float) -> Optional[int]:
        """None when ``key`` is inside its window (counted as suppressed);
        otherwise how many were suppressed since the last admitted one."""
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[0] > now:
                entry[1] += 1
                return None
            suppressed = entry[1] if entry is not None else 0
            self._entries[key] = [now + window_s, 0]
            self._entries.move_to_end(key)
            while len(self._entries) > self._max:
                self._entries.popitem(last=False)
            return suppressed

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_auth_rejections = Throttle()
_oauth_errors = Throttle()


def enabled() -> bool:
    """Mirrors ``analytics.capture``'s own guard, so disabled environments (dev,
    tests) skip the lookups an event would need, not just the send."""
    return analytics.enabled()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_id(value: Any) -> Optional[str]:
    """``value`` if it is identifier-shaped, else None."""
    text = str(value) if value is not None else ""
    return text if _SAFE_ID.match(text) else None


def safe_code(value: Any) -> Optional[str]:
    """A protocol error code (``invalid_grant``) or None — never free text."""
    text = str(value) if value is not None else ""
    return text if _SAFE_CODE.match(text) else None


def clean_client_name(name: Any) -> Optional[str]:
    """Third-party, self-declared text: capped, a display string only."""
    resolved = str(name).strip()[:MAX_CLIENT_NAME_LEN] if name else ""
    return resolved or None


def client_distinct_id(client_id: Optional[str]) -> str:
    cid = safe_id(client_id)
    return f"mcp_client:{cid}" if cid else ANONYMOUS_ID


def emit_event(
    *,
    event: str,
    distinct_id: str | UUID | None,
    properties: dict[str, Any],
    anonymous: bool = False,
) -> None:
    """Send one MCP event. Never raises. ``anonymous`` (or no distinct_id) sends
    it without a person profile, under the client's pseudo-id."""
    if not enabled():
        return
    try:
        props = {k: v for k, v in properties.items() if v is not None}
        if anonymous or distinct_id is None:
            props["$process_person_profile"] = False
            if distinct_id is None:
                distinct_id = client_distinct_id(props.get("client_id"))
        capture(distinct_id=distinct_id, event=event, properties=props)
    except Exception:  # noqa: BLE001 — observability must never break the call
        logger.debug("MCP telemetry failed for event=%s", event, exc_info=True)


# --------------------------------------------------------------------------- #
# DCR client names (in-process TTL cache — never a DB hit per call)
# --------------------------------------------------------------------------- #
def remember_client_name(client_id: Optional[str], name: Any) -> None:
    if not client_id:
        return
    with _lock:
        _client_names[client_id] = (
            time.monotonic() + CLIENT_NAME_TTL_S,
            clean_client_name(name),
        )
        _client_names.move_to_end(client_id)
        while len(_client_names) > _MAX_ENTRIES:
            _client_names.popitem(last=False)


def client_name(client_id: Optional[str]) -> Optional[str]:
    """The DCR client's own ``client_name``. Synchronous and may query once per
    TTL per client — call it from a worker thread, never the event loop."""
    if not client_id or not enabled():
        return None
    with _lock:
        hit = _client_names.get(client_id)
    if hit is not None and hit[0] > time.monotonic():
        return hit[1]
    try:
        from app.mcp import oauth_store

        data = oauth_store.get_client_data(client_id)
    except Exception:  # noqa: BLE001
        logger.debug("MCP client name lookup failed", exc_info=True)
        return None
    name = data.get("client_name") if isinstance(data, dict) else None
    remember_client_name(client_id, name)
    return clean_client_name(name)


# --------------------------------------------------------------------------- #
# Tool calls
# --------------------------------------------------------------------------- #
#: Set by the middleware around one ``tools/call``; the registry wrapper marks
#: it when it recorded the call itself, so a failure the wrapper never saw
#: (argument validation, unknown tool) is counted exactly once. A dict, not a
#: bool, so a mark made inside a copied context is still visible outside it.
_TOOL_CALL: ContextVar[Optional[dict]] = ContextVar("mcp_tool_call", default=None)


def begin_tool_call() -> tuple[dict, Token]:
    holder = {"tracked": False, "logged": False}
    return holder, _TOOL_CALL.set(holder)


def end_tool_call(token: Token) -> None:
    _TOOL_CALL.reset(token)


def mark_tool_call(*, tracked: bool = False, logged: bool = False) -> None:
    holder = _TOOL_CALL.get()
    if holder is None:
        return
    holder["tracked"] = holder["tracked"] or tracked
    holder["logged"] = holder["logged"] or logged


def _ai_app_call(extra: Optional[dict], client_id: Optional[str]) -> bool:
    """An MCP call on an OAuth grant. ``guard._record_call`` passes
    ``transport`` and ``credential``; ``observe``'s refused-before-the-tool
    calls pass neither, so a key there is told by its grant's client id
    (``apikey:<key id>``, ``services/api_keys.CLIENT_ID_PREFIX``)."""
    from app.services.api_keys import CLIENT_ID_PREFIX

    facts = extra or {}
    credential = facts.get("credential") or (
        "api_key" if str(client_id or "").startswith(CLIENT_ID_PREFIX) else "oauth"
    )
    return credential == "oauth" and facts.get("transport", "mcp") == "mcp"


def tool_call(
    *,
    user_id: UUID | str | None,
    tool: str,
    duration_ms: Optional[int],
    status: str,
    error_code: Optional[str],
    args_summary: Optional[dict],
    client_id: Optional[str],
    grant_id: Optional[UUID | str],
    tool_class: Optional[str] = None,
    rate_class: Optional[str] = None,
    is_mutating: Optional[bool] = None,
    extra: Optional[dict] = None,
) -> None:
    """``$mcp_tool_call``. Synchronous (client-name lookup) — worker thread."""
    if not enabled():
        return
    name = client_name(client_id)
    # Only our own failure is an error (`errors.ERROR_STATUSES`): a refusal,
    # a denial or a rate limit is an answer.
    is_error = status in ERROR_STATUSES
    stamp = now_iso()
    properties: dict[str, Any] = {
        "$mcp_source": MCP_SOURCE,
        "$mcp_server_name": SERVER_NAME,
        "$mcp_tool_name": tool,
        "$mcp_tool_category": tool_class,
        "$mcp_duration_ms": duration_ms,
        "$mcp_is_error": is_error,
        "$mcp_error_type": (error_code or status) if is_error else None,
        # Content-free by construction (registry.default_args_summary or a
        # tool's own summarizer) — NEVER the raw arguments. `*_sha` keys are
        # dropped: an unsalted 16-hex fingerprint of a short post can be
        # recovered by guessing. They stay in the audit row, which is ours.
        "$mcp_parameters": {
            k: v for k, v in (args_summary or {}).items() if not str(k).endswith("_sha")
        },
        "$mcp_client_name": name,
        "tool_class": tool_class,
        "rate_class": rate_class,
        "status": status,
        "error_code": error_code,
        "client_id": client_id,
        "client_name": name,
        "grant_id": grant_id,
        "is_mutating": is_mutating,
        **(extra or {}),
    }
    if user_id is not None:
        properties["$set"] = {"mcp_last_tool_call_at": stamp}
        # The first AI-app call only: an MCP call on an OAuth grant. A ``pst_``
        # key or a REST call is no AI app connecting.
        if _ai_app_call(extra, client_id):
            properties["$set_once"] = {"mcp_first_tool_call_at": stamp}
    emit_event(
        event="$mcp_tool_call",
        distinct_id=user_id,
        properties=properties,
        anonymous=user_id is None,
    )


def initialize(
    *,
    user_id: Optional[str],
    client_id: Optional[str],
    grant_id: Optional[str],
    client_name_declared: Any,
    client_version: Any,
    protocol_version: Any,
) -> None:
    """``$mcp_initialize`` — the name/version the client declares in the
    handshake (identifier-shaped, capped), not the DCR registration's."""
    emit_event(
        event="$mcp_initialize",
        distinct_id=user_id,
        anonymous=user_id is None,
        properties={
            "$mcp_source": MCP_SOURCE,
            "$mcp_server_name": SERVER_NAME,
            "$mcp_client_name": clean_client_name(client_name_declared),
            "$mcp_client_version": clean_client_name(client_version),
            "$mcp_protocol_version": clean_client_name(protocol_version),
            "client_id": client_id,
            "grant_id": grant_id,
        },
    )


def prompt_get(
    *,
    user_id: Optional[str],
    client_id: Optional[str],
    prompt: Any,
    is_error: bool,
) -> None:
    """``$mcp_prompt_get`` — which server prompt a client rendered (``mcp/prompts.py``).

    The NAME only, never an argument value: an argument is whatever the user
    typed (a handle, a topic, a post link). The name is client-sent, so it is
    identifier-checked like any other id.
    """
    emit_event(
        event="$mcp_prompt_get",
        distinct_id=user_id,
        anonymous=user_id is None,
        properties={
            "$mcp_source": MCP_SOURCE,
            "$mcp_server_name": SERVER_NAME,
            "prompt": safe_id(prompt) or "invalid_prompt_name",
            "$mcp_is_error": is_error,
            "client_id": client_id,
        },
    )


def widget_read(
    *,
    user_id: Optional[str],
    client_id: Optional[str],
    uri: Any,
    is_error: bool,
) -> None:
    """``$mcp_widget_read`` — a host fetched an in-chat card (``mcp/widgets``).

    Hosts preload a card at ``tools/list`` and cache it by URI, so this counts
    cache fills per host, not renders. The URI is client-sent and carries a
    ``/``, which ``safe_id`` refuses, so it is reported only when it is one of
    OUR current card URIs; a host's cached URI of a known card from an earlier
    catalog (served the current card) as ``stale:<name>``, its hash dropped.
    """
    from app.mcp.widgets import stale_widget, widget_uris

    text = str(uri) if uri is not None else ""
    stale = stale_widget(text)
    emit_event(
        event="$mcp_widget_read",
        distinct_id=user_id,
        anonymous=user_id is None,
        properties={
            "$mcp_source": MCP_SOURCE,
            "$mcp_server_name": SERVER_NAME,
            "uri": text if text in widget_uris() else (
                f"stale:{stale}" if stale else "invalid_uri"
            ),
            "$mcp_is_error": is_error,
            "client_id": client_id,
        },
    )


# --------------------------------------------------------------------------- #
# Auth and OAuth failures
# --------------------------------------------------------------------------- #
def auth_rejected(
    *,
    reason: str,
    user_id: Optional[UUID] = None,
    client_id: Optional[str] = None,
    grant_id: Optional[UUID] = None,
) -> None:
    """``mcp_auth_rejected`` — WHY a bearer token failed, which the client is
    deliberately never told (one uniform 401). ``user_id`` and ``grant_id`` are
    passed only from a signature-verified payload; with no grant the event is
    throttled on the reason alone and sent without a person profile."""
    if not enabled():
        return
    if grant_id is not None:
        suppressed = _auth_rejections.admit(("grant", str(grant_id), reason), AUTH_REJECT_THROTTLE_S)
    else:
        suppressed = _auth_rejections.admit(("reason", reason), UNVERIFIED_THROTTLE_S)
    if suppressed is None:
        return
    emit_event(
        event="mcp_auth_rejected",
        distinct_id=user_id,
        anonymous=user_id is None,
        properties={
            "reason": reason,
            "client_id": safe_id(client_id),
            "grant_id": grant_id,
            "suppressed_count": suppressed,
        },
    )


def oauth_error(
    *,
    endpoint: str,
    http_status: Optional[int],
    oauth_error_code: Optional[str],
    grant_type: Optional[str] = None,
    client_id: Optional[str] = None,
    probe: bool = False,
) -> None:
    """``mcp_oauth_error`` — a failed /register, /authorize, /token or /revoke,
    including the ones the SDK answers without reaching our provider.
    Unauthenticated, so throttled process-wide per (endpoint, code, probe): the
    ``client_id`` is that of the first failure in the window. ``probe``: the
    request carried no parameter at all — a crawler, never a lost connect."""
    if not enabled():
        return
    suppressed = _oauth_errors.admit((endpoint, oauth_error_code, probe), UNVERIFIED_THROTTLE_S)
    if suppressed is None:
        return
    emit_event(
        event="mcp_oauth_error",
        distinct_id=None,
        anonymous=True,
        properties={
            "endpoint": endpoint,
            "http_status": http_status,
            "oauth_error": oauth_error_code,
            "grant_type": grant_type,
            "client_id": safe_id(client_id),
            "probe": probe,
            "suppressed_count": suppressed,
        },
    )
