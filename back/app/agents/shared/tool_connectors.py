"""A chat's tool connectors: every connection
the user connected and left on in Settings → Connectors is there in every chat (no per-chat
switch — the agent takes one in itself, or the user names it by ``@``); the ``@slug`` that names one;
and which of them the chat loaded.

* ``ACTIVE_KEY`` — the connections whose tools the chat loaded, a list of ids in session state: an
  ``@slug`` in a typed message or the agent's ``use_connector`` loads one, and it stays loaded so the
  next turn has its tools; the oldest leaves when the tools pass :data:`MAX_TURN_TOOLS`
  (:func:`loaded_with`). No request writes it. The broker reads it from the session row
  (``broker_checks.session_connectors``) and refuses a connection not loaded; a connection turned off
  in Settings or not connected has no tools anywhere (:attr:`Connection.usable`, read each call).
* :func:`chat_slugs` — each connection's ``@slug``, stored at connect (``tool_connections.chat_slug``,
  ``services/at_namespace.allocate_chat_slug``) and never recomputed: the catalog slug (``notion``), a
  custom one's name made a slug (``my-mcp``), unique in the user's one ``@`` namespace with their
  elements. A row an older image wrote without one gets it on :func:`load`.
* :func:`named_ids` — the user's own usable connections the message names by ``@slug``: a
  structured token (``services/at_tokens``), no free-text matching; a token naming none
  of them is text (an X handle), and one an element of theirs has is the element's
  (``at_namespace.resolve_at``).

Safe in the agent-worker role (no TOKEN_ENCRYPTION_KEY): it reads columns, never a row
with its encrypted secrets, and imports no decrypt path.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Optional

from sqlalchemy.orm import Session

from app.services.at_tokens import token_slugs
from app.services.tool_connectors import catalog

#: The connection ids whose tools the chat loaded (``broker_checks.ACTIVE_KEY`` reads the same key).
ACTIVE_KEY = "_active_connectors"
#: The user's connections as this turn reads them (``agent_v2.nodes.agent_source_node``): the per-turn
#: block and ``use_connector`` read it, never a server's own text.
CONNECTORS_KEY = "_v2_connectors"
#: Whether the user has the connector that reads public social media (``catalog.SOCIAL_READER``) on and connected,
#: read every turn; None when they were not read or it is there but off or to reconnect.
SOCIAL_KEY = "_v2_social_reader"
#: The writes this chat's connectors already ran (``broker_checks.recent_writes``), read every turn.
RECENT_KEY = "_v2_connector_recent"
#: A ``connector_approval`` click's decision (``approve`` · ``deny`` · ``approve_always``), written every turn.
DECISION_KEY = "_turn_connector_decision"
#: ``{<the model's function-call id>: <the broker's call_id>}``, the chat's newest calls: how a chat's tool chip
#: finds its write's approval (``tool_connectors_toolset.call``, ``services/sessions/tool_sources.py``).
CALL_IDS_KEY = "_v2_connector_call_ids"
#: ``{<pending call id>: {"call": <the asking model call's id>, "exec": <the approval's execution call_id>}}``,
#: the chat's newest approval cards: how a chip reads its write's end from the call log (which outlives the
#: connection) once a disconnect took the pending call (``services/sessions/tool_sources.py``).
APPROVALS_KEY = "_v2_connector_approvals"
#: The most entries :data:`CALL_IDS_KEY` and :data:`APPROVALS_KEY` keep.
MAX_KEPT_CALLS = 200
#: The most connector tools one turn offers the model (the plan's cap).
MAX_TURN_TOOLS = 40
#: ``{connection_id: [server tool names]}``: tools the model asked for by name (``use_connector``), offered
#: first, so a connector with more than the cap is reachable whole, not only its server's first ones.
PICKED_KEY = "_v2_connector_picked"
CONNECTED = "connected"
OFF = "off"

_SLUG_UNSAFE = re.compile(r"[^a-z0-9]+")
SLUG_MAX = 32


@dataclass(frozen=True)
class Connection:
    """One connection as the chat reads it: no secret, no server text but the tools' snapshot."""

    id: str
    provider_slug: str
    name: str
    status: str
    enabled: bool
    created_at: Optional[datetime] = None
    tools: list[dict] = field(default_factory=list)
    #: The stored ``@slug`` (:func:`load` fills a missing one).
    chat_slug: Optional[str] = None

    @property
    def usable(self) -> bool:
        return self.enabled and self.status == CONNECTED

    @property
    def offered(self) -> list[dict]:
        """Its approved tools the model may see (``off`` ones never), in the snapshot's order."""
        return [t for t in self.tools if isinstance(t, dict) and t.get("name") and t.get("policy") != OFF]


def load(db: Session, user_id: uuid.UUID | str, *, tools: bool = False) -> list[Connection]:
    """The user's connections, oldest first; ``tools``: with their approved snapshot."""
    from app.models.tool_connector import ToolConnection

    columns = [ToolConnection.id, ToolConnection.provider_slug, ToolConnection.name, ToolConnection.status,
               ToolConnection.is_enabled, ToolConnection.created_at, ToolConnection.chat_slug]
    if tools:
        columns.append(ToolConnection.tools_snapshot)
    rows = (db.query(*columns).filter(ToolConnection.user_id == uuid.UUID(str(user_id)))
            .order_by(ToolConnection.created_at.asc(), ToolConnection.id.asc()).all())
    return [Connection(id=str(r[0]), provider_slug=r[1], name=r[2], status=r[3], enabled=bool(r[4]),
                       created_at=r[5], chat_slug=r[6],
                       tools=list(r[7] or []) if tools else []) for r in rows]


def load_now(user_id: uuid.UUID | str, *, tools: bool = False) -> list[Connection]:
    """:func:`load` in its own session (a turn's thread)."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return load(db, user_id, tools=tools)
    finally:
        db.close()


def recent_now(user_id: uuid.UUID | str, session_id: str) -> list[dict]:
    """The chat's last connector writes (``broker_checks.recent_writes``), in its own session (a turn's thread)."""
    from app.database import SessionLocal
    from app.services.tool_connectors.broker_checks import recent_writes

    db = SessionLocal()
    try:
        return recent_writes(db, uuid.UUID(str(user_id)), session_id)
    finally:
        db.close()


def slugify(name: str) -> str:
    """A custom connection's name as an ``@slug``: Latin letters and digits joined by hyphens, a letter first."""
    slug = _SLUG_UNSAFE.sub("-", (name or "").lower()).strip("-")[:SLUG_MAX].strip("-")
    if not slug:
        return "mcp"
    return slug if slug[0].isalpha() else f"mcp-{slug}"[:SLUG_MAX].strip("-")


def chat_slugs(rows: Iterable[Connection]) -> dict[str, str]:
    """Each connection's stored ``@slug`` by id (module docstring); a row read without one (never
    through :func:`load`) reads as its base slug."""
    return {row.id: row.chat_slug or base_slug(row.provider_slug, row.name) for row in rows}


def base_slug(provider_slug: str, name: str) -> str:
    """The first ``@slug`` a connection tries: its catalog slug, a custom one's name as a slug."""
    return provider_slug if provider_slug != catalog.CUSTOM else slugify(name)


def named_ids(rows: Iterable[Connection], text: str, *, taken: Iterable[str] = ()) -> list[str]:
    """The ids of the usable connections ``text`` names by ``@slug``, in the order named; a slug in
    ``taken`` (one of the user's elements) is not theirs."""
    rows = list(rows)
    skip = set(taken)
    slugs = [s for s in token_slugs(text) if s not in skip]
    if not slugs:
        return []
    ids = chat_slugs(rows)
    by_slug = {ids[row.id]: row for row in rows}
    return [by_slug[s].id for s in slugs if s in by_slug and by_slug[s].usable]


def stored_ids(state: Any) -> list[str]:
    """The ids of the connections the chat loaded, as stored."""
    value = (state or {}).get(ACTIVE_KEY) if state is not None else None
    return [str(v) for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def loaded_with(rows: Iterable[Connection], loaded: Iterable[str], added: Iterable[str]) -> list[str]:
    """The chat's loaded connections with ``added`` loaded too: one already loaded keeps its place (the
    turn's tool list stays as it was, the provider's prompt cache with it), a new one goes last; then,
    while their tools pass :data:`MAX_TURN_TOOLS`, the oldest that is not one just added leaves. Only the
    user's usable connections (``rows`` with their tools) are kept."""
    by_id = {row.id: row for row in rows if row.usable}
    new = [i for i in dict.fromkeys(str(a) for a in added) if i in by_id]
    order = [i for i in dict.fromkeys(str(v) for v in loaded) if i in by_id]
    order += [i for i in new if i not in order]
    while len(order) > 1 and order[0] not in new and sum(len(by_id[i].offered) for i in order) > MAX_TURN_TOOLS:
        order.pop(0)
    return order


def turn_entries(rows: Iterable[Connection], loaded: Iterable[str]) -> list[dict]:
    """The user's connections for this turn's state (:data:`CONNECTORS_KEY`): our own facts only — the
    name, the ``@slug``, the catalog's line, the state, whether the chat loaded its tools."""
    rows = list(rows)
    slugs = chat_slugs(rows)
    on = set(loaded)
    out = []
    for row in rows:
        entry = catalog.entry(row.provider_slug)
        out.append({
            "id": row.id, "name": row.name, "slug": slugs[row.id],
            "what": entry.description if entry is not None else None,
            "status": row.status, "enabled": row.enabled, "loaded": row.id in on,
        })
    return out


def keep_approval(state: Any, pending_id: str, **ids: str) -> None:
    """Note on the chat ``ids`` (``call``, ``exec``) of the approval card ``pending_id`` (:data:`APPROVALS_KEY`)."""
    kept = state.get(APPROVALS_KEY) if isinstance(state.get(APPROVALS_KEY), dict) else {}
    entry = {**(kept.get(pending_id) if isinstance(kept.get(pending_id), dict) else {}), **ids}
    rest = [(k, v) for k, v in kept.items() if k != pending_id]
    state[APPROVALS_KEY] = dict((rest + [(pending_id, entry)])[-MAX_KEPT_CALLS:])


def turn_connectors(state: Any) -> list[dict]:
    value = state.get(CONNECTORS_KEY) if state is not None else None
    return [e for e in value if isinstance(e, dict) and e.get("id")] if isinstance(value, list) else []


#: A pending call's states once an approval won it (``broker_approval``: ``approved`` -> ``executing`` -> ``done``).
WON = ("approved", "executing", "done")
ALWAYS = "always"
ASK = "ask"


def allow_always(db: Session, user_id: uuid.UUID | str, pending_id: str, call_id: uuid.UUID) -> bool:
    """A card's "Always allow", once its approval WON: the pending call holds this click's execution claim
    (``exec_call_id``) in a won state — never a denied, expired, stale or already-used card, nor a second click
    (its claim lost). Its tool's policy becomes ``always`` in the approved snapshot, under the connection's row
    lock; a tool that may delete or overwrite never does (``snapshot.set_policies``' rule). Whether it was set.
    Columns only: the connection's encrypted secrets are never loaded (the agent-worker role)."""
    from app.models.tool_connector import ToolConnection, ToolConnectorPendingCall as Pending

    try:
        key, user = uuid.UUID(str(pending_id)), uuid.UUID(str(user_id))
    except ValueError:
        return False
    won = db.query(Pending.connection_id, Pending.tool, Pending.tool_hash, Pending.connection_identity).filter(
        Pending.id == key, Pending.user_id == user, Pending.exec_call_id == call_id, Pending.status.in_(WON),
    ).one_or_none()
    if won is None:
        return False
    locked = db.query(ToolConnection.tools_snapshot, ToolConnection.identity).filter(
        ToolConnection.id == won[0], ToolConnection.user_id == user).with_for_update().one_or_none()
    tools, identity = locked if locked is not None else (None, None)
    tool = next((t for t in tools or [] if isinstance(t, dict) and t.get("name") == won[1]), None)
    # The card speaks only for the grant and the tool version it was made under (a reconnect or a
    # newly approved snapshot since makes it stale), and only from ``ask``: a policy the user set
    # meanwhile (off, always) is never overwritten by a late click.
    if tool is None or identity != won[3] or tool.get("hash") != won[2] \
            or (tool.get("annotations") or {}).get("destructiveHint") is True or tool.get("policy") != ASK:
        db.rollback()
        return False
    changed = [{**t, "policy": ALWAYS} if t is tool else t for t in tools]
    db.query(ToolConnection).filter(ToolConnection.id == won[0]).update(
        {ToolConnection.tools_snapshot: changed}, synchronize_session=False)
    db.commit()
    return True


def allow_always_now(user_id: uuid.UUID | str, pending_id: str, call_id: uuid.UUID) -> bool:
    """:func:`allow_always` in its own session (a turn's thread)."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return allow_always(db, user_id, pending_id, call_id)
    finally:
        db.close()


__all__ = [
    "ACTIVE_KEY", "APPROVALS_KEY", "CALL_IDS_KEY", "CONNECTORS_KEY", "Connection", "DECISION_KEY", "MAX_KEPT_CALLS",
    "MAX_TURN_TOOLS", "PICKED_KEY", "RECENT_KEY", "SOCIAL_KEY", "base_slug", "chat_slugs", "keep_approval", "load", "load_now", "loaded_with", "named_ids", "recent_now", "slugify", "stored_ids", "token_slugs", "turn_connectors", "turn_entries",
]
