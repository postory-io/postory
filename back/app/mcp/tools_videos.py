"""MCP tools: AI videos — ``generate_video`` and ``get_video_generation``
(→ Journeys).

The web's Generate video dialog, for an AI app: the same models,
prices, worker and charge (``services/videos``). ``generate_video`` is a paid
start, so it is two calls, as ``generate_image`` is: without a token it prices
the clip and mints a confirmation; the token alone starts
it. It then waits up to :data:`WAIT_S` (an app that draws the generation card gets
the answer at once, ``live_start``); a clip takes minutes, so the start
usually answers ``pending`` and ``get_video_generation`` collects it — a READ,
so polling is no write.

The clip goes into the media library (``folder`` optional) or, with
``post_id``, onto that draft's part once the store takes a post target
(``videos.jobs.STORED_TARGETS``). Answers carry ids and a URL, never bytes.
Hidden from Claude's connector (``claude_catalog.HIDDEN``). The DB work is
``mcp/video_ops.py``.
"""

from __future__ import annotations

import base64
import json
import time
from typing import Annotated, Literal, Optional

import anyio
import anyio.to_thread
from fastmcp.tools import ToolResult
from mcp.types import ImageContent, TextContent
from pydantic import Field, WithJsonSchema

from app.mcp import audio_ops, frame_ops, live_start, video_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.input_validation import InputModel
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ, RateClass, ToolClass, mcp_tool
from app.mcp.skill_ops import SkillRef, media_ref
from app.mcp.tools_import import ConfirmationToken
from app.mcp.tools_media import Part, _post_target
from app.mcp.tools_media_library import Folder
from app.mcp.tools_publish import _confirm_free_summary
from app.services.audio.edit import MAX_PARTS as MAX_AUDIO_PARTS, MAX_SECONDS as MAX_AUDIO_SECONDS
from app.services.videos import model_facts
from app.services.videos.models import (
    ASPECTS, CHANGERS, GENERATORS, RESOLUTIONS, SUBSCRIPTION_MODELS, UPSCALERS, expected_seconds, longest_prompt,
)
from app.services.llm.local_ai_access import bridge_available
from app.services.videos.catalog.registry import RETIRED

#: How long ``generate_video`` waits for the clip (the MEDIA class allows 30 s).
WAIT_S = 22
#: ``get_video_generation``'s longest ``wait_s``.
READ_WAIT_MAX = 20
POLL_S = 3.0
#: Every model a request may name: the API's and the subscription's (static); the longest clip any makes.
_ALL_MODELS = (*GENERATORS.values(), *SUBSCRIPTION_MODELS.values())
MAX_DURATION = max(max(m.durations) for m in _ALL_MODELS)

Prompt = Annotated[Optional[str], Field(max_length=longest_prompt())]  # each model's own prompt_max is checked on its request
# As ``tools_images.ImageModelId``: a stored subscription choice validates (and gets the typed disabled refusal);
# the advertised catalogue names the subscription video models only where the installation can run them.
def video_model_id(api_ids, subscription_ids, advertised: bool, retired_ids=()):
    """The ``model`` type: every id validates; the schema's enum names the subscription ids only when
    ``advertised`` (the installation can run them, ``local_ai_access.bridge_available``). A retired id validates
    too, never advertised, so the service refuses it with ``model_retired`` and its replacement (
    the Literal alone answered a bare ``validation_failed``)."""
    return Annotated[
        Literal[(*api_ids, *subscription_ids, *retired_ids)],  # type: ignore[valid-type]
        WithJsonSchema({"enum": [*api_ids, *(subscription_ids if advertised else ())], "type": "string"}),
    ]


def _keys_with_retired(live) -> object:
    """A tool key type: the live keys advertised; a retired key validates and is refused by the service."""
    gone = tuple(k for k, (_n, stand) in RETIRED.items() if stand not in GENERATORS and "/" not in k)
    return Annotated[
        Literal[(*live, *gone)],  # type: ignore[valid-type]
        WithJsonSchema({"enum": list(live), "type": "string"}),
    ]


VideoModelId = video_model_id(
    tuple(GENERATORS), tuple(SUBSCRIPTION_MODELS), bridge_available(), tuple(k for k, (_n, stand) in RETIRED.items() if stand in GENERATORS),
)
Aspect = Literal[ASPECTS]  # type: ignore[valid-type]
Resolution = Literal[RESOLUTIONS]  # type: ignore[valid-type]
Seconds = Annotated[Optional[int], Field(ge=1, le=MAX_DURATION)]
ImageId = Annotated[Optional[str], Field(max_length=36)]
#: The most reference videos any model takes.
MAX_REFERENCE_VIDEOS = max(m.max_reference_videos for m in _ALL_MODELS)
ReferenceVideos = Annotated[
    Optional[list[Annotated[str, Field(max_length=36)]]], Field(max_length=MAX_REFERENCE_VIDEOS),
]
#: The most reference photos any model takes.
MAX_REFERENCE_PHOTOS = max(m.max_reference_photos for m in _ALL_MODELS)
ReferenceImages = Annotated[
    Optional[list[Annotated[str, Field(max_length=36)]]], Field(max_length=MAX_REFERENCE_PHOTOS),
]
#: The most reference audio files any model takes.
MAX_REFERENCE_AUDIOS = max(m.max_reference_audios for m in _ALL_MODELS)
ReferenceAudio = Annotated[
    Optional[list[Annotated[str, Field(max_length=36)]]], Field(max_length=MAX_REFERENCE_AUDIOS),
]
OptionalPostId = Annotated[Optional[str], Field(max_length=36)]
GenerationId = Annotated[str, Field(max_length=36)]


async def _wait(caller, body: dict, seconds: float) -> dict:
    """Read the generation until it is done or ``seconds`` pass. A start's ``replayed`` and
    ``variant_ids`` stay on the fresh read (a read never carries them)."""
    deadline = time.monotonic() + max(0.0, seconds)
    generation_id = parse_uuid(body["generation_id"], "generation_id")
    kept = {**({"replayed": True} if body.get("replayed") is True else {}),
            **{k: body[k] for k in ("variant_ids", "new_default_models") if body.get(k)}}  # a start's takes and the user's new model too
    while body.get("status") == "pending" and time.monotonic() < deadline:
        await anyio.sleep(POLL_S)
        body = await anyio.to_thread.run_sync(video_ops.read, caller, generation_id)
    return {**body, **kept}


async def _started(caller, body: dict, wait_s: Optional[float] = None) -> dict:
    """A start's answer: at once, with the card's note, in an app that draws the generation card (``live_start``);
    else after up to ``wait_s`` (none: :data:`WAIT_S`) of waiting."""
    if not await live_start.draws_card():
        return await _wait(caller, body, WAIT_S if wait_s is None else wait_s)
    if body.get("status") == "pending":
        body["card_note"] = live_start.note("video", "get_video_generation", _usual_seconds(body))
        body.pop("next", None)  # the card follows it; a bare "next" reads as "call it now"
    return body


def _usual_seconds(body: dict) -> int:
    return expected_seconds(body.get("model"), body.get("duration") or 0, body.get("resolution"))


@mcp_tool(
    title="Generate an AI video",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.WRITE,
    summarize_args=_confirm_free_summary,
    extract_targets=_post_target,
)
@model_facts.doc(default=model_facts.default_label(), videos=model_facts.takers("reference_video"),
                 photos=model_facts.takers("reference_photos"), audio=model_facts.takers("reference_audio"))
async def generate_video(
    prompt: Prompt = None,
    prompt_as_is: Optional[bool] = None,
    model: Optional[VideoModelId] = None,
    model_once: Optional[bool] = None,
    aspect_ratio: Optional[Aspect] = None,
    duration: Seconds = None,
    resolution: Optional[Resolution] = None,
    sound: Optional[bool] = None,
    start_image: ImageId = None,
    end_image: ImageId = None,
    reference_videos: ReferenceVideos = None,
    reference_images: ReferenceImages = None,
    reference_audio: ReferenceAudio = None,
    continue_video: ImageId = None,
    skill: SkillRef = None,
    post_id: OptionalPostId = None,
    part: Optional[Part] = None,
    folder: Folder = None,
    variants: Optional[Annotated[int, Field(ge=1, le=4)]] = None,
    confirmation_token: ConfirmationToken = None,
) -> dict:
    """Make an AI video clip, into the media library or onto a draft.[$ Paid, in| In$] two
    calls: a [$free price|quote$], then the start (1-10 minutes). A person in it (UGC, an ad, an avatar), several
    shots or parts: `list_skills` `skill` video-director has the steps.

    **1. [$Price|Quote$]** (no token): `prompt` (what happens; optional with
    `start_image`; `prompt_as_is`: verbatim; `@slug`: an element, `list_elements`); optional `model` (default: the user's own,
    else [[default]]; one sent becomes it; `model_once` true: not (your pick, or now only)),
    `aspect_ratio`, `duration` (s), `resolution`, `sound` (false: silent),
    `start_image` / `end_image` (first / last frame: `asset_id` or a
    draft's `media_id`), `reference_videos` ([[videos]][$, priced
    by length$]), `reference_images` (shown in it; [[photos]]),
    `reference_audio` (ids: a voice or music, said in the prompt;
    [[audio]]), `continue_video` (video id it carries
    on from its end: the next part, its model and shape; prompt: only what's next),
    `skill` (id or slug), `post_id` (+ `part`), else the library
    (`folder`); `variants`: 2-4 takes[$, each priced$].
    Answers [$`price_credits`, `balance_credits`, $]`models` (options[$,
    prices$]), `element_map`, `left_out_notes` (for the user) and a `confirmation_token`.[$ Nothing is charged.$]

    **2. Start**: the `confirmation_token` alone, once the user's yes or ask covers the [$price|quote$]
    (once, 10 minutes). Answers `generation_id`, `status`
    (`pending`, `succeeded`, `failed`), [$`credits_charged`, $]on success `video`
    {`asset_id`, `url`}. `pending`: `get_video_generation`.

    [$Charged only for a stored video: cost plus 50%, at most `price_credits`.
    $]Refusals: [$`credit_limit` (with a `buy_url` where one can buy), $]`reference_unavailable`,
    `reference_not_video`, `reference_photo_not_supported`, `reference_audio_*`,
    `frame_with_references` (a frame or references, not both),
    `too_many_running` (4). Same token again:
    safe (`replayed`); a used one `confirmation_expired`; a [$moved price|changed quote$]
    `quote_changed`. A card shows the [$price|quote$], then the video.
    """
    caller = resolve_caller()
    request = {
        "prompt": prompt, "prompt_as_is": bool(prompt_as_is), "model": model,
        "model_once": True if model and model_once else None, "aspect_ratio": aspect_ratio,
        "duration": duration, "resolution": resolution, "sound": sound,
        "start_image": start_image.strip() if start_image and start_image.strip() else None,
        "end_image": end_image.strip() if end_image and end_image.strip() else None,
        "reference_videos": [v.strip() for v in reference_videos or [] if v and v.strip()] or None,
        "reference_images": [v.strip() for v in reference_images or [] if v and v.strip()] or None,
        "reference_audio": [v.strip() for v in reference_audio or [] if v and v.strip()] or None,
        "continue_video": continue_video.strip() if continue_video and continue_video.strip() else None,
        "skill": media_ref(skill),
        "post_id": parse_uuid(post_id, "post_id") if post_id else None,
        "part": part, "folder": folder,
        "variants": variants if variants and variants > 1 else None,
    }
    if not confirmation_token:
        return await live_start.priced(
            "generate_video", await anyio.to_thread.run_sync(video_ops.quote, caller, request))
    body = await anyio.to_thread.run_sync(video_ops.start, caller, confirmation_token, request)
    return await _started(caller, body)


class EditPart(InputModel):
    video_id: Annotated[str, Field(max_length=36)]
    start: Optional[Annotated[float, Field(ge=0)]] = None
    end: Optional[Annotated[float, Field(gt=0)]] = None


EditParts = Annotated[list[EditPart], Field(min_length=1, max_length=10)]


class EditAudio(InputModel):
    audio_id: Annotated[str, Field(max_length=36)]
    at: Optional[Annotated[float, Field(ge=0)]] = None
    start: Optional[Annotated[float, Field(ge=0)]] = None
    mode: Optional[Literal["replace", "under", "over"]] = None
    end: Optional[Annotated[float, Field(gt=0)]] = None
    loop: Optional[bool] = None
    fade_out: Optional[Annotated[float, Field(ge=0, le=30)]] = None


@mcp_tool(
    title="Join, trim or cut videos",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
)
async def edit_video(parts: EditParts, folder: Folder = None, audio: Optional[EditAudio] = None) -> dict:
    """A new library video from parts of videos, in order: join [{A},{B}]; keep 5-8 s
    [{A,start:5,end:8}]; cut 5-8 s out [{A,end:5},{A,start:8}]; replace 1-10 s with B
    [{A,end:1},{B},{A,start:10}]. `video_id`: library `asset_id` or draft `media_id`. Free, done
    in this call, cut within half a second of the second asked; another frame size,
    sound or codec ends `failed`. `audio` laid over it (one whole video too), its seconds
    `start`-`end` from the video's `at`: `mode` replace, under (music) or over (voice-over);
    music: `loop` true repeats it to the video's end, `fade_out` 2. Answers like
    `generate_video`. A card shows it to the user.
    """
    caller = resolve_caller()
    items = [p.model_dump() if hasattr(p, "model_dump") else dict(p) for p in parts]
    track = (audio.model_dump() if hasattr(audio, "model_dump") else dict(audio)) if audio else None
    body = await anyio.to_thread.run_sync(video_ops.edit, caller, items, folder, track)
    return await _started(caller, body, wait_s=10)


Upscaler = _keys_with_retired(tuple(UPSCALERS))


@mcp_tool(
    title="Recreate a video in 1080p",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.WRITE,
    summarize_args=_confirm_free_summary,
)
@model_facts.doc(upscalers=model_facts.upscaler_list())
async def upscale_video(
    video_id: Annotated[Optional[str], Field(max_length=36)] = None,
    upscaler: Optional[Upscaler] = None,
    folder: Folder = None,
    confirmation_token: ConfirmationToken = None,
) -> dict:
    """Recreate a video below 1080p in 1080p: the same clip sharpened, into the
    media library.[$ Paid:|$] [$two|Two$] calls, as generate_video.

    **1. [$Price|Quote$]** (no token): `video_id` (library `asset_id`, draft `media_id`
    or chat video id), `upscaler`: [[upscalers]]. Answers every upscaler's [$`price_credits` and $]`expected_seconds`
    (`upscalers`) and a `confirmation_token` for the one named. A long video is split, made in `parts`
    and joined back: tell the user `split_note`.

    **2. Start**: the `confirmation_token` alone, once the user's yes or ask covers the [$price|quote$]. Answers
    as generate_video; `pending`: get_video_generation.

    Refusals: `upscale_not_needed` (1080p already), `upscale_too_long`,
    [$`credit_limit`, $]`too_many_running`. A card shows it to the user.
    """
    from app.mcp import upscale_ops

    caller = resolve_caller()
    if not confirmation_token:
        if not (video_id or "").strip():
            from app.mcp.errors import McpFailure

            raise McpFailure("Give video_id: the video to recreate in 1080p.", code="video_id_required")
        return await live_start.priced("upscale_video", await anyio.to_thread.run_sync(
            upscale_ops.quote, caller, video_id.strip(), upscaler, folder))
    body = await anyio.to_thread.run_sync(upscale_ops.start, caller, confirmation_token, video_id, upscaler, folder)
    return await _started(caller, body)


Changer = Literal[tuple(CHANGERS)]  # type: ignore[valid-type]
_MAX_CHANGE_PHOTOS = max(c.max_photos for c in CHANGERS.values())


@mcp_tool(
    title="Change something in a video",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.WRITE,
    summarize_args=_confirm_free_summary,
)
@model_facts.doc(changers=model_facts.changer_list(), default=model_facts.changer_default())
async def change_video(
    video_id: Annotated[Optional[str], Field(max_length=36)] = None,
    prompt: Annotated[Optional[str], Field(max_length=2000)] = None,
    changer: Optional[Changer] = None,
    reference_images: Annotated[
        Optional[list[Annotated[str, Field(max_length=36)]]], Field(max_length=_MAX_CHANGE_PHOTOS)] = None,
    folder: Folder = None,
    confirmation_token: ConfirmationToken = None,
) -> dict:
    """Change something inside a video (same motion and sound): swap, add,
    remove or restyle what `prompt` says; into the media library.[$ Paid:|$] [$two|Two$]
    calls, as upscale_video. A person swapped with no photo: `prompt`
    describes the new one, every trait the user did not name set unlike the
    old (hair length and style, age, face, build); else the same one comes back.

    **1. [$Price|Quote$]** (no token): `video_id`, `prompt`, optional `reference_images`
    (a person or thing to put in). `changer`: [[changers]]. [[default]] Answers `changers` and a
    `confirmation_token`.

    **2. Start**: the token alone, once the user's yes or ask covers the [$price|quote$].

    Refusals: `change_too_long` (cut it: edit_video), `change_too_short`,
    `change_photos_not_supported`, [$`credit_limit`, $]`too_many_running`. A card shows it to the user.
    """
    from app.mcp import change_ops
    from app.mcp.errors import McpFailure

    caller = resolve_caller()
    if not confirmation_token:
        if not (video_id or "").strip():
            raise McpFailure("Give video_id: the video to change.", code="video_id_required")
        photos = [v.strip() for v in reference_images or [] if v and v.strip()]
        return await live_start.priced("change_video", await anyio.to_thread.run_sync(
            change_ops.quote, caller, video_id.strip(), prompt, changer, photos, folder))
    body = await anyio.to_thread.run_sync(
        change_ops.start, caller, confirmation_token, video_id, prompt, changer, folder)
    return await _started(caller, body)


@mcp_tool(
    title="Save a video frame",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.MEDIA,
    # The same moment of the same video answers the same library file; a temporary one deletes itself.
    idempotent=True,
)
async def save_video_frame(
    video_id: Annotated[str, Field(max_length=36)],
    at_seconds: Annotated[float, Field(ge=0, le=36000)],
    folder: Folder = None,
    keep: bool = False,
) -> ToolResult:
    """Take the still of a video at `at_seconds` as an image (PNG). `video_id`:
    library `asset_id`, draft `media_id` or chat video id. Free. Temporary
    by default: its `asset.id` is an image of the next generation (a
    `start_image`, a `reference_images` item) for a day, never in the library.
    `keep` true (or a `folder`) saves it to the media library: only when the
    user wants the file, or it goes on a post or an element. Returns `asset`,
    `duplicate` and `at_seconds`; you see the picture too.
    `frame_time_out_of_range` past the end.
    """
    caller = resolve_caller()
    info, shown = await anyio.to_thread.run_sync(frame_ops.save, caller, video_id, at_seconds, folder, keep)
    content: list = [TextContent(type="text", text=json.dumps(info))]
    if shown:
        content.append(ImageContent(type="image", mimeType="image/jpeg", data=base64.b64encode(shown).decode("ascii")))
    return ToolResult(structured_content=info, content=content)


class AudioPart(InputModel):
    audio_id: Annotated[str, Field(max_length=36)]
    start: Optional[Annotated[float, Field(ge=0)]] = None
    end: Optional[Annotated[float, Field(gt=0)]] = None


@mcp_tool(
    title="Trim, cut, join or loop audio",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.MEDIA,
    # The same edit of the same files writes the same bytes: the library answers the file it has.
    idempotent=True,
)
async def edit_audio(
    parts: Annotated[list[AudioPart], Field(min_length=1, max_length=MAX_AUDIO_PARTS)],
    length: Optional[Annotated[float, Field(gt=0, le=MAX_AUDIO_SECONDS)]] = None,
    fade_in: Optional[Annotated[float, Field(ge=0, le=60)]] = None,
    fade_out: Optional[Annotated[float, Field(ge=0, le=60)]] = None,
    folder: Folder = None,
) -> dict:
    """A new MP3 in the library from parts of the user's audio, in order: keep
    10-20 s [{A,start:10,end:20}]; cut 5-8 s out [{A,end:5},{A,start:8}]; join
    [{A},{B}]. `length` (s, to 600) repeats or cuts the whole to that; fades in
    seconds. `audio_id`: library `asset_id` or draft `media_id`. Free, at once.
    Returns `asset`, `duplicate`, `seconds`.
    """
    caller = resolve_caller()
    items = [p.model_dump() if hasattr(p, "model_dump") else dict(p) for p in parts]
    return await anyio.to_thread.run_sync(audio_ops.save, caller, items, length, fade_in, fade_out, folder)


@mcp_tool(
    title="Get an AI video's result",
    scope=SCOPE_READ,
    tool_class=ToolClass.READ,
    # It may wait up to READ_WAIT_MAX for the clip; the READ class's 15 s
    # would cut that short.
    timeout_s=30,
)
async def get_video_generation(generation_id: GenerationId, wait_s: Optional[int] = None) -> dict:
    """One `generate_video` result, in its start's fields. Waits up to
    `wait_s` (0-20, default 15) while `pending`. A `pending` with a `card_note`:
    do as it says, no loop; without one, call again until it is done (a clip
    takes 1-10 minutes).[$ Never charges.$]
    """
    caller = resolve_caller()
    parsed = parse_uuid(generation_id, "generation_id")
    body = await anyio.to_thread.run_sync(video_ops.read, caller, parsed)
    wait = 15 if wait_s is None else max(0, min(int(wait_s), READ_WAIT_MAX))
    body = await live_start.still_pending(
        await _wait(caller, body, wait), "video", "get_video_generation", _usual_seconds(body))
    if "card_note" in body:
        body.pop("next", None)
    return body
