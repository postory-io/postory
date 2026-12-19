"""A public YouTube video as notes, by documented routes only.

The video is watched by Google's Gemini API from its URL (``file_data.file_uri``) and comes
back as notes; its title comes from YouTube's public oEmbed endpoint. No page of YouTube, no
caption track and no undocumented endpoint is ever fetched (YouTube API Services Developer
Policies III.E.6 and III.D.7). One route only: a second one has no measured bound on cost and time.

The video is read in parts (``youtube_parts``), all at once: for each, one call takes notes on that stretch
and a second one listens to it again and corrects them. Every call names the same URL
and its own stretch; nothing is downloaded or cut.

Measured 2026-12-01 (gemini-3.5-flash-lite, low media resolution, one frame per 10 s; notes at LOW thinking,
the check at MEDIUM up to 15 min, else LOW): 14 min in 8.8 s, 58.8k + 7.2k tokens, $0.036; 20 min in 6.6 s,
$0.033; 1 h in 7.2 s, 250k + 5.3k tokens, $0.088. A video past an hour is refused before it is read
(``readable_seconds``).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.agents.tools.link_tools.youtube_parts import (
    NOTES_INSTRUCTION, OVERLAP_S, Part, check_ask, check_thinking, join_parts, least_lines, lines_of, notes_ask,
    parts_of,
)
from app.plans import YOUTUBE_MAX_SECONDS
from app.services.llm import gemini_media

logger = logging.getLogger(__name__)

MODEL = gemini_media.MODEL
PURPOSE = "youtube_video_notes"
CHECK_PURPOSE = "youtube_video_check"
#: A part's notes or its check, thinking included; an answer this long is a runaway repetition.
MAX_OUTPUT_TOKENS = 8192

#: A longer video is not read (``readable_seconds``): its price and time grow with its length. A few
#: seconds over are the count's own error.
READ_CAP_S = YOUTUBE_MAX_SECONDS
LENGTH_TOLERANCE_S = 5
FRAMES_PER_S = 0.1
#: The length is counted before the read by the Gemini API's token count, which bills nothing ("Requests to
#: the GetTokens API are not billed", aistudio.google.com/docs/billing): sound is 32 tokens a
#: second and a frame 68 to 71 (ten videos of 3:33 to 31 h), so a count with one frame gives the sound's length to the second (3:33, 14:04,
#: 20:04 and 4:26:52 read exactly) and the count at 0.1 frames a second that of a video with none.
COUNT_FPS = 0.0001
SOUND_TOKENS_PER_S = 32
FRAME_TOKENS = 71  # the most a frame takes: the frames never count longer than the video is
#: Both counts, a second try included.
COUNT_DEADLINE_S = 8.0
COUNT_TIMEOUT_S = 3.5
#: The whole read: every part's notes and check, a retry included. The turn's bound
#: (``context.YOUTUBE_EXTRACT_TIMEOUT_S``) is above it, so this reader's own sentence answers first.
DEADLINE_S = 45.0
CALL_TIMEOUT_S = 20.0
#: A failed call is asked again only with this much left.
RETRY_ROOM_S = 8.0
RETRY_WAIT_S = 1.0
OEMBED_TIMEOUT_S = 10.0
#: How long a read waits for the title it gives the model.
TITLE_WAIT_S = 2.0

# Why a video could not be read (``YouTubeReadError.code``).
UNAVAILABLE = "video_unavailable"
NO_NOTES = "video_no_notes"
TIMEOUT = "video_timeout"
ROUTE_DOWN = "video_route_down"
#: The video is longer than :data:`READ_CAP_S`: not read, nothing charged.
TOO_LONG = "video_too_long"
#: A YouTube link that is not one video (a channel, a playlist, a search, a short link to one).
NOT_A_VIDEO = "youtube_not_a_video"

#: What the user reads, by code (localized later by finalize's localize_reply).
YOUTUBE_ERRORS = {
    UNAVAILABLE: (
        "I couldn't open that YouTube video. It may be private, unlisted, live, age-restricted, "
        "limited to some regions, or removed. Try another link, or paste the text here and I'll "
        "work from it."
    ),
    NO_NOTES: (
        "I couldn't get anything to write from out of that YouTube video. Try another link, or "
        "paste the text here and I'll work from it."
    ),
    TIMEOUT: (
        "Reading that YouTube video took too long. Try a shorter one, or paste the text here and "
        "I'll work from it."
    ),
    ROUTE_DOWN: (
        "I can't read YouTube videos right now. Try again later, or paste the text here and I'll "
        "work from it."
    ),
    TOO_LONG: (
        f"That YouTube video is longer than {READ_CAP_S // 60} minutes, so I didn't read it and nothing was "
        "charged for it. Send a shorter one, or paste the text here and I'll work from it."
    ),
    NOT_A_VIDEO: (
        "I can read a single YouTube video link, not a channel, playlist, search or short link. "
        "Send the video's own link, or paste the text here and I'll work from it."
    ),
}


class YouTubeReadError(Exception):
    """The video was not read: ``code`` is a key of :data:`YOUTUBE_ERRORS`; ``misconfigured``:
    the key or the project refused it (an alarm), not the video or a passing outage."""

    def __init__(self, code: str, detail: str = "", *, misconfigured: bool = False) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.misconfigured = misconfigured


@dataclass(frozen=True)
class VideoNotes:
    text: str


async def fetch_youtube_title(video_id: str) -> str | None:
    """The video's title from YouTube's public oEmbed endpoint (no API key needed)."""
    url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
    try:
        async with httpx.AsyncClient(timeout=OEMBED_TIMEOUT_S) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.json().get("title")
    except Exception as e:
        logger.warning(f"[YT_TITLE] Failed to fetch title for {video_id}: {e}")
        return None


@dataclass(frozen=True)
class Ask:
    """One Gemini call on one part: what it watches, what it is asked, how it thinks, what it is logged as."""

    video_id: str
    part: Part
    text: str
    thinking: str
    purpose: str


def _contents(ask: Ask):
    from google.genai import types

    return types.Content(role="user", parts=[
        types.Part(
            file_data=types.FileData(file_uri=f"https://www.youtube.com/watch?v={ask.video_id}"),
            # Google reads and bills this stretch alone.
            video_metadata=types.VideoMetadata(
                fps=FRAMES_PER_S,
                start_offset=f"{max(0, ask.part.start - OVERLAP_S)}s",
                end_offset=f"{ask.part.end + OVERLAP_S}s",
            ),
        ),
        types.Part(text=ask.text),
    ])


def _config(ask: Ask):
    from google.genai import types

    return types.GenerateContentConfig(
        system_instruction=NOTES_INSTRUCTION,
        max_output_tokens=MAX_OUTPUT_TOKENS,
        media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW,
        thinking_config=types.ThinkingConfig(thinking_level=ask.thinking),
    )


async def _count(video_id: str, fps: float) -> int:
    """The video's tokens at ``fps``, its sound and frames together (no model runs)."""
    from google.genai import types

    contents = types.Content(role="user", parts=[types.Part(
        file_data=types.FileData(file_uri=f"https://www.youtube.com/watch?v={video_id}"),
        video_metadata=types.VideoMetadata(fps=fps),
    )])
    async with gemini_media.client(COUNT_TIMEOUT_S).aio as aclient:
        counted = await aclient.models.count_tokens(model=MODEL, contents=contents)
    return int(counted.total_tokens or 0)


def length_of(one_frame: int, framed: int) -> int:
    """Whole seconds from the two counts: the sound's, unless the frames run past it by more than their
    own step (a video with no sound, or sound on part of it)."""
    sound = max(0, one_frame - FRAME_TOKENS) / SOUND_TOKENS_PER_S
    frames = max(0, framed - one_frame) / FRAME_TOKENS / FRAMES_PER_S
    return int(frames if frames > sound + 1 / FRAMES_PER_S else sound)


async def readable_seconds(video_id: str) -> int:
    """The video's length, for its price; asked once more on a failure. Raises ``YouTubeReadError``: no
    length (nothing is read then) or :data:`TOO_LONG`."""
    from google.genai import errors

    from app.config import settings

    if not settings.gemini_api_key:
        raise YouTubeReadError(ROUTE_DOWN, "GEMINI_API_KEY is not set", misconfigured=True)
    failed: Optional[YouTubeReadError] = None
    started = time.monotonic()
    for _attempt in (1, 2):
        try:
            async with asyncio.timeout(max(0.1, COUNT_DEADLINE_S - (time.monotonic() - started))):
                one_frame, framed = await asyncio.gather(
                    _count(video_id, COUNT_FPS), _count(video_id, FRAMES_PER_S))
            seconds = length_of(one_frame, framed)
            if seconds <= 0:
                raise YouTubeReadError(UNAVAILABLE, f"no length ({one_frame}, {framed} tokens)")
            break
        except errors.APIError as exc:
            failed = _api_error(exc)
            if failed.code == NO_NOTES:  # no such video, a private or a live one: the count takes no other argument
                failed = YouTubeReadError(UNAVAILABLE, failed.detail)
        except YouTubeReadError as exc:
            failed = exc
        except (TimeoutError, httpx.TimeoutException) as exc:
            failed = YouTubeReadError(ROUTE_DOWN, f"count {type(exc).__name__}")
        except Exception as exc:  # the transport: no answer from the route
            failed = YouTubeReadError(ROUTE_DOWN, f"count {type(exc).__name__}")
    else:
        raise failed
    logger.info("[YT_VIDEO] %s: %d s long", video_id, seconds)
    if seconds > READ_CAP_S + LENGTH_TOLERANCE_S:
        raise YouTubeReadError(TOO_LONG, f"{seconds} s")
    return seconds


async def _generate(aclient: Any, ask: Ask) -> Any:
    """One Gemini call."""
    return await aclient.models.generate_content(model=MODEL, contents=_contents(ask), config=_config(ask))


def _api_error(exc: Any) -> YouTubeReadError:
    """A Gemini API error as the reader's own (``gemini_media.error_kind``)."""
    kind, detail = gemini_media.error_kind(exc)
    code = {gemini_media.TIMEOUT: TIMEOUT, gemini_media.UNAVAILABLE: UNAVAILABLE, gemini_media.REFUSED: NO_NOTES}
    return YouTubeReadError(code.get(kind, ROUTE_DOWN), detail, misconfigured=kind == gemini_media.MISCONFIGURED)


def _modality_tokens(usage: Any) -> dict[str, int]:
    """The prompt's tokens by modality name ("VIDEO", "AUDIO", "TEXT"); {} when not reported."""
    counts: dict[str, int] = {}
    for entry in getattr(usage, "prompt_tokens_details", None) or []:
        name = getattr(entry.modality, "value", None) or str(entry.modality)
        counts[name] = counts.get(name, 0) + (entry.token_count or 0)
    return counts


def _text(response: Any) -> str:
    """The answer's notes, or why it holds none (by ``finish_reason`` and usage, never its words)."""
    from google.genai import types

    candidate = next(iter(response.candidates or []), None)
    finish = getattr(candidate, "finish_reason", None)
    parts = (candidate.content.parts if candidate and candidate.content else None) or []
    text = "".join(p.text for p in parts if p.text and not p.thought)
    if finish != types.FinishReason.STOP or not lines_of(text):
        blocked = getattr(getattr(response, "prompt_feedback", None), "block_reason", None)
        raise YouTubeReadError(NO_NOTES, f"finish={finish} block={blocked} chars={len(text)}")
    tokens = _modality_tokens(response.usage_metadata)
    if tokens and not tokens.get("VIDEO", 0):
        # No frame reached the model: whatever it wrote is not from the video.
        raise YouTubeReadError(NO_NOTES, "no video tokens")
    return text


async def _answer(aclient: Any, ask: Ask, deadline: float, *, at_least: int = 1, thin_ok: bool = False) -> str:
    """The call's notes, ``at_least`` so many lines; asked once more when that may help and the deadline
    leaves room. ``thin_ok``: when no answer reaches ``at_least``, the longest one is kept rather than none.
    Raises ``YouTubeReadError``."""
    from google.genai import errors

    thin = ""
    for attempt in (1, 2):
        started = time.monotonic()
        again = True
        try:
            async with asyncio.timeout(max(0.0, min(CALL_TIMEOUT_S, deadline - started))):
                response = await _generate(aclient, ask)
            gemini_media.track(
                ask.purpose, ask.thinking, response.usage_metadata, int((time.monotonic() - started) * 1000))
            text = _text(response)
            if len(lines_of(text)) < at_least:
                thin = max(thin, text, key=lambda t: len(lines_of(t)))
                raise YouTubeReadError(NO_NOTES, f"fewer than {at_least} lines")
            return text
        except errors.APIError as exc:
            failed, again = _api_error(exc), gemini_media.passing(exc)
        except YouTubeReadError as exc:
            failed = exc
        except (TimeoutError, httpx.TimeoutException) as exc:
            failed = YouTubeReadError(TIMEOUT, type(exc).__name__)
        except Exception as exc:  # the transport: no answer from the route
            failed = YouTubeReadError(ROUTE_DOWN, type(exc).__name__)
        if attempt == 2 or not again or deadline - time.monotonic() < RETRY_ROOM_S:
            if thin_ok and thin:
                return thin
            raise failed
        logger.warning("[YT_VIDEO] %s %s %s: %s, asking again", ask.video_id, ask.part.range, ask.purpose, failed)
        await asyncio.sleep(RETRY_WAIT_S)


async def _read_part(
    aclient: Any, video_id: str, part: Part, count: int, seconds: int, title: Optional[str], deadline: float,
) -> tuple[str, bool]:
    """The part's notes and whether they were checked: its check failing costs only the check."""
    asked = Ask(video_id, part, notes_ask(part, count, title), "LOW", PURPOSE)
    notes = await _answer(aclient, asked, deadline, at_least=least_lines(part, count), thin_ok=True)
    check = Ask(video_id, part, check_ask(part, count, notes, title), check_thinking(seconds), CHECK_PURPOSE)
    try:
        # A check drops a wrong line, never most of them: an answer that short is not the notes.
        return await _answer(aclient, check, deadline, at_least=(len(lines_of(notes)) + 1) // 2), True
    except YouTubeReadError as exc:
        logger.warning("[YT_VIDEO] %s %s: its notes stay unchecked (%s)", video_id, part.range, exc)
        return notes, False


async def read_youtube_video(video_id: str, seconds: int, title: Optional[str] = None) -> VideoNotes:
    """Notes on a public video of ``seconds`` (``readable_seconds``), its parts read at once inside
    :data:`DEADLINE_S`: every part's notes, or none.

    Raises ``YouTubeReadError``. A part that fails, or a cancel, closes every call.
    """
    from app.config import settings

    if not settings.gemini_api_key:
        raise YouTubeReadError(ROUTE_DOWN, "GEMINI_API_KEY is not set", misconfigured=True)
    started = time.monotonic()
    parts = parts_of(seconds)
    try:
        async with gemini_media.client(DEADLINE_S).aio as aclient, asyncio.TaskGroup() as group:
            reads = [
                group.create_task(
                    _read_part(aclient, video_id, part, len(parts), seconds, title, started + DEADLINE_S))
                for part in parts
            ]
    except ExceptionGroup as failed:
        raise failed.exceptions[0] from failed
    notes, checked = zip(*(read.result() for read in reads))
    text = join_parts(parts, notes)
    logger.info(
        "[YT_VIDEO] %s: %d s in %d parts (%d checked), %d chars of notes in %d ms",
        video_id, seconds, len(parts), sum(checked), len(text), int((time.monotonic() - started) * 1000),
    )
    return VideoNotes(text=text)
