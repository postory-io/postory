"""``/api/v1/voices`` — a voice for a video's hero, made by the user's own connected ElevenLabs or MiniMax: the MCP
``generate_voice`` (``mcp/voice_sample_ops.py``), the same quote → yes → make.

* ``POST /voices/quote`` picks the connected service and answers its ``confirmation_token`` (10 minutes), or
  ``connect_needed`` with the Settings → Connectors links;
* ``POST /voices`` makes it with that token and answers the samples saved in the media library.

No Postory credits: the service takes its own from the user's account there. The saved voices are elements
(``GET /elements``, category ``voice``); an account's writing voice is ``/accounts/{connection_id}/voice-profile``.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import invoke
from app.mcp import tools_voices  # noqa: F401 — registers the operation
from app.mcp.voice_sample_ops import DESCRIPTION_MAX, DESCRIPTION_MIN, TEXT_MAX, ServiceSlug

router = public_router("Voices")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class VoiceSampleQuoteBody(_Body):
    description: str = Field(..., min_length=DESCRIPTION_MIN, max_length=DESCRIPTION_MAX, description="How the voice sounds: age, timbre, accent, pace, mood.")
    text: str = Field(..., min_length=1, max_length=TEXT_MAX, description="What the sample says: 20-25 words of natural speech (about 8-13 s). ElevenLabs takes 100 characters or more.")
    language: str = Field(..., min_length=2, max_length=12, description="ISO 639 code of `text` (`en`, `es`).")
    service: Optional[ServiceSlug] = Field(None, description="Omitted: the one that is connected (ElevenLabs first).")


class MakeVoiceBody(_Body):
    confirmation_token: str = Field(..., max_length=128, description="The quote's single-use token, after the user's yes.")


class VoiceAnswer(Answer):
    status: str = Field(..., description="`quote` or `connect_needed` (`POST /voices/quote`), then `succeeded`.")
    service: Optional[str] = Field(None, description="`elevenlabs` or `minimax`.")
    service_name: Optional[str] = None
    services: Optional[list[dict[str, Any]]] = Field(None, description="`connect_needed` only. Each: `service`, `name`, `state`, `fix`, `connect_url`.")
    voices: Optional[list[dict[str, Any]]] = Field(None, description="The samples made, each in the media library: `asset_id`, `name`, `url`, `duration_seconds`, `fits` (false: too long or short for a voice element).")
    samples: Optional[int] = Field(None, description="How many samples the service makes (quote only).")
    confirmation_token: Optional[str] = Field(None, description="For `POST /voices`, 10 minutes (quote only).")
    replayed: Optional[bool] = Field(None, description="True: this token made these samples before; nothing was made again.")


@router.post("/voices/quote", response_model=VoiceAnswer, openapi_extra=op("generate_voice"))
async def post_voice_sample_quote(caller: ApiCaller, body: VoiceSampleQuoteBody) -> Response:
    """Pick the user's connected ElevenLabs or MiniMax for a new voice. `quote`: its `confirmation_token` is for
    `POST /voices` after the user's yes. `connect_needed`: neither is ready; `services` says what each needs. Nothing
    is made."""
    return await invoke("generate_voice", caller, **body.model_dump(exclude_none=True))


@router.post("/voices", response_model=VoiceAnswer, openapi_extra=op("generate_voice", errors=(409,)))
async def post_voice(caller: ApiCaller, body: MakeVoiceBody) -> Response:
    """Make the quoted voice with its `confirmation_token`; answers in about 20 s with the samples, saved in the media
    library. It [$spends the user's credits at that service, none of Postory's|runs on the user's own account at that service$]. Keep one with `POST /elements` (category
    `voice`)."""
    return await invoke("generate_voice", caller, confirmation_token=body.confirmation_token)
