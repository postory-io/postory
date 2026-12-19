"""Harness states for the ``voice`` card: a hero's new voice asked, made, or with no service ready.

Each state is ``voice_sample_ops``' own answer run through the REAL builder; the samples are a short tone made here,
inline. ``calls`` answers the button: the first offer comes back made, MiniMax's is refused for no credits.
"""

from __future__ import annotations

import base64
import io
import json
import math
import wave
from typing import Callable

from app.config import settings
from app.mcp.tool_connector_ops import settings_url
from app.mcp.voice_sample_ops import FIXES
from app.mcp.widgets import payloads_media
from app.mcp.widgets.dev import cards_media as files

TOOL = "generate_voice"
DESCRIPTION = "Woman, about 25. Warm and bright, a light American accent, an easy pace, as if she talks to a friend."
TEXT = ("Okay, honestly, I did not believe in these serums at all. But after three weeks my skin really looks more "
        "even. Let me show you.")
URL = files.FIXTURE_ORIGIN + "/library/voice-{}.mp3"


def _tone(hz: int, seconds: float = 2.0, rate: int = 8000) -> str:
    out = io.BytesIO()
    with wave.open(out, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(1)
        sound.setframerate(rate)
        sound.writeframes(bytes(int(128 + 40 * math.sin(2 * math.pi * hz * i / rate)) for i in range(int(rate * seconds))))
    return "data:audio/wav;base64," + base64.b64encode(out.getvalue()).decode()


def _quote(**extra) -> dict:
    return {"status": "quote", "service": "elevenlabs", "service_name": "ElevenLabs", "description": DESCRIPTION,
            "text": TEXT, "language": "en", "samples": 3, "takes_seconds": 20, "price_credits": 0,
            "confirmation_token": "fixture-token", "expires_in": 600, **extra}


def _made(*lengths: float, **extra) -> dict:
    return {"status": "succeeded", "service_name": "ElevenLabs", "next": "save_element", **extra, "voices": [
        {"asset_id": f"0a400000-0000-4000-8000-00000000000{n}", "name": f"ElevenLabs voice {n}.mp3", "url": URL.format(n),
         "duration_seconds": length, "fits": length <= 15} for n, length in enumerate(lengths, 1)]}


def _connect(**states) -> dict:
    return {"status": "connect_needed", "services": [
        {"service": slug, "name": name, "state": states[slug], "fix": FIXES[states[slug]], "connect_url": settings_url(slug)}
        for slug, name in (("elevenlabs", "ElevenLabs"), ("minimax", "MiniMax"))]}


def states(res: Callable, err: Callable) -> tuple[dict, dict]:
    real, tones = payloads_media._image_src, {URL.format(n): _tone(hz) for n, hz in ((1, 220), (2, 262), (3, 330))}
    payloads_media._image_src = lambda url: tones.get(url) or real(url)
    # A card opens https links only, a dev stack's own address is http.
    home, settings.frontend_url = settings.frontend_url, "https://postory.example.com"
    try:
        asked = {"description": DESCRIPTION, "text": TEXT, "language": "en"}

        def state(body: dict, meta: bool = True) -> dict:
            return {"tool": TOOL, "args": asked, "result": res(TOOL, body, asked, with_meta=meta)}

        out = {
            "full": state(_quote()),
            "MiniMax, the press refused": state(_quote(service="minimax", service_name="MiniMax", samples=1,
                                                       takes_seconds=15, confirmation_token="fixture-empty")),
            "long gone": state(_quote(expires_in=-60)),
            "three voices": state(_made(8.8, 9.4, 10.0)),
            "one voice": state(_made(13.6, service_name="MiniMax")),
            "too long": state(_made(9.1, 16.3)),
            "nothing connected": state(_connect(elevenlabs="not_connected", minimax="not_connected")),
            "needs a reconnect": state(_connect(elevenlabs="reconnect", minimax="tool_off")),
            "raw fallback (offer)": state(_quote(), meta=False),
            "raw fallback (made)": state(_made(8.8, 9.4), meta=False),
            "loading": {"tool": TOOL, "args": asked, "result": None},
            "error": {"tool": TOOL, "args": asked, "result": err()},
        }
        refused = {"isError": True, "content": [{"type": "text", "text": json.dumps({
            "code": "voice_refused", "message": "MiniMax refused this voice. No Postory credits were spent."})}]}
        return out, {"generate_voice||fixture-token|": out["three voices"]["result"],
                     "generate_voice||fixture-empty|": refused}
    finally:
        payloads_media._image_src = real
        settings.frontend_url = home


__all__ = ["states"]
