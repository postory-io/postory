"""The chat's connector tools: a user's outside services, called through the broker.

``ToolConnectorsToolset`` (one shared instance on ``chat_agent``, so the cached graph holds nothing of a
user's) lists, before every model call of a turn, the tools of the connections this chat loaded
(``tool_connectors.ACTIVE_KEY``: by ``@slug`` or ``use_connector``) that are still on in Settings and
connected (read from their rows each call, so turning one off stops its tools at the next call): each
one's APPROVED snapshot only — its ``pending_snapshot`` never
reaches the model — named ``<prefix>__<tool>`` (``tool_connectors.naming``), with the server's
description and input schema, ``off`` tools left out, at most :data:`MAX_TURN_TOOLS` a turn: those the model
asked for by name first (``use_connector``'s ``tools``), then in the order the chat loaded them and the snapshot's. None in a turn an AI app or the API started
(never a connector called through Postory's own MCP or API: confused deputy), none without
``TOOL_BROKER_SECRET``, none after this turn made an approval card. It lists again each call
(``disable_invocation_cache``), so a connection ``use_connector`` loads is there at the next one.

A call goes to ``back`` over signed internal HTTP (``broker_client``: this role holds no
TOKEN_ENCRYPTION_KEY and imports no decrypt path), one ``call_id`` per model call. The
broker's answer becomes the model's:

* ``ok`` — the result, already wrapped as untrusted data and cut (``broker_results``); the turn is then "tainted": a
  later write asks for approval whatever its policy (in every later turn too after a read's answer, or a page, a
  search or a stranger's reply read in the chat: ``shared.outside_text``, ``broker_checks.chat_took_data``), and
  Postory's own outward changes wait for a click (``agent_v2.click_gate``); the files the broker saved
  straight to Media from it (``saved_files``) join this turn's saved files (:data:`SAVED_KEY`);
* ``needs_approval`` — nothing ran: the reply gets a ``connector_approval`` card (``schedule_cards.
  log_cards``), the model says in one line what will happen and calls no connector again this turn;
* a refusal (``tool_changed``, ``reconnect_needed``, a limit, …) — one short fact the reply tells the
  user, with Settings → Connectors where they fix it; a connection refused for itself offers no tool
  for the rest of the turn, so nothing retries it in a loop;
* ``unavailable`` (the broker unreachable) — no connector tool for the rest of the turn, logged once.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any, Optional

from google.adk.tools import ToolContext
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.base_toolset import BaseToolset
from google.genai import types

from app.agents.shared import tool_connectors as tc
from app.services.chat_attachments import library_audio
from app.services.tool_connectors import broker_client, naming

logger = logging.getLogger(__name__)

MAX_TURN_TOOLS = tc.MAX_TURN_TOOLS
#: ``{"turn"}``: a connector's data entered this turn (its later writes ask, the broker checks it too).
TAINT_KEY = "_v2_connector_data"
#: ``{"turn"}``: this turn made an approval card: no connector tool more this turn.
ASKED_KEY = "_v2_connector_asked"
#: ``{"turn", "ids", "all"}``: connections refused for themselves this turn; ``all``: the broker unreachable.
SHUT_KEY = "_v2_connectors_shut"
#: ``{"turn", "files": [{asset_id, name, media_type, duration_seconds}]}``: the files saved to Media this
#: turn (by the broker from a connector's answer, or by ``save_file``), oldest first, one per asset.
SAVED_KEY = "_v2_turn_saved_files"
MAX_SAVED = 20
#: ``{"links": {ref: url}}``: the links this chat's own connector calls answered (``broker_results.links``),
#: newest last, at most :data:`MAX_LINKS_KEPT`: what ``attach_url`` and ``save_file`` may take besides the user's.
LINKS_KEY = "_v2_connector_links"
MAX_LINKS_KEPT = 60
CALL_IDS_KEY = tc.CALL_IDS_KEY
MAX_CALL_IDS = tc.MAX_KEPT_CALLS

#: Refusals of the connection itself: its tools leave the turn.
_SHUT_CODES = ("reconnect_needed", "review_needed", "tool_changed", "connector_disabled", "connector_error",
               "connector_not_found", "connector_not_active", "connector_changed", "encryption_unavailable")
#: What the user fixes in Settings → Connectors.
_SETTINGS_CODES = ("reconnect_needed", "review_needed", "tool_changed", "connector_disabled", "connector_error",
                   "connector_not_found", "tool_off", "connector_changed")
#: Beside an answer the service's own card draws in the chat (``tool_connectors.widgets``).
WIDGET_LINE = ("The user sees this answer as a card right here: its posts, player, pictures and words, with a link to each "
               "post. Don't give them again in the reply (no list of the posts, no words of the video written out, no `![]` "
               "of its files) unless they ask for them changed, translated or put in a text: say what they asked to know.")
APPROVAL_LINE = ("Nothing ran yet: the user sees an approval card for this call under your reply and it runs only "
                 "when they press Approve (the button's name in any language). End your reply now with one short "
                 "line saying what it will do; call no connector tool again.")
UNAVAILABLE_LINE = "Connectors are not available right now; go on without them and say so if the user asked."

_warned_no_secret = False


def settings_url() -> str:
    """Settings → Connectors (``mcp.tool_connector_ops.settings_url``'s page)."""
    from app.config import settings

    return f"{settings.frontend_url.rstrip('/')}/settings/connectors"


def turn_task(state: Any) -> str:
    """The running turn's task id (the broker's ``turn_id``); '' outside a queued turn."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    record = state.get(TURN_RECORD_KEY) if state is not None else None
    task = record.get("task_id") if isinstance(record, dict) else None
    return str(task or "")


def this_turn(state: Any, key: str) -> Optional[dict]:
    value = state.get(key) if state is not None else None
    turn = turn_task(state)
    return value if isinstance(value, dict) and turn and value.get("turn") == turn else None


def saved_cards(files: Any) -> list[dict]:
    """The reply's ``media_saved`` card (``schemas.session.ActionCard``) for files saved to Media, else []."""
    # A file a connector's speech made keeps its voice: a voice Element of it says which voice it is.
    rows = [{**{k: f.get(k) for k in ("asset_id", "name", "media_type", "duration_seconds", "url")},
             **({"voice": f["voice"]} if f.get("voice") else {}),
             **({"audio_n": f["audio_n"]} if f.get("audio_n") else {})}
            for f in files if isinstance(f, dict) and f.get("asset_id")] if isinstance(files, list) else []
    return [{"kind": "media_saved", "saved_files": rows}] if rows else []


def keep_saved(state: Any, files: Any) -> None:
    """Add ``files`` (the broker's ``saved_files``) to this turn's saved files (:data:`SAVED_KEY`)."""
    fresh = [f for f in files if isinstance(f, dict) and f.get("asset_id")] if isinstance(files, list) else []
    if not fresh or state is None:
        return
    now = this_turn(state, SAVED_KEY) or {"turn": turn_task(state), "files": []}
    kept = {str(f.get("asset_id")): f for f in now.get("files") or [] if isinstance(f, dict)}
    for f in fresh:
        kept[str(f["asset_id"])] = {k: f.get(k) for k in ("asset_id", "name", "media_type", "duration_seconds")}
    state[SAVED_KEY] = {"turn": now["turn"], "files": list(kept.values())[-MAX_SAVED:]}


def keep_links(state: Any, call_id: Any, links: Any) -> None:
    """Remember the links a call of this chat answered, by their refs (:data:`LINKS_KEY`)."""
    from app.services.tool_connectors.broker_results import ref

    fresh = {ref(call_id, e["n"]): e["url"] for e in links if isinstance(e, dict) and isinstance(e.get("n"), int)
             and isinstance(e.get("url"), str)} if isinstance(links, list) and call_id else {}
    if not fresh or state is None:
        return
    now = state.get(LINKS_KEY) if isinstance(state.get(LINKS_KEY), dict) else {}
    kept = {**(now.get("links") if isinstance(now.get("links"), dict) else {}), **fresh}
    state[LINKS_KEY] = {"links": dict(list(kept.items())[-MAX_LINKS_KEPT:])}


def connector_link(state: Any, value: Any) -> Optional[str]:
    """The URL ``value`` names when it is a link (or the ref of one) this chat's own connector calls answered."""
    now = state.get(LINKS_KEY) if state is not None and isinstance(state.get(LINKS_KEY), dict) else {}
    links = now.get("links") if isinstance(now.get("links"), dict) else {}
    value = str(value or "").strip()
    if value in links:
        return links[value]
    return value if value and value in links.values() else None


def saved_this_turn(state: Any) -> list[dict]:
    """The files saved to Media this turn (:data:`SAVED_KEY`), oldest first."""
    now = this_turn(state, SAVED_KEY) or {}
    return [f for f in now.get("files") or [] if isinstance(f, dict) and f.get("asset_id")]


def _shut(state: Any, *, connection_id: Optional[str] = None, everything: bool = False) -> None:
    now = this_turn(state, SHUT_KEY) or {"turn": turn_task(state), "ids": [], "all": False}
    ids = list(now.get("ids") or [])
    if connection_id and connection_id not in ids:
        ids.append(connection_id)
    state[SHUT_KEY] = {"turn": now["turn"], "ids": ids, "all": bool(now.get("all") or everything)}


#: The model-facing declaration of a connector tool is compacted (the cost of a turn: 40 Notion tools as the
#: server wrote them were ~58k prompt tokens a model call). The approved snapshot, its hash and what the broker
#: runs stay as the server gave them: this is only what the model reads. 6,000: a video maker's whole structure
#: fits (HeyGen's create_video_from_avatar, ~5.8k; at 2,000 it was its parameter names alone and the calls were
#: refused); its 36 tools read ~48k chars, cached across turns.
DESCRIPTION_CHARS = 220
PARAM_DESCRIPTION_CHARS = 100
SCHEMA_CHARS = 6_000
#: Schema keys the model needs no word of to call a tool right.
_NOISE = frozenset({"title", "default", "examples", "example", "$schema", "$id", "$comment", "additionalProperties",
                    "readOnly", "writeOnly", "deprecated", "markdownDescription", "unevaluatedProperties"})
_NAMED = ("properties", "$defs", "definitions", "patternProperties")
_NESTED = ("items", "anyOf", "oneOf", "allOf", "not", "prefixItems", "additionalItems", "contains")
_SENTENCE_END = (". ", "! ", "? ", "; ")


def head(text: Any, limit: int) -> str:
    """``text`` on one line, at most ``limit`` chars: cut at its last sentence end past half the limit, else at a
    word, marked with an ellipsis (decoded text: no escape is ever split)."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(mark) for mark in _SENTENCE_END)
    if end >= limit // 2:
        return cut[:end + 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > limit // 2 else cut[:limit - 1]).rstrip(" ,;:-") + "…"


def _stub(node: dict) -> dict:
    """A node past the depth kept: its type (or its variants' one type), its enum or const and the names an object
    requires, nothing nested."""
    kind = node.get("type")
    if kind is None:
        kinds = {v.get("type") for key in ("anyOf", "oneOf") for v in node.get(key) or [] if isinstance(v, dict)}
        kind = kinds.pop() if len(kinds) == 1 and None not in kinds else None
    out: dict = {"type": kind} if isinstance(kind, (str, list)) else {}
    if isinstance(node.get("enum"), list):
        out["enum"] = node["enum"]
    if "const" in node:  # a variant's discriminator (`"type": "avatar"`): the call is refused without it
        out["const"] = node["const"]
    if isinstance(node.get("required"), list) and node["required"]:
        out["required"] = node["required"]
    return out


def _not_null(node: dict) -> dict:
    """``node`` with its ``null`` variant left out: an optional field the model simply omits (pydantic writes every
    ``Optional[X]`` as ``anyOf: [X, null]``, which doubles a schema and hides X's type from :func:`_stub`). One
    variant left takes the node's place, the node's own words kept."""
    for key in ("anyOf", "oneOf"):
        variants = node.get(key)
        if not isinstance(variants, list):
            continue
        kept = [v for v in variants if not (isinstance(v, dict) and v.get("type") == "null" and len(v) == 1)]
        if len(kept) == len(variants) or not kept:
            continue
        rest = {k: v for k, v in node.items() if k != key}
        if len(kept) > 1:
            return {**rest, key: kept}
        only = kept[0] if isinstance(kept[0], dict) else {}
        return {**only, **{k: v for k, v in rest.items() if k not in only or k == "description"}}
    return node


def _compact(node: Any, depth: int, keep: int) -> Any:
    if isinstance(node, list):
        return [_compact(v, depth, keep) for v in node]
    if not isinstance(node, dict):
        return node
    node = _not_null(node)
    if depth > keep:
        return _stub(node)
    out: dict = {}
    for key, value in node.items():
        if key in _NOISE:
            continue
        if key == "description":
            if depth == 1 and isinstance(value, str) and value.strip():  # a parameter's own line
                out[key] = head(value, PARAM_DESCRIPTION_CHARS)
        elif key in _NAMED and isinstance(value, dict):
            out[key] = {name: _compact(sub, depth + 1, keep) for name, sub in value.items()}
        elif key in _NESTED:  # an array's items, a variant: the same level as their parameter
            out[key] = _compact(value, depth, keep)
        else:
            out[key] = value
    return out


def _schema(raw: Any) -> dict:
    """The server's input schema as the model reads it: an object; titles, defaults, examples and the like
    left out; a parameter's description cut to a line and deeper ones dropped; then, while it is over
    :data:`SCHEMA_CHARS`, the deepest levels kept as their type alone. Names, types, ``required``, enums and
    ``$ref``s of what is kept stay as they are. Deterministic: the same snapshot gives the same declaration
    every turn (the provider's prompt cache)."""
    if not isinstance(raw, dict):
        return {"type": "object", "properties": {}}
    for keep in (8, 6, 5, 4, 3, 2, 1):
        schema = _compact(raw, 0, keep)
        if len(json.dumps(schema, ensure_ascii=False, separators=(",", ":"))) <= SCHEMA_CHARS:
            break
    else:
        schema = _flat(raw)
    schema.setdefault("type", "object")
    return schema


def _flat(raw: dict) -> dict:
    """The last step: its parameters alone — each one's type, enum and line, an array's item type — no shared
    definitions (the server answers a call that misses one with its own error)."""
    params = {}
    for name, prop in (raw.get("properties") or {}).items():
        prop = _not_null(prop) if isinstance(prop, dict) else {}
        entry = _stub(prop)
        if isinstance(prop.get("items"), dict):
            entry["items"] = _stub(_not_null(prop["items"]))
        if isinstance(prop.get("description"), str) and prop["description"].strip():
            entry["description"] = head(prop["description"], PARAM_DESCRIPTION_CHARS)
        params[name] = entry
    out: dict = {"type": "object", "properties": params}
    if isinstance(raw.get("required"), list):
        out["required"] = raw["required"]
    return out


class ConnectorTool(BaseTool):
    """One approved tool of one connection, as the model sees and calls it."""

    def __init__(self, connection: tc.Connection, tool: dict) -> None:
        super().__init__(
            name=naming.model_tool_name(connection.provider_slug, connection.id, tool["name"]),
            description=f"[{connection.name}] {head(tool.get('description'), DESCRIPTION_CHARS)}".strip(),
        )
        self.connection_id = connection.id
        self.connector = connection.name
        self.provider_slug = connection.provider_slug
        self.server_tool = tool["name"]
        self.schema = _schema(tool.get("input_schema"))
        self.destructive = (tool.get("annotations") or {}).get("destructiveHint") is True

    def _get_declaration(self) -> types.FunctionDeclaration:
        return types.FunctionDeclaration(name=self.name, description=self.description,
                                         parameters_json_schema=self.schema)

    async def run_async(self, *, args: dict[str, Any], tool_context: ToolContext) -> Any:
        return await call(self, dict(args or {}), tool_context)


def approval_card(tool: ConnectorTool, pending: dict, args: dict) -> dict:
    """The reply's ``connector_approval`` card (``schemas.session.ActionCard``) for a pending call."""
    destructive = bool(pending.get("destructive", tool.destructive))
    return {
        "kind": "connector_approval", "offer_id": str(pending.get("id") or ""),
        "expires_at": pending.get("expires_at"), "connection_ids": [tool.connection_id],
        "connector": {
            "connection_id": tool.connection_id, "connector": pending.get("connector") or tool.connector,
            "provider_slug": tool.provider_slug, "tool": pending.get("tool") or tool.server_tool,
            "args": pending.get("args") if isinstance(pending.get("args"), dict) else args,
            "destructive": destructive, "can_always": not destructive, "status": "pending",
        },
    }


def model_answer(state: Any, tool: ConnectorTool, args: dict, answer: dict) -> dict:
    """The broker's outcome as the model reads it (module docstring); writes this turn's marks in ``state``."""
    from app.agents.graph.schedule_cards import log_cards

    outcome, code = answer.get("outcome"), answer.get("code")
    if outcome == "ok":
        from app.agents.shared.outside_text import CONNECTOR_CHAT_KEY

        state[TAINT_KEY] = {"turn": turn_task(state)}
        state[CONNECTOR_CHAT_KEY] = True  # its text stays in the chat: Postory's outward changes wait (click_gate)
        keep_saved(state, answer.get("saved_files"))
        keep_links(state, answer.get("call_id"), answer.get("links"))
        log_cards(state, saved_cards(answer.get("saved_files")))
        out = {"status": "ok", "result": answer.get("result") or ""}
        if numbers := library_audio.said(answer.get("saved_files")):
            out["audio"] = numbers
        if answer.get("truncated"):
            out["truncated"] = True
        if answer.get("is_error"):
            out["is_error"] = True
        if answer.get("widget"):
            out["card"] = WIDGET_LINE
        return out
    if outcome == "needs_approval" and isinstance(answer.get("pending"), dict) and answer["pending"].get("id"):
        log_cards(state, [approval_card(tool, answer["pending"], args)])
        state[ASKED_KEY] = {"turn": turn_task(state)}
        logger.info("[TOOL:connector] %s needs approval (pending %s)", tool.name, answer["pending"]["id"])
        return {"status": "needs_approval", "message": APPROVAL_LINE}
    if outcome == broker_client.UNAVAILABLE:
        _shut(state, everything=True)
        logger.warning("[TOOL:connector] broker unavailable: no connector tools this turn")
        return {"status": "error", "error": "unavailable", "message": UNAVAILABLE_LINE}
    if code in _SHUT_CODES:
        _shut(state, connection_id=tool.connection_id)
    message = answer.get("message") or "This connector call failed."
    out = {"status": "error", "error": code or outcome or "error", "message": message}
    if code in _SETTINGS_CODES:
        out["message"] = f"{message} Tell the user; they fix it in Settings → Connectors."
        out["settings_url"] = settings_url()
    logger.info("[TOOL:connector] %s refused: %s", tool.name, code or outcome)
    return out


async def call(tool: ConnectorTool, args: dict, tool_context: ToolContext) -> dict:
    """One model call of a connector tool, through the broker (module docstring)."""
    from app.agents.shared.outside_text import chat_took_in

    state = tool_context.state
    turn = turn_task(state)
    if not turn:
        return {"status": "error", "error": "unavailable", "message": UNAVAILABLE_LINE}
    call_id, model_call = uuid.uuid4(), getattr(tool_context, "function_call_id", None)
    if model_call:  # the chip of this call finds its approval by it (tc.CALL_IDS_KEY)
        kept = state.get(CALL_IDS_KEY) if isinstance(state.get(CALL_IDS_KEY), dict) else {}
        state[CALL_IDS_KEY] = dict(list({**kept, model_call: str(call_id)}.items())[-MAX_CALL_IDS:])
    answer = await broker_client.broker_call(
        user_id=tool_context.user_id, session_id=tool_context.session.id, turn_id=turn,
        connection_id=tool.connection_id, tool=tool.name, args=args, call_id=call_id,
        # Outside text in this turn or in the chat's history (a page, a reply; a connector's answer this turn, an
        # earlier read's from the broker's own log): a write asks.
        turn_tainted=chat_took_in(state, getattr(tool_context, "invocation_id", None), connectors=False),
    )
    await library_audio.number(state, tool_context.user_id, tool_context.session.id, answer.get("saved_files"))
    out = model_answer(state, tool, args, answer)
    pending = answer.get("pending") if isinstance(answer.get("pending"), dict) else {}
    if model_call and out.get("status") == "needs_approval" and pending.get("id"):
        tc.keep_approval(state, str(pending["id"]), call=model_call)
    return out


def picked_names(state: Any) -> dict[str, list[str]]:
    """The tools the model asked for by name, per connection (``tool_connectors.PICKED_KEY``)."""
    value = state.get(tc.PICKED_KEY) if state is not None else None
    return {str(k): [str(n) for n in v] for k, v in value.items() if isinstance(v, list)} if isinstance(value, dict) else {}


def offered_tools(rows: list[tc.Connection], active: list[str], *, skip: set[str] = frozenset(),
                  picked: Optional[dict[str, list[str]]] = None) -> list[ConnectorTool]:
    """The connector tools a turn offers, at most :data:`MAX_TURN_TOOLS`: of the loaded, usable connections'
    approved tools, first the ``picked`` ones, then the rest in the order the chat loaded them then each
    snapshot's."""
    by_id = {row.id: row for row in rows}
    first: list[tuple[tc.Connection, dict]] = []
    rest: list[tuple[tc.Connection, dict]] = []
    for cid in active:
        row = by_id.get(cid)
        if row is None or not row.usable or cid in skip:
            continue
        mine = {tool["name"]: tool for tool in row.offered}
        wanted = [n for n in (picked or {}).get(cid, []) if n in mine]
        first += [(row, mine[n]) for n in wanted]
        rest += [(row, tool) for name, tool in mine.items() if name not in wanted]
    out: list[ConnectorTool] = []
    seen: set[str] = set()
    for row, tool in first + rest:
        if len(out) >= MAX_TURN_TOOLS:
            break
        made = ConnectorTool(row, tool)
        if made.name not in seen:
            seen.add(made.name)
            out.append(made)
    return out


def offers_none(state: Any) -> bool:
    """A turn that offers no connector tool whatever is loaded (module docstring)."""
    from app.agents.graph.pipeline.carousel import mcp_run

    shut = this_turn(state, SHUT_KEY) or {}
    return mcp_run(state) or this_turn(state, ASKED_KEY) is not None or bool(shut.get("all")) or not turn_task(state)


class ToolConnectorsToolset(BaseToolset):
    """The connector tools of this turn (module docstring)."""

    def __init__(self) -> None:
        super().__init__(disable_invocation_cache=True)

    async def get_tools(self, readonly_context: Any = None) -> list[BaseTool]:
        global _warned_no_secret

        if readonly_context is None:
            return []
        state = readonly_context.state
        active = tc.stored_ids(state)
        if not active or offers_none(state):
            return []
        if not broker_client.available():
            if not _warned_no_secret:
                _warned_no_secret = True
                logger.warning("[TOOL:connector] no TOOL_BROKER_SECRET in this role: connectors offer no tools")
            return []
        try:
            rows = await asyncio.to_thread(tc.load_now, readonly_context.user_id, tools=True)
        except Exception:  # noqa: BLE001 — the turn goes on without them
            logger.warning("[TOOL:connector] connections not read: no connector tools this call", exc_info=True)
            return []
        skip = set((this_turn(state, SHUT_KEY) or {}).get("ids") or [])
        return offered_tools(rows, active, skip=skip, picked=picked_names(state))


def _short(row: tc.Connection, tool: str) -> str:
    """A tool's name without its connection's prefix: how ``more_tools`` lists it."""
    return naming.model_tool_name(row.provider_slug, row.id, tool).split(naming.SEPARATOR, 1)[1]


def _named(row: tc.Connection, wanted: list[str]) -> tuple[list[str], list[str]]:
    """The server's names of ``row``'s offered tools among ``wanted`` (as listed, as declared or the server's),
    and the ones it has none of."""
    by: dict[str, str] = {}
    for tool in row.offered:
        name = tool["name"]
        for key in (name, _short(row, name), naming.model_tool_name(row.provider_slug, row.id, name)):
            by.setdefault(key.casefold(), name)
    found = [by[w.strip().casefold()] for w in wanted if w.strip().casefold() in by]
    return list(dict.fromkeys(found)), [w for w in wanted if w.strip().casefold() not in by]


async def use_connector(tool_context: ToolContext, connection: str, tools: Optional[list[str]] = None) -> dict[str, Any]:
    """Load one of the user's connected tools (## Connectors) in this chat: its tools are yours from your next
    step and stay loaded. Call it first when a request needs one not loaded yet. Not all of a big one's tools fit
    at once: the answer lists the rest in `more_tools`; call again with `tools` for the ones you need.

    Args:
      connection: its @slug or its name as listed.
      tools: names from `more_tools` to make yours, in place of others.
    """
    from app.agents.graph.pipeline.carousel import mcp_run

    state = tool_context.state
    entries = tc.turn_connectors(state)
    wanted = " ".join((connection or "").split()).lstrip("@").casefold()
    entry = next((e for e in entries if wanted and wanted in (str(e.get("slug")).casefold(),
                                                              " ".join(str(e.get("name")).split()).casefold())), None)
    if mcp_run(state) or not turn_task(state):
        return {"success": False, "error": "not_here", "message": "Connectors can't be used in this chat."}
    if entry is None:
        return {"success": False, "error": "unknown_connector",
                "message": "The user has no connected tool by that name; they connect one in Settings → Connectors.",
                "connected": [f"@{e['slug']}" for e in entries] or "none", "settings_url": settings_url()}
    name = entry.get("name")
    if not entry.get("enabled"):
        return {"success": False, "error": "connector_disabled", "settings_url": settings_url(),
                "message": f"{name} is turned off in Settings → Connectors."}
    if entry.get("status") != tc.CONNECTED:
        word = {"reconnect": "needs to be reconnected", "review": "has changed tools the user must review"}.get(
            str(entry.get("status")), "is not working right now")
        return {"success": False, "error": f"connector_{entry.get('status')}", "settings_url": settings_url(),
                "message": f"{name} {word} in Settings → Connectors."}
    loaded = tc.stored_ids(state)
    rows = await asyncio.to_thread(tc.load_now, tool_context.user_id, tools=True)
    now = loaded if entry["id"] in loaded else tc.loaded_with(rows, loaded, [entry["id"]])
    row = next((r for r in rows if r.id == entry["id"] and r.usable), None)
    if row is None or entry["id"] not in now:  # turned off or disconnected since this turn began
        return {"success": False, "error": "connector_unavailable", "settings_url": settings_url(),
                "message": f"{name} is not available now; the user checks it in Settings → Connectors."}
    state[tc.ACTIVE_KEY] = now
    state[tc.CONNECTORS_KEY] = [{**e, "loaded": e.get("id") in now} for e in entries]
    picked = picked_names(state)
    found, unknown = _named(row, tools or [])
    if found:
        kept = [n for n in picked.get(row.id, []) if n not in found]
        picked[row.id] = (found + kept)[:MAX_TURN_TOOLS]
        state[tc.PICKED_KEY] = picked
    mine = {t.server_tool for t in offered_tools(rows, now, picked=picked) if t.connection_id == row.id}
    count = len(row.offered)
    out: dict[str, Any] = {"success": True, "connector": name, "tools": len(mine)}
    if entry["id"] in loaded:
        out["already_loaded"] = True
    if len(mine) < count:
        out["more_tools"] = [_short(row, t["name"]) for t in row.offered if t["name"] not in mine]
        out["note"] = (f"{len(mine)} of its {count} tools are yours now. For one in more_tools, call use_connector "
                       "again with `tools` naming it.")
    if unknown:
        out["unknown_tools"] = unknown
    left = [e.get("name") for e in entries if e.get("id") in loaded and e.get("id") not in now]
    if left:
        out["unloaded"] = left  # to make room; use_connector loads one again
    logger.info("[TOOL:use_connector] %s loaded in this chat (%d of %d tools, %d asked for, %d unloaded)",
                entry["id"], len(mine), count, len(found), len(left))
    return out


__all__ = ["ASKED_KEY", "CALL_IDS_KEY", "ConnectorTool", "MAX_TURN_TOOLS", "SAVED_KEY", "SHUT_KEY", "TAINT_KEY",
           "ToolConnectorsToolset", "approval_card", "call", "connector_link", "keep_links", "keep_saved", "model_answer",
           "offered_tools", "picked_names", "saved_cards", "saved_this_turn", "settings_url", "turn_task", "use_connector"]
