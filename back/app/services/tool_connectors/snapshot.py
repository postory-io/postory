"""The approved tool snapshot: what the model may see of a connection, and when it changed.

A server's tool is reduced to the four fields that steer a model — name,
description, input schema, annotations — and hashed over a canonical JSON form
(sorted keys, no whitespace), so the same tool always hashes the same. The
approved list (``tool_connections.tools_snapshot``) carries each tool's hash and
policy; the broker re-lists and compares hashes before every call, and a
re-list that differs is kept as ``pending_snapshot`` for the user's review
(tool poisoning and rug-pull, ``mcp-connectors.md`` security model 2).

Policies: ``always`` (call without asking), ``ask`` (an approval card),
``off`` (never offered). A tool without ``readOnlyHint: true`` defaults to
``ask``; one with ``destructiveHint: true`` is ``ask`` and can only be turned
``off``, never ``always``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
from typing import Any, Iterable

from app.services.tool_connectors import catalog
from app.services.tool_connectors.errors import POLICY_LOCKED, UNKNOWN_TOOL, ToolConnectorError
from app.services.tool_connectors.mcp_client import clean

ALWAYS = "always"
ASK = "ask"
OFF = "off"
POLICIES = (ALWAYS, ASK, OFF)

#: A description longer than this is cut before it is stored or shown.
MAX_DESCRIPTION_CHARS = 4000


def normalize(raw: dict) -> dict:
    """The four fields of a server's tool that we keep, in a stable shape."""
    description = raw.get("description")
    schema = raw.get("inputSchema")
    annotations = raw.get("annotations")
    return {
        "name": str(raw.get("name") or "")[:128],
        "description": description[:MAX_DESCRIPTION_CHARS] if isinstance(description, str) else "",
        "input_schema": schema if isinstance(schema, dict) else {"type": "object"},
        "annotations": annotations if isinstance(annotations, dict) else {},
    }


def tool_hash(tool: dict) -> str:
    """S over the canonical JSON of a normalized tool's four fields."""
    canonical = json.dumps(
        {k: tool.get(k) for k in ("name", "description", "input_schema", "annotations")},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def is_read_only(tool: dict) -> bool:
    return (tool.get("annotations") or {}).get("readOnlyHint") is True


def is_destructive(tool: dict) -> bool:
    return (tool.get("annotations") or {}).get("destructiveHint") is True


def default_policy(tool: dict) -> str:
    if is_destructive(tool) or not is_read_only(tool):
        return ASK
    return ALWAYS


def live(raw_tools: Iterable[dict]) -> list[dict]:
    """A server's ``tools/list`` as normalized, hashed entries (no policy), one per name."""
    seen: set[str] = set()
    out: list[dict] = []
    for raw in raw_tools:
        tool = normalize(raw)
        if not tool["name"] or tool["name"] in seen:
            continue
        seen.add(tool["name"])
        out.append({**tool, "hash": tool_hash(tool)})
    return out


#: Strictest first: a changed tool never ends up looser than the user left it.
_STRICTNESS = {OFF: 0, ASK: 1, ALWAYS: 2}


def approved(live_tools: list[dict], previous: list[dict] | None = None, off: Iterable[str] = ()) -> list[dict]:
    """The approved snapshot of ``live_tools``: an unchanged tool keeps the user's
    policy; a new one gets its default (``off`` when its name matches an ``off`` glob,
    the catalog's ``off_by_default``); a changed one gets the stricter of the
    user's policy and its default (an ``off`` stays off, an ``always`` drops to
    ``ask`` when the change made it a write)."""
    kept = {t["name"]: t for t in (previous or [])}
    off = tuple(off)
    out = []
    for tool in live_tools:
        before = kept.get(tool["name"])
        default = OFF if any(fnmatch.fnmatchcase(tool["name"], glob) for glob in off) else default_policy(tool)
        if before is None or before.get("policy") not in _STRICTNESS:
            policy = default
        elif before.get("hash") == tool["hash"]:
            policy = before["policy"]
        else:
            policy = min(before["policy"], default, key=_STRICTNESS.__getitem__)
        out.append({**tool, "policy": policy})
    return out


def diff(approved_tools: list[dict], live_tools: list[dict]) -> dict[str, list[str]]:
    """Names added, removed and changed (hash differs) from approved to live."""
    a = {t["name"]: t.get("hash") for t in approved_tools}
    b = {t["name"]: t.get("hash") for t in live_tools}
    return {
        "added": sorted(set(b) - set(a)),
        "removed": sorted(set(a) - set(b)),
        "changed": sorted(n for n in set(a) & set(b) if a[n] != b[n]),
    }


def differs(change: dict[str, list[str]]) -> bool:
    return any(change.values())


def take_update(row: Any, live_tools: list[dict]) -> bool:
    """Our own service's changed tools (``catalog.own_service``) become ``row``'s approved list as they come, each
    policy kept or stricter (:func:`approved`); False for any other server, whose change the user reviews."""
    entry = catalog.entry(row.provider_slug)
    if entry is None or not entry.own_service or row.server_url != entry.server_url:
        return False
    row.tools_snapshot = approved(live_tools, row.tools_snapshot, entry.off_by_default)
    row.pending_snapshot = None
    if row.status == "review":
        row.status = "connected"
    return True


def set_policies(tools: list[dict], policies: dict[str, str]) -> list[dict]:
    """A copy of ``tools`` with the named tools' policies changed. Refuses a name
    not in the snapshot and ``always`` on a destructive tool."""
    by_name = {t["name"]: t for t in tools}
    for name, policy in policies.items():
        tool = by_name.get(name)
        if tool is None:
            raise ToolConnectorError(UNKNOWN_TOOL, "This connection has no tool by that name.", tool=name[:128])
        if policy == ALWAYS and is_destructive(tool):
            raise ToolConnectorError(
                POLICY_LOCKED, "This tool can delete or overwrite data, so it always asks first.", tool=name,
            )
    return [{**t, "policy": policies.get(t["name"], t["policy"])} for t in tools]


def public(tool: dict) -> dict[str, Any]:
    """A snapshot entry as the web lists it (no schema: a list stays small)."""
    return {
        "name": clean(tool["name"]),
        "description": clean(tool.get("description") or ""),
        "read_only": is_read_only(tool),
        "destructive": is_destructive(tool),
        "policy": tool.get("policy"),
        "hash": tool.get("hash"),
    }


#: Each of a tool's schema and annotations is shown as JSON text of at most this many bytes.
DETAIL_JSON_BYTES = 8 * 1024


def _json_text(value: Any) -> tuple[str, bool]:
    """``value`` as indented, key-sorted JSON text cut to :data:`DETAIL_JSON_BYTES`, and whether it was cut."""
    text = json.dumps(clean(value), indent=2, sort_keys=True, ensure_ascii=False, default=str)
    raw = text.encode("utf-8")
    if len(raw) <= DETAIL_JSON_BYTES:
        return text, False
    return raw[:DETAIL_JSON_BYTES].decode("utf-8", errors="ignore"), True


def detail(tool: dict) -> dict[str, Any]:
    """A snapshot entry with its input schema and annotations, as review shows it."""
    schema, schema_cut = _json_text(tool.get("input_schema") or {})
    annotations, annotations_cut = _json_text(tool.get("annotations") or {})
    return {
        **public(tool),
        "input_schema_json": schema, "input_schema_truncated": schema_cut,
        "annotations_json": annotations, "annotations_truncated": annotations_cut,
    }


_FIELDS = ("description", "input_schema", "annotations")


def changes(approved_tools: list[dict], live_tools: list[dict]) -> list[dict[str, Any]]:
    """For each tool whose hash changed, the fields that changed, old and new
    (the description as text, schema and annotations as capped JSON text)."""
    before = {t["name"]: t for t in approved_tools}
    out = []
    for tool in live_tools:
        old = before.get(tool["name"])
        if old is None or old.get("hash") == tool.get("hash"):
            continue
        fields = []
        for field in _FIELDS:
            if old.get(field) == tool.get(field):
                continue
            if field == "description":
                a, a_cut, b, b_cut = clean(old.get(field) or ""), False, clean(tool.get(field) or ""), False
            else:
                (a, a_cut), (b, b_cut) = _json_text(old.get(field) or {}), _json_text(tool.get(field) or {})
            fields.append({"field": field, "old": a, "new": b, "old_truncated": a_cut, "new_truncated": b_cut})
        out.append({"name": clean(tool["name"]), "fields": fields})
    return out
