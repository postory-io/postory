"""MCP tool: ``generate_voice`` — a voice for a hero, by the user's own connected ElevenLabs or MiniMax
(the work: ``voice_sample_ops``). ``tools_voice`` is the writing profile, no sound."""

from __future__ import annotations

from typing import Annotated, Optional

import anyio
import anyio.to_thread
from pydantic import Field

from app.mcp import live_start, voice_sample_ops as ops
from app.mcp.auth import resolve_caller
from app.mcp.registry import SCOPE_DRAFTS, RateClass, ToolClass, mcp_tool
from app.mcp.tools_import import ConfirmationToken
from app.mcp.tools_publish import _confirm_free_summary

#: What the model is told where the card is drawn: the card's button makes the voice and plays it.
CARD_NOTE = (
    "The card above shows the voice, its words and a button that makes it and plays the samples: the user may press it "
    "or say yes here. Say in one line what voice it is and whose credits it spends, and end your turn, unless their ask "
    "already covers it (`note`): then make it now. When they write "
    "as if it is made, call `generate_voice` with this `confirmation_token`: it answers what their press made."
)


@mcp_tool(
    title="Make a character's voice",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.WRITE,
    summarize_args=_confirm_free_summary,
    # The service's own call, its samples' downloads and their save (``CALL_S``, ``FETCH_S``, ``WAIT_S``).
    timeout_s=100,
)
async def generate_voice(
    description: Annotated[Optional[str], Field(max_length=ops.DESCRIPTION_MAX)] = None,
    text: Annotated[Optional[str], Field(max_length=ops.TEXT_MAX)] = None,
    language: Annotated[Optional[str], Field(max_length=12)] = None,
    service: Optional[ops.ServiceSlug] = None,
    confirmation_token: ConfirmationToken = None,
) -> dict:
    """A new voice for a video's hero, made by the ElevenLabs or MiniMax the user connected to Postory. For a hero who speaks and has no `voice` (`list_elements`). Two calls.

    **1. Ask** (no token): `description` (age, timbre, accent, pace, mood), `text` (what the sample says, 100-220
    characters of natural speech), `language` (its ISO code). Answers `quote`: the `service` [$whose credits it spends
    (none of Postory's)|it runs on$] and a `confirmation_token`. Or `connect_needed`: the `connect_url` of each service the user can choose.

    **2. Make**: the token alone, once the user's yes or ask covers it; about 20 s. Answers `voices` [{`asset_id`, `url`,
    `duration_seconds`, `fits`}], in their media library. The one the user picks is kept by `save_element`, category=voice,
    `characters` = the hero. The same token answers the same samples. Refusals: `voice_refused` (`service_said`),
    `voice_unknown` (not to be repeated at once). A card shows the user the words, then the samples to play.
    """
    caller = resolve_caller()
    request = {"description": description, "text": text, "language": language, "service": service}
    if confirmation_token:
        return await ops.make(caller, confirmation_token, request)
    body = await anyio.to_thread.run_sync(ops.quote, caller, request)
    if body["status"] == "quote" and await live_start.draws_card():
        body["card_note"] = CARD_NOTE
    return body
