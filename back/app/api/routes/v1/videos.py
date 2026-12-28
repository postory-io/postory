"""``/api/v1/videos`` — AI videos: the MCP ``generate_video`` and
``get_video_generation``, the same quote → yes → start as AI images; ``upscale_video`` as
``POST /videos/upscale/quote`` → ``POST /videos/upscale``; ``change_video`` as
``POST /videos/change/quote`` → ``POST /videos/change``.

* ``POST /videos/quote`` prices one clip and checks it can start (the model's options,
  the photos, the destination and its room, the limits, the balance); its single-use
  ``confirmation_token`` (10 minutes) is for ``POST /videos``.
  Nothing is made or charged.
* ``POST /videos`` starts it with that token and waits up to ~20 s; a clip takes 1-10
  minutes, so it usually answers ``pending``, and ``GET /videos/{generation_id}``
  follows it.

The charge is what the model cost plus 50%, never more than the quoted
``price_credits``, and only for a clip that was stored. Answers carry ids and a URL,
never the video's bytes.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from fastapi import Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, SoldBalance, op, public_router
from app.api.v1_invoke import invoke, problem_response
from app.edition_doc import ZERO_UNLESS_LINKED, sold_doc
from app.edition_text import sold
from app.mcp.errors import McpFailure
from app.mcp.skill_ops import require_ref
from app.mcp.tools_media import MAX_PARTS
from app.services.videos import model_facts
from app.mcp.tools_videos import (
    MAX_AUDIO_PARTS,
    MAX_AUDIO_SECONDS,
    MAX_DURATION,
    MAX_REFERENCE_AUDIOS,
    MAX_REFERENCE_PHOTOS,
    MAX_REFERENCE_VIDEOS,
    READ_WAIT_MAX,
    Aspect,
    Resolution,
    Changer,
    Upscaler,
    VideoModelId,
)
from app.services.videos.models import longest_prompt

router = public_router("Videos")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class VideoQuoteBody(_Body):
    prompt: Optional[str] = Field(None, max_length=longest_prompt(), description="What happens in the clip, at most the model's `prompt_max` (the quote's `models`). Optional with a `start_image`.")
    prompt_as_is: Optional[bool] = Field(None, description="Send `prompt` to the model verbatim: no rewrite, no skills applied (a `skill` is still recorded). Needs a `prompt`.")
    model: Optional[VideoModelId] = Field(None, description="The video model (default: yours, `PATCH /generation-options/defaults`, else " + model_facts.default_label() + "); the quote's `models` lists each with its options" + sold(" and price") + ".")
    aspect_ratio: Optional[Aspect] = Field(None, description="Default 9:16; the model's `aspects` lists what it takes.")
    duration: Optional[int] = Field(None, ge=1, le=MAX_DURATION, description="Seconds; any length the model takes (`models[].durations`). Default the model's.")
    resolution: Optional[Resolution] = Field(None, description="Default the model's own.")
    sound: Optional[bool] = Field(None, description="Default on; false makes a silent clip.")
    start_image: Optional[str] = Field(None, max_length=36, description="The first frame: a library file's `asset_id` (`GET /media-library`) or a draft's `media_id`. The model gets its centre crop to `aspect_ratio`. Not with `reference_videos`, `reference_images` or `reference_audio` (`frame_with_references`: the model would drop them); an `@slug` element's photos and videos are left out beside it (`left_out`).")
    end_image: Optional[str] = Field(None, max_length=36, description="The last frame, as `start_image`; only on models with `frames` 2.")
    reference_videos: Optional[list[Annotated[str, Field(max_length=36)]]] = Field(None, max_length=MAX_REFERENCE_VIDEOS, description=sold_doc("Videos the clip follows (motion, style, camera): library `asset_id`s or draft `media_id`s; only on models with `takes_reference_video`, at most `max_reference_videos`, together at most `max_reference_seconds`.[$ Their length is priced.$] An `@slug` element's videos join them (`element_map`)."))
    reference_images: Optional[list[Annotated[str, Field(max_length=36)]]] = Field(None, max_length=MAX_REFERENCE_PHOTOS, description=sold_doc("Photos of what must appear in the clip (a logo, a product, a character), sent whole; a model without `people_ok` refuses one that looks like a real person (`real_person_refused`) unless Seedream drew it from words alone: library `asset_id`s or draft `media_id`s; only on models with `takes_reference_photos` (else `reference_photo_not_supported` with `models`), at most `max_reference_photos`.[$ Same price.$]"))
    reference_audio: Optional[list[Annotated[str, Field(max_length=36)]]] = Field(None, max_length=MAX_REFERENCE_AUDIOS, description=sold_doc("Audio the clip's sound and motion follow (a beat, a voice, a song): MP3 or WAV library `asset_id`s or draft `media_id`s; only on models with `takes_reference_audio` (else `reference_audio_not_supported` with `models`), at most `max_reference_audios`, each 2 s or longer and together at most `max_reference_audio_seconds`.[$ Same price.$]"))
    continue_video: Optional[str] = Field(None, max_length=36, description=sold_doc("Continue this video from its end — one video in parts: a library `asset_id` or a draft `media_id`. Its model, shape and resolution unless named (parts of one model join without re-encoding). A model whose `continues_by` is `reference` extends it as reference video 1 ([$priced by its length; $]of a video past its `max_reference_seconds` the last of them); one whose `continues_by` is `frame` starts on its last frame (no `start_image`: `continue_with_start_frame`). The prompt says only what happens next. A model that can do neither: `continue_not_supported` with `models`."))
    skill: Optional[str] = Field(None, max_length=65, description=sold_doc("A general or video skill's id or slug (`GET /skills`): the clip follows its instructions.[$ Same price.$]"))
    post_id: Optional[str] = Field(None, max_length=36, description="Put the clip on this draft (`part`, default 1). Omitted: the media library.")
    part: Optional[int] = Field(None, ge=1, le=MAX_PARTS, description="The draft's 1-based thread part, with `post_id`.")
    folder: Optional[str] = Field(None, max_length=100, description="A media library folder (id or name), without `post_id`. Omitted: no folder.")
    variants: Optional[int] = Field(None, ge=1, le=4, description=sold_doc("Takes of this prompt to compare (default 1): each its own clip[$ at the same price, `price_credits` all of them$]; the start answers `variant_ids`. On a draft they are all added to the part."))


class StartVideoBody(_Body):
    confirmation_token: str = Field(..., max_length=128, description="The quote's single-use token.")


class VideoAnswer(Answer):
    status: Optional[str] = Field(None, description="`quote`, then `pending`, `succeeded` or `failed`.")
    generation_id: Optional[str] = None
    price_credits: Optional[float] = Field(None, description=sold("The quoted price: the most the clip can be charged.", ZERO_UNLESS_LINKED))
    balance_credits: SoldBalance = Field(None, description="Spendable credits (quote only; absent = unlimited).")
    credits_charged: Optional[float] = Field(None, description=ZERO_UNLESS_LINKED)
    confirmation_token: Optional[str] = None
    model: Optional[Any] = Field(None, description="Quote: `{id, label}`; a generation: the model's id.")
    prompt_as_is: Optional[bool] = Field(None, description="Quote: true when `prompt` goes to the model verbatim.")
    aspect_ratio: Optional[str] = None
    duration: Optional[int] = Field(None, description="Seconds.")
    resolution: Optional[str] = None
    sound: Optional[bool] = None
    destination: Optional[dict[str, Any]] = Field(None, description="`{type: library, folder?, url}` or `{type: draft, post_id, part, url}`.")
    models: Optional[list[dict[str, Any]]] = Field(None, description=sold_doc("Quote only: each model's `aspects`, `durations`, `resolutions`, `sound`, `frames`, `takes_reference_photos`, `takes_reference_audio`, `continues_by`[$,| and$] `prompt_max`[$ and `price_credits`$] for this choice (null: it cannot make it)."))
    reference_videos: Optional[list[dict[str, Any]]] = Field(None, description="The videos the clip follows: `{kind, id, seconds}` (an `@slug` item's too).")
    reference_videos_credits: Optional[int] = Field(None, description=sold("Quote: how much of `price_credits` the videos it follows add; without them the clip is made from the prompt alone for the rest.", ZERO_UNLESS_LINKED))
    reference_images: Optional[list[str]] = Field(None, description="The ids of the photos the clip shows (an `@slug` element's too).")
    reference_audio: Optional[list[str]] = Field(None, description="The ids of the audio files the clip follows.")
    continue_video: Optional[str] = Field(None, description="Quote: the video this clip continues; `continues_by` says how (`reference`: the model extends it; `frame`: it starts on its last frame).")
    continues_by: Optional[str] = None
    element_map: Optional[list[dict[str, Any]]] = Field(None, description="Quote: which reference files are whose among the `@slug` elements the prompt or skill names, `{slug, name, category, photos, videos}` (1-based places in `reference_images` / `reference_videos`).")
    left_out: Optional[list[dict[str, Any]]] = Field(None, description="Quote: an element's files left out, `{slug, name, kind: photo|video, count, reason}`: `frame` (the clip starts or ends on a photo), `model` (it takes no such reference), `limit` (past the model's count); `left_out_notes` says each.")
    left_out_notes: Optional[list[str]] = None
    skill: Optional[dict[str, Any]] = Field(None, description="Quote: the skill sent, `{id, slug, name}`.")
    skills: Optional[list[dict[str, Any]]] = Field(None, description="A generation: the skills its prompt followed, `{id, slug, name, auto}`.")
    variants: Optional[int] = Field(None, description="Takes quoted, when more than one (quote only).")
    price_each_credits: Optional[float] = Field(None, description=sold("One take's price, when `variants` (quote only).") or None)
    variant_ids: Optional[list[str]] = Field(None, description="Every take's `generation_id`, this one first, when more than one (the start): follow each with `GET /videos/{generation_id}`.")
    video: Optional[dict[str, Any]] = Field(None, description="On success: `asset_id` (library file), `url`, `width`, `height`, `duration_seconds`, `file_size`.")
    error_code: Optional[str] = Field(None, description=sold_doc("When `failed`, e.g. `real_person_refused` (the model saw a photo that looks like a real person, AI-made too: `note` says the way out), `refused_by_provider`, `output_flagged` (the model's own check held back the finished clip: the same request may pass on another try), `timeout` (a local subscription model's: `subscription_logged_out`, `subscription_limited`, `subscription_unavailable`, `subscription_lost`)[$; nothing was charged$]."))


@router.post(
    "/videos/quote", response_model=VideoAnswer,
    openapi_extra=op("generate_video", errors=(402, 404, 409)),
)
async def post_video_quote(caller: ApiCaller, body: VideoQuoteBody) -> Response:
    """[$Price an AI video and check|Check an AI video and see$] it can start; the answer's single-use
    `confirmation_token` is for `POST /videos`. Nothing is
    made[$ or charged. `credit_limit` (402) carries `buy_url`$]."""
    try:
        require_ref(body.skill)
    except McpFailure as exc:
        return problem_response(exc, caller)
    return await invoke("generate_video", caller, **body.model_dump(exclude_none=True))


@router.post(
    "/videos", response_model=VideoAnswer,
    openapi_extra=op("generate_video", errors=(402, 404, 409)),
)
async def post_video(caller: ApiCaller, body: StartVideoBody) -> Response:
    """Start the quoted video with its `confirmation_token`; waits up to ~20 s.
    A clip takes 1-10 minutes, as the quote's `takes` says: `pending`, follow it with `GET /videos/{generation_id}`.[$
    Charged only for a clip that was stored, never more than the quote.$]"""
    return await invoke("generate_video", caller, confirmation_token=body.confirmation_token)


class UpscaleQuoteBody(_Body):
    video_id: str = Field(..., max_length=36, description="The video to recreate in 1080p: a library `asset_id` (`GET /media-library`) or a draft `media_id`.")
    upscaler: Optional[Upscaler] = Field(None, description=model_facts.upscaler_list() + ".")
    folder: Optional[str] = Field(None, max_length=100, description="A media library folder (id or name). Omitted: no folder.")


class UpscaleAnswer(VideoAnswer):
    upscaler: Optional[dict[str, Any]] = Field(None, description="Quote: the upscaler the token is for, `{key, label}`.")
    upscalers: Optional[list[dict[str, Any]]] = Field(None, description=sold_doc("Quote: every upscaler on this video, `{key, label, summary, [$price_credits, $]expected_seconds, max_seconds, part_seconds, parts, width, height, refusal}` (`refusal`: why it can't take it; `parts` over 1: made in that many parts and joined back)."))
    parts: Optional[int] = Field(None, description=sold_doc("Quote: in how many parts the chosen upscaler makes this video; over 1, it is split and joined back into one[$, the price for the whole$]."))
    split_note: Optional[str] = Field(None, description="Quote: what to tell the user when the video is made in parts.")
    takes_seconds: Optional[int] = Field(None, description="Quote: about how long the chosen upscale takes.")


@router.post(
    "/videos/upscale/quote", response_model=UpscaleAnswer,
    openapi_extra=op("upscale_video", errors=(402, 404, 409)),
)
async def post_video_upscale_quote(caller: ApiCaller, body: UpscaleQuoteBody) -> Response:
    """[$Price recreating|Quote recreating$] a video below 1080p in 1080p, with every upscaler's [$price and $]time; the answer's
    single-use `confirmation_token` (for the `upscaler` named, ByteDance Standard by default) is for
    `POST /videos/upscale`. Nothing is made[$ or charged$]. `upscale_not_needed`: 1080p already; a video longer than
    the upscaler's `part_seconds` is split, made in `parts` and joined back (`split_note`); `upscale_too_long`: past
    its `max_seconds`, parts too."""
    return await invoke("upscale_video", caller, **body.model_dump(exclude_none=True))


@router.post(
    "/videos/upscale", response_model=VideoAnswer,
    openapi_extra=op("upscale_video", errors=(402, 404, 409)),
)
async def post_video_upscale(caller: ApiCaller, body: StartVideoBody) -> Response:
    """Start the quoted upscale with its `confirmation_token`; waits up to ~20 s, then follow a `pending` one with
    `GET /videos/{generation_id}`.[$ Charged only for a stored video, never more than the quote.$]"""
    return await invoke("upscale_video", caller, confirmation_token=body.confirmation_token)


class ChangeQuoteBody(_Body):
    video_id: str = Field(..., max_length=36, description="The video to change: a library `asset_id` (`GET /media-library`) or a draft `media_id`.")
    prompt: str = Field(..., max_length=2000, description="What to change in it: swap a thing or a person, add, remove, restyle. The rest of the clip (motion, camera, sound) stays.")
    reference_images: Optional[list[str]] = Field(None, max_length=4, description="Up to 4 image ids (library `asset_id` or draft `media_id`): a person or thing to put in. Kling only.")
    changer: Optional[Changer] = Field(None, description=model_facts.changer_list() + ". " + model_facts.changer_default())
    folder: Optional[str] = Field(None, max_length=100, description="A media library folder (id or name). Omitted: no folder.")


class ChangeAnswer(VideoAnswer):
    changer: Optional[dict[str, Any]] = Field(None, description="Quote: the changer the token is for, `{key, label}`.")
    changers: Optional[list[dict[str, Any]]] = Field(None, description=sold_doc("Quote: both changers on this video, `{key, label, summary, [$price_credits, $]expected_seconds, max_photos, min_seconds, max_seconds, refusal}` (`refusal`: why it can't take it)."))
    takes_seconds: Optional[int] = Field(None, description="Quote: about how long the change takes.")


@router.post(
    "/videos/change/quote", response_model=ChangeAnswer,
    openapi_extra=op("change_video", errors=(402, 404, 409)),
)
async def post_video_change_quote(caller: ApiCaller, body: ChangeQuoteBody) -> Response:
    """[$Price changing|Quote changing$] something inside a video (the same clip, its motion and sound kept), with both changers'[$ price
    and$] time; the answer's single-use `confirmation_token` is for `POST /videos/change`. Nothing
    is made[$ or charged$]. `change_too_long` / `change_too_short`: past the changer's lengths."""
    return await invoke("change_video", caller, **body.model_dump(exclude_none=True))


@router.post(
    "/videos/change", response_model=VideoAnswer,
    openapi_extra=op("change_video", errors=(402, 404, 409)),
)
async def post_video_change(caller: ApiCaller, body: StartVideoBody) -> Response:
    """Start the quoted change with its `confirmation_token`; waits up to ~20 s, then follow a `pending` one with
    `GET /videos/{generation_id}`.[$ Charged only for a stored video, never more than the quote.$]"""
    return await invoke("change_video", caller, confirmation_token=body.confirmation_token)


class EditPartBody(_Body):
    video_id: str = Field(..., max_length=36, description="A library `asset_id` (`GET /media-library`) or a draft `media_id`.")
    start: Optional[float] = Field(None, ge=0, description="The second this part starts at. Omitted: the video's start.")
    end: Optional[float] = Field(None, gt=0, description="The second this part ends at. Omitted: the video's end.")


class EditAudioBody(_Body):
    audio_id: str = Field(..., max_length=36, description="An audio file's library `asset_id` or a draft `media_id` (any format: MP3, WAV, M4A, OGG).")
    at: Optional[float] = Field(None, ge=0, description="The new video's second the audio starts at. Omitted: 0.")
    start: Optional[float] = Field(None, ge=0, description="The audio's second it plays from. Omitted: 0.")
    end: Optional[float] = Field(None, gt=0, description="The audio's second it stops at. Omitted: the audio's end.")
    mode: Optional[Literal["replace", "under", "over"]] = Field(None, description="`replace` (default): the audio is the video's sound; `under`: quiet under the clips' own sound (background music); `over`: the clips' own sound quiet under it (a voice-over).")
    loop: Optional[bool] = Field(None, description="`true`: the audio (its `start`-`end`) repeats to the video's end, as music does. Omitted: played once.")
    fade_out: Optional[float] = Field(None, ge=0, le=30, description="Seconds the audio fades over at its end. Omitted: none.")


class EditVideoBody(_Body):
    parts: list[EditPartBody] = Field(..., min_length=1, max_length=10, description="The new video's parts, in order: whole videos, or ranges of them.")
    folder: Optional[str] = Field(None, max_length=100, description="A media library folder (id or name). Omitted: no folder.")
    audio: Optional[EditAudioBody] = Field(None, description="A sound track laid over the new video, which keeps its length (a longer audio is cut, a shorter one ends in silence unless `loop`). With it, one whole video is an edit too.")


@router.post(
    "/videos/edit", response_model=VideoAnswer,
    openapi_extra=op("edit_video", errors=(404,)),
)
async def post_video_edit(caller: ApiCaller, body: EditVideoBody) -> Response:
    """Join, trim, cut or replace part of videos: a new library video made of `parts`, in order.
    Join `[{"video_id": "A"}, {"video_id": "B"}]`; keep 5-8 s `[{"video_id": "A", "start": 5, "end": 8}]`;
    cut 5-8 s out `[{"video_id": "A", "end": 5}, {"video_id": "A", "start": 8}]`; replace 1-10 s of A with B
    `[{"video_id": "A", "end": 1}, {"video_id": "B"}, {"video_id": "A", "start": 10}]`. Free, no quote.
    A part starts within half a second of the second asked (a video too long or large for that, over about
    3 minutes of 1080p: at a key frame within 2 s, else `error_code` `edit_cut_not_possible`); videos of another frame size, sound format or codec end `failed`
    (`edit_size_differs`, `edit_sound_differs`, `edit_formats_differ`). Music or a voice-over:
    `audio` (`{"audio_id": "M", "mode": "under"}`) lays an audio file over it; only the sound is
    written anew, and one whole video with `audio` is an edit too.
    Answers as `GET /videos/{generation_id}` does; follow a `pending` one there."""
    return await invoke("edit_video", caller, **body.model_dump(exclude_none=True))


class FrameBody(_Body):
    video_id: str = Field(..., max_length=36, description="A library `asset_id` (`GET /media-library`), a draft `media_id` or a chat video id.")
    at_seconds: float = Field(..., ge=0, le=36000, description="The moment, in seconds from the video's start.")
    folder: Optional[str] = Field(None, max_length=100, description="A media library folder (id or name, or `root`). Omitted: a library video's own folder, else where new files land.")
    keep: bool = Field(True, description="Save it to the media library. `false` without a `folder`: a temporary image, in no library, whose `asset.id` is an image input of the AI generations for a day.")


class FrameAnswer(Answer):
    asset: Optional[dict[str, Any]] = Field(None, description="The frame's library file (an image), as `GET /media-library` lists it; a temporary one has `temporary` true and `auto_delete_at`.")
    duplicate: Optional[bool] = Field(None, description="The same frame was saved before: that file.")
    at_seconds: Optional[float] = Field(None, description="The frame's own time: the one on screen at the moment asked.")


@router.post(
    "/videos/frame", response_model=FrameAnswer,
    openapi_extra=op("save_video_frame", errors=(404,), responses={"429": {
        "description": "No room in the media library (`media_library_full`: `metric`, `current`, `limit`), "
        "or rate limit spent; see Retry-After",
        "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
    }}),
)
async def post_video_frame(caller: ApiCaller, body: FrameBody) -> Response:
    """Save the still of a video at `at_seconds` to the media library as an image (PNG; a JPEG past 8 MB), e.g. a
    start frame for the next AI video. Free, at once. `422 frame_time_out_of_range` past the video's end,
    `frame_unreadable`; `404 video_not_found`."""
    return await invoke("save_video_frame", caller, **body.model_dump(exclude_none=True))


class AudioPartBody(_Body):
    audio_id: str = Field(..., max_length=36, description="An audio file's library `asset_id` (`GET /media-library`) or a draft `media_id` (MP3, M4A, WAV or OGG).")
    start: Optional[float] = Field(None, ge=0, description="The second this part starts at. Omitted: the audio's start.")
    end: Optional[float] = Field(None, gt=0, description="The second this part ends at. Omitted: the audio's end.")


class EditAudioFileBody(_Body):
    parts: list[AudioPartBody] = Field(..., min_length=1, max_length=MAX_AUDIO_PARTS, description="The new audio's parts, in order: whole files, or ranges of them.")
    length: Optional[float] = Field(None, gt=0, le=MAX_AUDIO_SECONDS, description="The new audio's length in seconds: shorter parts repeat to it, longer ones are cut. Omitted: the parts' own.")
    fade_in: Optional[float] = Field(None, ge=0, le=60, description="Seconds it fades in over.")
    fade_out: Optional[float] = Field(None, ge=0, le=60, description="Seconds it fades out over.")
    folder: Optional[str] = Field(None, max_length=100, description="A media library folder (id or name, or `root`). Omitted: the first audio's own folder, else where new files land.")


class AudioEditAnswer(Answer):
    asset: Optional[dict[str, Any]] = Field(None, description="The new library file (an MP3), as `GET /media-library` lists it. Its `asset_id` is what `audio.audio_id` of `POST /videos/edit` takes.")
    duplicate: Optional[bool] = Field(None, description="The same edit was made before: that file.")
    seconds: Optional[float] = Field(None, description="The new audio's length.")


@router.post(
    "/audio/edit", response_model=AudioEditAnswer,
    openapi_extra=op("edit_audio", responses={"429": {
        "description": "No room in the media library (`media_library_full`: `metric`, `current`, `limit`), "
        "or rate limit spent; see Retry-After",
        "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
    }}),
)
async def post_audio_edit(caller: ApiCaller, body: EditAudioFileBody) -> Response:
    """Trim, cut, join or loop audio: a new MP3 in the media library made of `parts`, in order; the originals stay.
    Keep 10-20 s `[{"audio_id": "A", "start": 10, "end": 20}]`; cut 5-8 s out
    `[{"audio_id": "A", "end": 5}, {"audio_id": "A", "start": 8}]`; join `[{"audio_id": "A"}, {"audio_id": "B"}]`;
    make 30 s of a short one with `length: 30`. Free, at once: up to 10 minutes of sound, the files up to 100 MB
    together. `422 audio_range_invalid` (with `part` and `seconds`), `audio_edit_nothing`, `audio_too_long`,
    `audio_too_large`, `audio_unreadable`; `503 audio_edit_busy`: again after `retry_after` seconds."""
    return await invoke("edit_audio", caller, **body.model_dump(exclude_none=True))


@router.get(
    "/videos/{generation_id}", response_model=VideoAnswer,
    openapi_extra=op("get_video_generation", errors=(404,)),
)
async def get_video(
    caller: ApiCaller,
    generation_id: Annotated[str, Path(max_length=36)],
    wait_s: Annotated[Optional[int], Query(
        ge=0, le=READ_WAIT_MAX,
        description=f"Seconds to wait while it is pending, 0-{READ_WAIT_MAX} (default 15).",
    )] = None,
) -> Response:
    """One AI video's result: `status`, [$`credits_charged`, $]`destination` and, on
    success, `video`."""
    return await invoke("get_video_generation", caller, generation_id=generation_id, wait_s=wait_s)
