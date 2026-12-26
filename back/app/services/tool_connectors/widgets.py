"""The card a connector of our own draws in the chat, the one it draws in Claude and ChatGPT (MCP Apps, `io.modelcontextprotocol/ui`).

A tool names its card by a `ui://` resource (`_meta.ui.resourceUri`): one HTML document that shows what an answer carries apart from the
model's text, under the catalog's ``widget_key`` of the result's ``_meta``. Only a catalog entry with that key has one, and only our own
service gets it: another's server never puts a document in the chat.

* :func:`keep` — in a call, with its credential at hand: the document read once per address and kept in Redis, one a service (a new
  release's replaces it, and any of them draws the older answers); what this answer's card draws, kept in the call's own row by the
  broker (``result_json.widget``, swept with it).
* :func:`document` — the document a page frames: its own content policy written into it from the origins the resource names. The front
  frames it with scripts alone allowed (``ConnectorWidget.tsx``), so it holds no origin, cookie or token of ours.
"""

from __future__ import annotations

import html
import json
import logging
import re
from typing import Any

from app.services.tool_connectors import catalog, mcp_client
from app.services.tool_connectors.mcp_client import ServerAuth

logger = logging.getLogger(__name__)

#: What one card may hold; a larger answer shows its chip alone. The service itself keeps a whole answer under 900 KB.
DATA_LIMIT_BYTES = 700 * 1024
HTML_LIMIT_CHARS = 512 * 1024
MIME = "text/html;profile=mcp-app"
#: As long as a call's row is kept, from the service's last call by anyone.
KEEP_S = 30 * 24 * 3600
READ_DEADLINE_S = 15.0
_ORIGIN = re.compile(r"https://(\*\.)?[a-z0-9.\-]+(:\d{1,5})?", re.IGNORECASE)
_HEAD = re.compile(r"<head[^>]*>", re.IGNORECASE)


def data(slug: str, server_url: str, result: dict) -> dict | None:
    """What this answer's card draws, as the card reads it (the result's ``_meta``); None for an answer with none."""
    entry = catalog.entry(slug)
    meta = result.get("_meta")
    if entry is None or not entry.widget_key or entry.server_url != server_url or not isinstance(meta, dict) \
            or not isinstance(meta.get(entry.widget_key), dict):
        return None
    drawn = {entry.widget_key: meta[entry.widget_key]}
    if len(json.dumps(drawn, ensure_ascii=False).encode("utf-8", errors="replace")) > DATA_LIMIT_BYTES:
        logger.warning("Connector card left out, its answer is too large: %s", slug)
        return None
    return drawn


def _address(raw_tools: list[dict], tool: str) -> str | None:
    """The card of ``tool``, else the service's (the answer of a long call comes by another tool, which names none)."""
    found = {}
    for raw in raw_tools:
        meta = raw.get("_meta") if isinstance(raw.get("_meta"), dict) else {}
        ui = meta.get("ui") if isinstance(meta.get("ui"), dict) else {}
        if isinstance(ui.get("resourceUri"), str) and ui["resourceUri"].startswith("ui://"):
            found[raw.get("name")] = ui["resourceUri"]
    return found.get(tool) or next(iter(found.values()), None)


def _key(slug: str) -> str:
    return f"connector-widget:{slug}"


def _stored(slug: str) -> dict | None:
    from app.services.task_redis import get_redis

    held = get_redis().get(_key(slug))
    return json.loads(held) if held else None


def _store(slug: str, held: dict) -> None:
    from app.services.task_redis import get_redis

    get_redis().set(_key(slug), json.dumps(held), ex=KEEP_S)


async def keep(slug: str, server_url: str, auth: ServerAuth, raw_tools: list[dict], tool: str, result: dict) -> dict | None:
    """:func:`data` of ``result`` with its document at hand, else None: the answer is the user's either way, so nothing raises."""
    from app.services.loop_safe_locks import run_off_loop

    drawn = data(slug, server_url, result)
    uri = _address(raw_tools, tool) if drawn else None
    if not uri:
        return None
    try:
        held = await run_off_loop(_stored, slug)
        if held is None or held.get("uri") != uri:
            held = _read(uri, await mcp_client.read_resource(server_url, auth, uri, deadline_s=READ_DEADLINE_S))
        await run_off_loop(_store, slug, held)
    except Exception:
        logger.exception("Connector card not read: %s", slug)
        return None
    return drawn


def _read(uri: str, contents: list[dict]) -> dict:
    page = next((c for c in contents if c.get("mimeType") == MIME and isinstance(c.get("text"), str)), None)
    if page is None or len(page["text"]) > HTML_LIMIT_CHARS or not _HEAD.search(page["text"]):
        raise ValueError("the resource is no card")
    meta = page.get("_meta") if isinstance(page.get("_meta"), dict) else {}
    ui = meta.get("ui") if isinstance(meta.get("ui"), dict) else {}
    csp = ui.get("csp") if isinstance(ui.get("csp"), dict) else {}
    hosts = csp.get("resourceDomains") if isinstance(csp.get("resourceDomains"), list) else []
    return {"uri": uri, "html": page["text"], "hosts": [h for h in hosts if isinstance(h, str) and _ORIGIN.fullmatch(h)]}


def document(slug: str) -> str | None:
    """The service's card with its content policy in it; None when none is kept."""
    held = _stored(slug)
    if held is None:
        return None
    hosts = " ".join(held["hosts"])
    policy = (f"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob: {hosts}; "
              f"media-src data: blob: {hosts}; font-src data: {hosts}; base-uri 'none'; form-action 'none'")
    tag = f'<meta http-equiv="Content-Security-Policy" content="{html.escape(policy, quote=True)}">'
    return _HEAD.sub(lambda m: m.group(0) + tag, held["html"], count=1)


def view(row: Any) -> dict | None:
    """``{html, data}`` of a call's row for the page that frames it; None for a call with no card, or none kept any more."""
    stored = row.result_json if row is not None and isinstance(row.result_json, dict) else {}
    slug = stored.get("widget_of")
    if not isinstance(stored.get("widget"), dict) or not isinstance(slug, str):
        return None
    page = document(slug)
    return {"html": page, "data": stored["widget"]} if page else None
