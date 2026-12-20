"""MCP tools: AI images — ``generate_image`` and ``get_image_generation``.

The web's AI image dialog, for an AI app: the same models, prices, worker and
charge (``services/images``). ``generate_image`` is a paid start, so it is
two calls (product decisions 3.6, 3.8): without a token it prices the image
and mints a confirmation; after the user's yes the token alone starts it. It
then waits up to :data:`WAIT_S` for the image (an app that draws the generation
card gets the answer at once, ``live_start``); one still drawing answers
``pending`` and ``get_image_generation`` collects it — a separate READ, so
polling is no write (no MEDIA bucket, no per-write confirm in ChatGPT, and
``readOnlyHint`` stays true).

The image goes onto a draft's part (``post_id``) or, with none, into the media
library (``folder`` optional). Answers carry ids, a URL and the size — never
the image's bytes. The DB work is ``mcp/image_ops.py``.
"""

from __future__ import annotations

import time
from typing import Annotated, Literal, Optional

import anyio
import anyio.to_thread
from pydantic import Field, WithJsonSchema

from app.mcp import image_ops, live_start
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, RateClass, ToolClass, mcp_tool
from app.mcp.skill_ops import SkillRef, media_ref
from app.mcp.tools_import import ConfirmationToken
from app.mcp.tools_media import Part, _post_target
from app.mcp.tools_media_library import Folder
from app.mcp.tools_publish import _confirm_free_summary
from app.mcp.widgets.payloads_generation import IMAGE_EXPECTED_SECONDS
from app.services.images.models import ASPECTS, API_IMAGE_MODELS, PROMPT_MAX, RESOLUTIONS
from app.services.llm.local_ai_contracts import SUBSCRIPTION_IMAGE_MODELS
from app.services.llm.local_ai_access import bridge_available

#: How long ``generate_image`` waits for the image (the MEDIA class allows 30 s).
WAIT_S = 22
#: ``get_image_generation``'s longest ``wait_s``.
READ_WAIT_MAX = 20
POLL_S = 1.5

Prompt = Annotated[Optional[str], Field(max_length=PROMPT_MAX)]
# Validation keeps stale local choices so they receive the typed disabled refusal.
# The advertised catalogue depends on installation capability, never a user's opt-in.
ImageModelId = Annotated[
    Literal[(*API_IMAGE_MODELS, *SUBSCRIPTION_IMAGE_MODELS)],  # type: ignore[valid-type]
    WithJsonSchema({"enum": [*API_IMAGE_MODELS, *(SUBSCRIPTION_IMAGE_MODELS if bridge_available() else ())],
                    "type": "string"}),
]
Aspect = Literal[ASPECTS]  # type: ignore[valid-type]
Resolution = Literal[RESOLUTIONS]  # type: ignore[valid-type]
OptionalPostId = Annotated[Optional[str], Field(max_length=36)]
GenerationId = Annotated[str, Field(max_length=36)]
#: The user's own images an AI image starts from (the chat's "change this photo" and style examples):
#: ids, at most the models' ``max_references`` together with the prompt's elements.
ImageIds = Annotated[Optional[list[Annotated[str, Field(max_length=36)]]], Field(max_length=3)]


async def _wait(caller, body: dict, seconds: float) -> dict:
    """Read the generation until it is done or ``seconds`` pass."""
    deadline = time.monotonic() + max(0.0, seconds)
    generation_id = parse_uuid(body["generation_id"], "generation_id")
    # The start's takes, the model it made the user's, and the mark that it only repeated an earlier one, outlive the reads.
    kept = {k: body[k] for k in ("variant_ids", "replayed", "new_default_models") if body.get(k)}
    while body.get("status") == "pending" and time.monotonic() < deadline:
        await anyio.sleep(POLL_S)
        body = await anyio.to_thread.run_sync(image_ops.read, caller, generation_id)
    return {**body, **kept}


@mcp_tool(
    title="Generate an AI image",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.WRITE,
    summarize_args=_confirm_free_summary,
    extract_targets=_post_target,
)
async def generate_image(
    prompt: Prompt = None,
    model: Optional[ImageModelId] = None,
    model_once: Optional[bool] = None,
    aspect_ratio: Optional[Aspect] = None,
    resolution: Optional[Resolution] = None,
    post_id: OptionalPostId = None,
    part: Optional[Part] = None,
    folder: Folder = None,
    skill: SkillRef = None,
    write_prompt: Optional[bool] = None,
    variants: Optional[Annotated[int, Field(ge=1, le=4)]] = None,
    images: ImageIds = None,
    example_images: ImageIds = None,
    confirmation_token: ConfirmationToken = None,
) -> dict:
    """Make an AI image and put it on a draft or in the media library.[$ Paid, in| In$] two
    calls: a [$free price|quote$], then the start.

    **1. [$Price|Quote$]** (no token): `prompt`; optional `model` (default: the
    user's own, else Nano Banana 3; one sent becomes their default; `model_once` true:
    not (your pick, or for now only)), `aspect_ratio` (default 4:5; a character or place sheet keeps its own), `resolution`. `post_id` (+ `part`) puts it on
    that draft part; else the library, in `folder` (id or name). `@slug` in
    `prompt` (`list_elements`) puts the item's text and images in. `skill` (id
    or slug, `list_skills`): a general or image skill the image follows; an avatar or
    character to reuse: `create-character`; a place: `create-location`.
    `write_prompt` (with `post_id`): Postory writes the image prompt from
    `prompt` and the draft's text; else `prompt` is drawn as sent. `variants`:
    2-4 takes[$, each priced$]. `images`: ids (`asset_id`, a draft's `media_id`; a
    chat's file: `attach_media_from_chat` first) of images to change; `example_images`: ids whose look it copies. Answers
    [$`price_credits`, `balance_credits`, $]`destination`, `models`[$ (all prices)$] and
    a `confirmation_token`.[$ Nothing is charged.$]

    **2. Start**: the `confirmation_token` alone, for a [$price|quote$] the user has agreed to
    (single-use, 10 minutes). Answers `generation_id`,
    `status` (`succeeded`, `pending`, `failed`)[$, `credits_charged`$] and, on
    success, `image` {`media_id`, `asset_id`, `url`, `width`, `height`} and
    `next`. `pending`: `get_image_generation`.

    [$Charged only for a stored image: the model's cost plus 50%, at most
    `price_credits`. $]Refusals: [$`credit_limit` (with a `buy_url` where one can buy), $]`conflict` (not a
    draft), `part_out_of_range`, `validation_failed` (part full),
    `media_folder_not_found`, `rate_limited` (30/hour). The same token again is
    safe (`replayed`); a used one `confirmation_expired`; a [$moved price|changed quote$]
    `quote_changed`. A card shows the user the [$price|quote$], then the image being
    made and done.
    """
    caller = resolve_caller()
    request = {
        "prompt": prompt, "model": model, "model_once": True if model and model_once else None,
        "aspect_ratio": aspect_ratio,
        "resolution": resolution, "post_id": parse_uuid(post_id, "post_id") if post_id else None,
        "part": part, "folder": folder, "skill": media_ref(skill),
        "write_prompt": True if write_prompt else None,
        "variants": variants if variants and variants > 1 else None,
    }
    own = [*((i, None) for i in images or ()), *((i, "example") for i in example_images or ())]
    if own:
        request["images"] = [{"id": i.strip(), **({"role": r} if r else {})} for i, r in own if i and i.strip()] or None
    if not confirmation_token:
        return await live_start.priced(
            "generate_image", await anyio.to_thread.run_sync(image_ops.quote, caller, request))
    body = await anyio.to_thread.run_sync(image_ops.start, caller, confirmation_token, request)
    if not await live_start.draws_card():
        return await _wait(caller, body, WAIT_S)
    if body.get("status") == "pending":  # the card shows the rest (live_start)
        body["card_note"] = live_start.note("image", "get_image_generation", IMAGE_EXPECTED_SECONDS)
    return body


@mcp_tool(
    title="Get an AI image's result",
    scope=SCOPE_READ,
    tool_class=ToolClass.READ,
    # It may wait up to READ_WAIT_MAX for the image; the READ class's 15 s
    # would cut that short.
    timeout_s=30,
)
async def get_image_generation(generation_id: GenerationId, wait_s: Optional[int] = None) -> dict:
    """One `generate_image` result, in its start's fields. Waits up to
    `wait_s` (0-20, default 15) while `pending`.[$ Never charges.$]
    """
    caller = resolve_caller()
    parsed = parse_uuid(generation_id, "generation_id")
    body = await anyio.to_thread.run_sync(image_ops.read, caller, parsed)
    wait = 15 if wait_s is None else max(0, min(int(wait_s), READ_WAIT_MAX))
    return await live_start.still_pending(
        await _wait(caller, body, wait), "image", "get_image_generation", IMAGE_EXPECTED_SECONDS)
