"""What ``generate_voice`` DOES — a voice for a hero, made by the user's own connected ElevenLabs or MiniMax
``POST /api/v1/voices(/quote)`` is the same tool.

Postory makes no voice itself, and a connector's tools are not callable through MCP or the API.
This is one operation of ours over two of them (:data:`SERVICES`): its caller sends how
the voice sounds and the sample's words, never a tool's name or arguments. Two calls, as every paid making:

* :func:`quote` finds the connection that can make it now. None: ``connect_needed`` with each service's state and the
  Settings → Connectors link that fixes it; nothing to confirm. One: the words, the service whose credits it spends,
  and a chat-approved confirmation (kind :data:`KIND`) bound to the user, the grant, the connection, its tool and the
  words;
* :func:`make` spends it: the broker's one confirmed call (``broker.call_confirmed``), its samples saved to the user's
  Media. The call's id comes from the token and the grant, so a repeat answers what the first made, long after the
  token is gone, and never spends the service's credits twice.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Literal, Optional
from uuid import NAMESPACE_URL, UUID, uuid5

import anyio
import anyio.to_thread

from app.mcp import confirm_store
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.mcp.tool_connector_ops import settings_url
from app.models.element import VOICE_SAMPLE_MAX_SECONDS, VOICE_SAMPLE_MIN_SECONDS

logger = logging.getLogger(__name__)

#: The confirmation kind: spendable by ``generate_voice`` only.
KIND = "voice_sample"
NAMESPACE_VOICE = uuid5(NAMESPACE_URL, "https://postory.io/mcp/generate_voice")

DESCRIPTION_MIN, DESCRIPTION_MAX = 20, 1000
#: The sample's words: about 8-13 s of speech, inside what a Voice element keeps (``VOICE_SAMPLE_*``).
TEXT_MAX = 220
#: One service's call, start to its answer; then the previews' downloads (:data:`FETCH_S`).
CALL_S, FETCH_S = 60, 20
#: How long a repeat waits for the first one's answer.
WAIT_S, POLL_S = 75, 1.0

ServiceSlug = Literal["elevenlabs", "minimax"]


@dataclass(frozen=True)
class Service:
    """A connector that can make a voice: its tool, our fields as its arguments, and where its answer keeps the audio."""

    slug: str
    name: str
    tool: str
    arguments: Callable[[dict], dict]
    samples: int
    seconds: int
    #: The fewest characters its sample takes.
    text_min: int = 1
    #: ``(structuredContent) → links`` for one that answers links, not files.
    links: Optional[Callable[[dict], list]] = None


def _elevenlabs_links(answer: dict) -> list:
    previews = answer.get("previews")
    return [p.get("audio_url") for p in previews if isinstance(p, dict)] if isinstance(previews, list) else []


#: In the order they are taken when both are connected.
SERVICES: dict[str, Service] = {s.slug: s for s in (
    Service(
        slug="elevenlabs", name="ElevenLabs", tool="creative_design_voice", samples=3, seconds=20, text_min=100,
        arguments=lambda r: {"voice_description": r["description"], "text": r["text"], "language": r["language"]},
        links=_elevenlabs_links,
    ),
    Service(
        slug="minimax", name="MiniMax", tool="design_voice", samples=1, seconds=15,
        arguments=lambda r: {"prompt": r["description"], "preview_text": r["text"]},
    ),
)}

#: What stands between a connection and a voice, in words the user acts on.
FIXES = {
    "not_connected": "Not connected: the user adds it in Settings → Connectors.",
    "reconnect": "Its sign-in ended: the user reconnects it in Settings → Connectors.",
    "review": "Its tools changed: the user reviews them in Settings → Connectors.",
    "error": "It is not answering: the user opens it in Settings → Connectors.",
    "disabled": "Turned off: the user turns it on in Settings → Connectors.",
    "tool_off": "Its voice tool is off: the user allows it in Settings → Connectors.",
}
CONNECT_NOTE = (
    "Postory makes voices with the user's own ElevenLabs or MiniMax account, and none is ready. Give them the "
    "connect_url of the one they choose; once it is connected, call generate_voice again with the same words. An MP3 "
    f"or WAV of {VOICE_SAMPLE_MIN_SECONDS}-{VOICE_SAMPLE_MAX_SECONDS} s of a voice they may use works too. The other "
    "steps go on meanwhile."
)
QUOTE_NOTE = (
    "Show the user the voice and the sample's words, and say it spends their own {name} credits, none of Postory's. "
    "Call generate_voice with only the confirmation_token after an explicit yes."
)
MADE_NOTE = (
    "The user listens and picks one. Then save_element: category voice, that asset_id, a name, text = the voice in a "
    "few words, characters = the hero it belongs to. From then on it speaks in every video of that hero. The other "
    "samples stay in their media library. Next: the script, then a cheap draft."
)
TOO_LONG_NOTE = (
    f"A Voice element keeps {VOICE_SAMPLE_MIN_SECONDS}-{VOICE_SAMPLE_MAX_SECONDS} s: a sample marked fits false "
    "cannot be saved as one. Offer another with fewer words."
)


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def key_for(token: str, grant_id=None) -> UUID:
    """The broker call's id: the same token from the same grant is the same call."""
    return uuid5(NAMESPACE_VOICE, f"{token}|{grant_id or ''}")


# --------------------------------------------------------------------------- which service


def _state(conn, service: Service) -> str:
    """``ready``, or the key of :data:`FIXES` that says what it needs."""
    from app.services.tool_connectors import snapshot

    if conn is None:
        return "not_connected"
    if not conn.is_enabled:
        return "disabled"
    if conn.status != "connected":
        return conn.status if conn.status in FIXES else "error"
    tool = _tool(conn, service)
    if tool is None:
        return "review"
    return "tool_off" if tool.get("policy") == snapshot.OFF else "ready"


def _tool(conn, service: Service) -> Optional[dict]:
    return next((t for t in conn.tools_snapshot or [] if t.get("name") == service.tool), None)


def _connections(db, user_id) -> dict[str, Any]:
    """``{slug: the user's connection or None}``: only the catalog's own server counts, never a custom one."""
    from app.services.tool_connectors import catalog, service as connectors

    mine = {row.server_url: row for row in connectors.list_connections(db, user_id)}
    return {slug: mine.get(catalog.entry(slug).server_url) for slug in SERVICES}


def _refs(states: dict[str, str]) -> list[dict]:
    return [{"service": slug, "name": SERVICES[slug].name, "state": state,
             **({} if state == "ready" else {"fix": FIXES[state], "connect_url": settings_url(slug)})}
            for slug, state in states.items()]


# --------------------------------------------------------------------------- the two calls


def _clean(request: dict) -> dict:
    """The fields sent, one line each; the language as its ISO 639 code alone ("en-US" → "en")."""
    out = {k: " ".join(v.split()) for k, v in request.items() if v and v.strip()}
    if "language" in out:
        out["language"] = out["language"].replace("_", "-").split("-")[0].lower()
    return out


def quote(caller, request: dict) -> dict:
    """Pick the service and mint the confirmation, or say what to connect."""
    from app.mcp.common import invalid_argument

    words = _clean(request)
    asked = words.pop("service", None)
    missing = [k for k in ("description", "text", "language") if not words.get(k)]
    if missing:
        raise invalid_argument(f"Send {', '.join(missing)}: how the voice sounds, the words it says in the sample and "
                               "their language.")
    description, text = words["description"], words["text"]
    if len(description) < DESCRIPTION_MIN:
        raise invalid_argument(f"description needs {DESCRIPTION_MIN} characters or more: the age, timbre, accent, "
                               "pace and mood of the voice.")
    db = _session()
    try:
        user = require_writer(db, caller)
        rows = _connections(db, user.id)
        states = {slug: _state(rows[slug], s) for slug, s in SERVICES.items()}
        picked = next((s for s in ((asked,) if asked else SERVICES) if states[s] == "ready"), None)
        if picked is None:
            return {"status": "connect_needed", "services": _refs(states), "settings_url": settings_url(),
                    "note": CONNECT_NOTE, "hint_id": "voice_sample_connect"}
        service, conn = SERVICES[picked], rows[picked]
        if len(text) < service.text_min:
            raise McpFailure(
                f"{service.name} needs {service.text_min}-{TEXT_MAX} characters of text for a sample; this has "
                f"{len(text)}. Write a little more natural speech.",
                code="invalid_argument", fields=["text"])
        record = {
            "kind": KIND, "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "grant_token_version": user.token_version or 0,
            "service": picked, "connection_id": str(conn.id), "identity": conn.identity,
            "tool_hash": _tool(conn, service)["hash"], **words,
        }
        return {
            "status": "quote", "service": picked, "service_name": service.name, **words,
            "samples": service.samples, "takes_seconds": service.seconds, "price_credits": 0,
            "paid_with": f"the user's own {service.name} credits",
            "other_services": [s for s, state in states.items() if s != picked and state == "ready"],
            "confirmation_token": confirm_store.mint_chat_approved(record),
            "expires_in": confirm_store.CONFIRM_TTL_SECONDS, "approval_status": confirm_store.NEEDS_CHAT_YES,
            "note": QUOTE_NOTE.format(name=service.name), "hint_id": "voice_sample_quote",
        }
    finally:
        db.close()


def _expired() -> McpFailure:
    return McpFailure("This confirmation is expired or already used. Call generate_voice without a token again and show "
                      "the user the words.", code="confirmation_expired", message_id="voice_sample_token_expired")


@confirm_store.one_spend_at_a_time
def _spend(caller, token: str, request: dict) -> Optional[dict]:
    """The approved record, spent; None when this token's call was made already (its outcome stands)."""
    from app.services.tool_connectors import broker

    if broker.confirmed_outcome(caller.user_id, key_for(token, caller.grant_id)) is not None:
        return None
    db = _session()
    try:
        user = require_writer(db, caller)
        peeked = confirm_store.peek(token)
        if peeked is None:
            raise _expired()
        expected = {"kind": KIND, "user_id": str(user.id),
                    "grant_id": str(caller.grant_id) if caller.grant_id else None,
                    "grant_token_version": user.token_version or 0}
        sent = _clean(request)
        if any(peeked.get(k) != v for k, v in {**expected, **sent}.items()):
            raise McpFailure("That confirmation was issued for a different voice. Call generate_voice without a token "
                             "for this one.", code="confirmation_mismatch", message_id="voice_sample_token_mismatch")
        if peeked.get("state") == "consumed":  # spent a moment ago: its call is being claimed
            return None
        payload = confirm_store.consume(token)
        if payload is None:
            raise _expired()
        return payload
    finally:
        db.close()


async def make(caller, token: str, request: dict) -> dict:
    """Spend the confirmation and answer the samples; a repeat answers the same ones."""
    from app.services.tool_connectors import broker

    call_id = key_for(token, caller.grant_id)
    record = await anyio.to_thread.run_sync(_spend, caller, token, request)
    if record is None:
        slug, outcome = await _first_ones(caller, call_id)
        return {**_answer(slug, outcome, ""), "replayed": True}
    service = SERVICES[record["service"]]
    said: list[str] = []

    async def reshape(result: dict) -> dict:
        if result.get("isError") is True:
            said.append(_first_text(result))
            return result
        return await _as_files(service, result)

    outcome = await broker.call_confirmed(
        user_id=caller.user_id, connection_id=UUID(record["connection_id"]), identity=record["identity"],
        tool_name=service.tool, tool_hash=record["tool_hash"], args=service.arguments(record), call_id=call_id,
        deadline_s=CALL_S, reshape=reshape)
    return _answer(service.slug, outcome, said[0] if said else "")


async def _first_ones(caller, call_id: UUID) -> tuple[str, dict]:
    """The outcome of the call another press of this token started, waited for while it runs."""
    from app.services.tool_connectors import broker

    found, waited = None, 0.0
    while waited <= WAIT_S:
        found = await anyio.to_thread.run_sync(broker.confirmed_outcome, caller.user_id, call_id)
        if found is not None and found[0] != broker.STARTED:
            break
        await anyio.sleep(POLL_S)
        waited += POLL_S
    if found is None:
        raise _expired()
    _status, tool, outcome = found
    return next((s.slug for s in SERVICES.values() if s.tool == tool), ""), outcome


# --------------------------------------------------------------------------- the service's answer


def _first_text(result: dict) -> str:
    """The service's own words for a refusal, one capped line."""
    for item in result.get("content") or ():
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            return " ".join(item["text"].split())[:300]
    return ""


async def _as_files(service: Service, result: dict) -> dict:
    """The answer with its audio as named files the broker saves to Media (``broker_files``): a service's own audio
    items renamed, its links downloaded (``media_fetch``: https, public addresses only)."""
    from app.services.tool_connectors.broker_files import what_bytes

    raws: list[bytes] = []
    if service.links is None:
        for item in result.get("content") or ():
            if isinstance(item, dict) and item.get("type") == "audio" and isinstance(item.get("data"), str):
                raws.append(base64.b64decode(item["data"]))
    else:
        answer = result.get("structuredContent")
        links = [u for u in service.links(answer if isinstance(answer, dict) else {}) if isinstance(u, str) and u]
        got = await asyncio.gather(*(anyio.to_thread.run_sync(_download, u) for u in links[:service.samples]),
                                   return_exceptions=True)
        for item in got:
            if isinstance(item, bytes):
                raws.append(item)
            else:
                logger.warning("A %s voice sample was not downloaded: %s", service.slug, type(item).__name__)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H.%M")
    files = []
    for n, raw in enumerate(raws, 1):
        what = what_bytes(raw)
        if what is None or what[0] != "audio":
            continue
        name = f"{service.name} voice {stamp}" + (f" {n}" if len(raws) > 1 else "")
        files.append({"type": "resource", "resource": {
            "uri": f"postory://voice/{n}", "name": f"{name}.{what[2]}", "mimeType": what[1],
            "blob": base64.b64encode(raw).decode("ascii")}})
    return {"content": files}


def _download(url: str) -> bytes:
    from app.mcp.media_fetch import fetch_media
    from app.services.media_types import MAX_AUDIO_SIZE

    fetched = fetch_media(url, video_max_bytes=0, audio_max_bytes=MAX_AUDIO_SIZE, deadline_s=FETCH_S)
    try:
        return fetched.file.read()
    finally:
        fetched.close()


def _answer(slug: str, outcome: dict, said: str) -> dict:
    """The broker's outcome as the tool's answer, or a refusal that says what was (not) spent."""
    from app.services.tool_connectors import broker

    service = SERVICES.get(slug)
    name = service.name if service else "The voice service"
    voices = [{
        "asset_id": f["asset_id"], "name": f["name"], "url": f["url"], "duration_seconds": f.get("duration_seconds"),
        "fits": f.get("duration_seconds") is None
        or VOICE_SAMPLE_MIN_SECONDS <= f["duration_seconds"] <= VOICE_SAMPLE_MAX_SECONDS,
    } for f in outcome.get("saved_files") or () if f.get("media_type") == "audio"]
    if voices:
        short = all(v["fits"] for v in voices)
        return {"status": "succeeded", "service": slug or None, "service_name": name, "voices": voices,
                "next": "save_element", "note": MADE_NOTE if short else f"{MADE_NOTE} {TOO_LONG_NOTE}",
                "hint_id": "voice_sample_made"}
    code = outcome.get("code")
    if outcome.get("outcome") == broker.UNKNOWN:
        raise McpFailure(
            f"{name} did not answer in time, so it may or may not have made the voice and spent its credits. Do not "
            f"repeat it at once: the user can look in their {name} account first.", code="voice_unknown")
    if outcome.get("is_error"):
        raise McpFailure(f"{name} refused this voice. No Postory credits were spent.", code="voice_refused",
                         service=slug or None, **({"service_said": said} if said else {}))
    if outcome.get("outcome") == broker.OK:
        raise McpFailure(f"{name} made the voice, but its sample could not be saved to the media library. It is in "
                         f"their {name} account.", code="voice_not_saved")
    raise McpFailure(
        f"{name} cannot make the voice now ({outcome.get('message') or code or 'it is not ready'}). Nothing was made. "
        "Call generate_voice without a token again: it answers what the connection needs.", code="voice_service_unready",
        message_id="voice_service_unready", service=slug or None, reason=code)


__all__ = ["KIND", "SERVICES", "ServiceSlug", "key_for", "make", "quote"]
