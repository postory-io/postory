"""What Claude's own connector is not offered: AI image and video generation (
the video tools).

Claude's Software Directory Policy (4.B) and its review criteria list
"Generate images, video, or audio through AI models" as unsupported
(https://claude.com/docs/connectors/building/review-criteria,
https://support.claude.com/en/articles/13145358). OpenAI has no such rule. So
Claude's connector, which claude.ai web, Claude Desktop and the Claude mobile
apps share, is served the catalog without :data:`HIDDEN`, and every other
client keeps the full one (the golden manifest, ``test_tool_manifest``).

**Who gets it.** The address, nothing else:
the same server at ``/mcp/claude`` (``oauth_policy.DIRECTORY_PATH``, marked per
request by ``resource_paths``) is the URL of Claude's directory listing and serves
this catalog to whatever calls it. ``/mcp`` serves every client the full catalog,
Claude added as a custom connector included. No token claim,
redirect host or client name decides it, and nothing reads an account.
:func:`request_is_claude` and ``auth.resolve_caller`` read the address
(:func:`directory_request`).

**Where it holds.** One per-client catalog path, the card host's:

* ``tools/list`` leaves the hidden tools out and serves the descriptions that
  point at them without the pointer (:data:`NO_IMAGE_GENERATION`, rewritten
  like ``card_host.NO_CARD``; ``card_host.CardHostMiddleware``), and
  ``generate_post`` and ``set_default_models`` without their image and video arguments
  (:data:`NO_IMAGE_FIELDS`; one sent is refused);
* ``resources/list`` and ``resources/templates/list`` leave out the generation card, which only the hidden tools
  draw (:func:`hidden_card`; a read of its URI still answers);
* a call by name (a hidden tool is still callable) is refused before the body,
  before the rate bucket, and audited (``guard.run_guarded``: :func:`refusal`);
* the media card's empty state offers no generation (``widgets.widget_result``
  ``image_generation=False``, from ``result_middleware``).

The instructions (``server.MCP_INSTRUCTIONS``), the prompts and the media
card's resource description name no image generation for any client, so they
need no Claude variant; ``test_claude_catalog`` holds that. The card's HTML is
one file for every client: its image states draw only an image tool's answer,
which Claude's connector never gets.
``/api/v1`` keeps the image routes: parity is MCP against
``/api/v1`` for the same client family, and an API key is no Claude connector.
"""

from __future__ import annotations

import re
from typing import Optional

from app.config import settings
from app.edition_doc import sold_doc
from app.mcp.errors import Denied
from app.mcp.oauth_policy import MCP_PATH

#: The video tools, refused in their own words. ``edit_video`` makes no AI video, but its pending
#: answer is followed by ``get_video_generation``, which Claude's connector is not served.
VIDEO_TOOLS: frozenset[str] = frozenset({"generate_video", "get_video_generation", "edit_video", "upscale_video", "change_video"})
#: The tools Claude's connector is not served, and refused by name.
HIDDEN: frozenset[str] = frozenset({"generate_image", "get_image_generation", "generate_voice"}) | VIDEO_TOOLS

#: The full-catalog address a Claude user adds as a custom connector: ``/mcp``, every client's.
FULL_URL = f"{settings.mcp_public_origin}{MCP_PATH}"

#: tool → ((the words that point at a hidden tool, the words served instead), …).
#: Matched with any whitespace between words, like ``card_host.NO_CARD``;
#: ``test_claude_catalog`` holds each to be in its description exactly once.
NO_IMAGE_GENERATION: dict[str, tuple[tuple[str, str], ...]] = {
    # Claude never calls a tool it is not served, so a refusal's hint never reaches it: the served words say
    # where AI images and video are ("…").
    "create_draft": (
        ("library files, a video or `generate_image` image made: `asset_ids`;", "library files: `asset_ids`;"),
        ("opens an upload card) and media of parts 2+.",
         "opens an upload card) and media of parts 2+. AI images and video are not in this connector: the user adds "
         "Postory as a custom connector at " + FULL_URL + " (Claude: Settings → Connectors → "
         "Add custom connector), then has every tool."),
    ),
    "generate_post": (
        ("(its AI, their skill, a Postory AI image)", "(its AI, their skill)"),
        (sold_doc(" `image` {model, aspect, resolution}, `{}` too: draw one per post[$, at its own price$]."), ""),
    ),
    "attach_media_from_url": (("(`asset_id`), for an AI image or video to use.", "(`asset_id`)."),),
    "attach_media_from_chat": ((
        ", for a file to make an AI image or video from, change or upscale: each `attached` has the `asset_id` those "
        "tools take.", ": each `attached` has its `asset_id`.",
    ),),
    "list_generation_options": ((
        sold_doc("; `image`: `models` (`resolutions`[$, `credits` by resolution$]), `default_model`, `aspects`, `default_aspect`. `video`: `default_model`."),
        ".",
    ),),
    # Only the text model is chosen there: the others make what this connector is not served.
    "set_default_models": (
        ("Switch the AI models Postory uses for this user when none is named: `text` (writes posts), `image`, `video`,",
         "Switch the AI model Postory writes posts with for this user when none is named (`text`),"),
        ('"use GPT Image for my pictures", "switch my video model to HappyWan"', '"write my posts with Claude Opus"'),
    ),
}

#: tool → the arguments Claude's connector is not served (still refused by name in the call:
#: ``tools_generation.generate_post``, ``model_defaults.run_set``).
NO_IMAGE_FIELDS: dict[str, tuple[str, ...]] = {"generate_post": ("image",), "set_default_models": ("image", "video")}

REFUSAL_CODE = "not_offered_in_claude"


def hidden_card(name: Optional[str]) -> bool:
    """Whether the listed resource ``name`` (``widget_<card>``, ``…_stale``) is a card only hidden tools draw."""
    from app.mcp.widgets import WIDGETS

    return any(name in (f"widget_{card}", f"widget_{card}_stale") and set(spec.tools) <= HIDDEN
               for card, spec in WIDGETS.items())


def _pattern(words: str) -> re.Pattern[str]:
    return re.compile(r"\s+".join(re.escape(word) for word in words.split()))


def rewrite(text: Optional[str], pairs: tuple[tuple[str, str], ...]) -> Optional[str]:
    """``text`` with each pair's first words replaced by its second, once."""
    if not text:
        return text
    for words, served in pairs:
        text = _pattern(words).sub(served, text, count=1)
    return text


def without_fields(schema: Optional[dict], fields: tuple[str, ...]) -> Optional[dict]:
    """``schema`` (an ``inputSchema``) without ``fields``, and without a ``$defs`` entry only they used."""
    import json

    if not schema or not fields:
        return schema
    out = {**schema, "properties": {k: v for k, v in (schema.get("properties") or {}).items() if k not in fields}}
    if "required" in schema:
        out["required"] = [k for k in schema["required"] if k not in fields]
    if defs := schema.get("$defs"):
        rest = json.dumps({k: v for k, v in out.items() if k != "$defs"})
        out["$defs"] = {name: d for name, d in defs.items() if f"#/$defs/{name}\"" in rest}
        if not out["$defs"]:
            out.pop("$defs")
    return out


def directory_request() -> bool:
    """Whether this request came by the directory listing's address, ``/mcp/claude``
    (``oauth_policy.DIRECTORY_PATH``, marked by ``resource_paths``)."""
    from app.mcp.oauth_policy import DIRECTORY_SCOPE_KEY

    try:
        from fastmcp.server.dependencies import get_http_request

        return bool(get_http_request().scope.get(DIRECTORY_SCOPE_KEY))
    except Exception:  # noqa: BLE001 — no HTTP request: not the directory address
        return False


def request_is_claude() -> bool:
    """Whether this request is served Claude's directory catalog: it came by ``/mcp/claude``."""
    return directory_request()


def refusal(tool: str) -> Denied:
    """A hidden tool called by name from Claude's connector."""
    what, one = (("video", "a video") if tool in VIDEO_TOOLS else
                 ("voice", "an MP3 or WAV") if tool == "generate_voice" else ("image", "an image"))
    return Denied(
        f"Postory does not offer AI {what} generation in Claude.",
        code=REFUSAL_CODE,
        tool=tool,
        hint=(
            f"Add {one} the user has instead: from this chat (`attach_media_from_chat`), "
            "the media library (`attach_media_from_library`) or a link (`attach_media_from_url`). "
            f"For AI {what} in Claude the user adds Postory as a custom connector at {FULL_URL} "
            "(Claude: Settings → Connectors → Add custom connector)."
        ),
    )


__all__ = [
    "HIDDEN",
    "NO_IMAGE_FIELDS",
    "NO_IMAGE_GENERATION",
    "REFUSAL_CODE",
    "VIDEO_TOOLS",
    "refusal",
    "directory_request",
    "request_is_claude",
    "rewrite",
]
