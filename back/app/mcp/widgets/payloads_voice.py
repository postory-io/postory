"""The voice card's payload (``voice``): a hero's new voice, from the words the user agrees to, to its samples played
in the chat (``generate_voice``). Its ``mode``:

* ``quote`` — the voice in words, what the sample says, the service whose credits it spends, and ``start``: the
  one-time confirmation the card's own button spends on the user's click (``_bridge.js`` ``confirm``);
* ``connect`` — no service is ready: each one's state and its Settings → Connectors link;
* ``made`` — the samples: their sound, length and library id (told to the model, ``tellModel``).

The allowlist rule of ``payloads.py``: only what the card draws. A sound's URL is kept only on an origin the card's CSP
allows (``payloads_media._image_src``); a link only to our own settings page.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from app.mcp.widgets import payloads_media as media
from app.mcp.widgets.payload_common import PAYLOAD_VERSION, _compact, _int, _num, _str, _uuid

TOOL = "generate_voice"
#: Every key a voice payload and its parts may carry — the tests read these.
VOICE_KEYS = ("v", "widget", "mode", "service", "description", "text", "samples", "expected_seconds", "start",
              "services", "voices", "replayed")
START_KEYS = ("tool", "token", "expires_at")
SERVICE_KEYS = ("name", "state", "link")
SAMPLE_KEYS = ("asset_id", "src", "duration_seconds", "fits")


def _service(row: Any) -> Optional[dict]:
    from app.mcp.tool_connector_ops import settings_url

    if not isinstance(row, dict) or not _str(row.get("name")):
        return None
    link = row.get("connect_url")
    ours = isinstance(link, str) and link.startswith(settings_url())
    return _compact({"name": _str(row["name"], 40), "state": _str(row.get("state"), 20), "link": link if ours else None})


def _sample(row: Any) -> Optional[dict]:
    if not isinstance(row, dict) or not _uuid(row.get("asset_id")):
        return None
    return _compact({"asset_id": _uuid(row["asset_id"]), "src": media._image_src(row.get("url")),
                     "duration_seconds": _num(row.get("duration_seconds"), 1),
                     "fits": False if row.get("fits") is False else None})


def voice_payload(tool: str, body: dict, arguments: Optional[dict]) -> Optional[dict]:
    base = {"v": PAYLOAD_VERSION, "widget": "voice", "service": _str(body.get("service_name"), 40)}
    if body.get("status") == "connect_needed":
        services = [s for s in (_service(r) for r in body.get("services") or ()) if s]
        return _compact({**base, "mode": "connect", "services": services})
    if body.get("status") == "quote":
        seconds, token = _int(body.get("expires_in")) or 0, body.get("confirmation_token")
        expires = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
        return _compact({
            **base, "mode": "quote", "description": _str(body.get("description"), 1000),
            "text": _str(body.get("text"), 300), "samples": _int(body.get("samples")),
            "expected_seconds": _int(body.get("takes_seconds")),
            "start": {"tool": TOOL, "token": token, "expires_at": expires} if isinstance(token, str) else None,
        })
    voices = [v for v in (_sample(r) for r in body.get("voices") or ()) if v]
    if not voices:
        return None
    return _compact({**base, "mode": "made", "voices": voices,
                     "replayed": True if body.get("replayed") is True else None})


BUILDERS: dict[str, Callable[[str, dict, Optional[dict]], Optional[dict]]] = {TOOL: voice_payload}

__all__ = ["BUILDERS", "SAMPLE_KEYS", "SERVICE_KEYS", "START_KEYS", "VOICE_KEYS", "voice_payload"]
