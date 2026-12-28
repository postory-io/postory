"""One AI video from OpenRouter's video API: the request, the job's status, the download,
and the failure codes (https://openrouter.ai/docs/api_reference/videos, read 2026-12-02).

* :func:`submit` — ``POST /videos`` (:func:`request_body`), returns the job id;
* :func:`status` — ``GET /videos/{id}``: pending / in_progress / completed / failed /
  cancelled / expired, ``usage.cost`` and the content URL once completed;
* :func:`download` — the video's bytes streamed into a file with the key, at most
  :data:`MAX_VIDEO_BYTES` within :data:`DOWNLOAD_DEADLINE_S`; only from our OpenRouter
  origin (the key is never sent elsewhere).

A ``4xx`` from submit is not billed; a ``5xx`` (or no answer) may still have started a
paid job, so the caller never blindly resubmits it. A job is billed only when it completes.

Every failure is a :class:`VideoFailure` with a code read from structured fields (
the HTTP status, ``error.code``, ``error.metadata.provider_error_code``,
``error.metadata.scope``):

* ``provider_unavailable`` — our key is missing, invalid (401) or cannot pay (402, or
  the 403 with ``scope`` ``key_limit``): the user's request was never judged;
* ``refused_by_provider`` — OpenRouter's moderation 403, a provider's content-policy
  code (``…SensitiveContentDetected`` / ``…PolicyViolation``), or Seedance's copyright
  sentence on its sound or picture (:data:`COPYRIGHT_MESSAGE`, a 4xx or a failed job; no code);
* ``output_flagged`` — Seedance made the clip and its own check then held back the sound or picture
  (:data:`OUTPUT_FLAGGED_MESSAGES`; no code): the same request may pass on another try;
* ``real_person_refused`` — Seedance's 400 for a photo of a real person
  (:data:`REAL_PERSON_MESSAGE`; it carries no code);
* ``timeout`` — a 408 / 504, or no answer in time;
* ``request_rejected`` — any other 4xx (a value the model does not take);
* ``provider_error`` — a 5xx, a 429, a network failure, an answer we cannot read;
* ``provider_failed`` — the job ended ``failed``, ``cancelled`` or ``expired``
  (:attr:`JobStatus.failure`);
* ``video_too_large`` — the download passed its cap.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional, Sequence
from urllib.parse import quote

import httpx

from app.config import settings
from app.services import ai_access
from app.services.images.generate import _POLICY_CODE_MARKS, BLOCKED_MESSAGE
from app.services.llm import openrouter_limit
from app.services.videos.models import VideoModel

logger = logging.getLogger(__name__)

#: Status calls, connect to last byte.
TIMEOUT_S = 60.0
#: The submit's own read limit: OpenRouter answers a submit only once it has fetched
#: the job's photos and voice sample; usually 10-30 s, but a Seedance part with three files went past 60 s and closed
#: as a timeout that is never retried (recovery.py). The task's hard limit (630 s) still covers the writer and frames.
SUBMIT_TIMEOUT_S = 150.0
#: Between two chunks of a download.
DOWNLOAD_READ_TIMEOUT_S = 60.0
#: The whole download, first byte to last (under the task's 240 s soft limit).
DOWNLOAD_DEADLINE_S = 180.0
#: The most a downloaded clip may weigh.
MAX_VIDEO_BYTES = 300 * 1024 * 1024
#: The most a JSON answer may hold.
MAX_JSON_BYTES = 1024 * 1024

#: The sentence OpenRouter passes from Seedance (a 400 with no code) when a photo may show a
#: real person: "… may contain real person. To use a face, generate it with …" (
#: a real call 2026-12-02). Lets a fixed provider message with no code be matched.
REAL_PERSON_MESSAGE = "may contain real person"
#: The sentence Seedance's job (or a 4xx at submit) ends with when what it made may hold
#: copyrighted material: "The request failed because the output audio may be related to
#: copyright restrictions. Request id: …" (no code; a real call 2026-12-02), and
#: the same with "output video" for its picture (two real jobs 2026-12-07, a photoreal scene of
#: two made-up people with no reference). A content-policy refusal, not a provider fault.
#: Lets a fixed provider message with no code be matched.
COPYRIGHT_MESSAGE = "may be related to copyright restrictions"
#: The sentence a Seedance job ends with when its check holds back what it just made: "The request failed because the
#: output audio may contain sensitive information. Request id: …" (no code; a real job 2026-12-12, a plant shop's
#: friendly invitation). It judges the take, not the request, so the advice is to try again.
#: Lets a fixed provider message with no code be matched.
OUTPUT_FLAGGED_MESSAGES = ("output audio may contain sensitive information",
                           "output video may contain sensitive information")

#: Alibaba's codes for a content check that refused the words, the photos or the clip (Model Studio's error codes,
#: read 2026-12-13), passed as ``provider_error_code``.
ALIBABA_POLICY_CODES = ("DataInspectionFailed", "data_inspection_failed", "IPInfringementSuspect")

PENDING = "pending"
IN_PROGRESS = "in_progress"
COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"
EXPIRED = "expired"
STATUSES = (PENDING, IN_PROGRESS, COMPLETED, FAILED, CANCELLED, EXPIRED)
#: The job will not move again.
TERMINAL = (COMPLETED, FAILED, CANCELLED, EXPIRED)

PROVIDER_UNAVAILABLE = "provider_unavailable"


class VideoFailure(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class JobStatus:
    status: str
    #: The job's ``error`` (failed / cancelled / expired), as OpenRouter wrote it.
    error: Optional[str]
    #: ``usage.cost`` in USD (a completed job), None when absent.
    cost: Optional[Decimal]
    #: Where the video is fetched from (``unsigned_urls[0]``) once completed.
    content_url: Optional[str]
    #: A failed job's code as its source gave it (a subscription's, ``videos.subscription``); None: read from
    #: ``error``.
    code: Optional[str] = None
    #: A long upscale's finished parts in order, ``(job id, content url)`` (``videos.upscale_parts``); else empty.
    parts: tuple = ()

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL

    @property
    def failure(self) -> Optional[str]:
        """The failure code of a job that ended without a video; None otherwise."""
        if self.status not in (FAILED, CANCELLED, EXPIRED):
            return None
        if self.code:
            return self.code
        said = (self.error or "").lower()
        if REAL_PERSON_MESSAGE in said:
            return "real_person_refused"
        if COPYRIGHT_MESSAGE in said:
            return "refused_by_provider"
        if any(sentence in said for sentence in OUTPUT_FLAGGED_MESSAGES):
            return "output_flagged"
        return "provider_failed"


def request_body(
    model: VideoModel, *, prompt: str, aspect: str, seconds: int, resolution: str, sound: bool,
    frames: Sequence[tuple[str, str]] = (), references: Sequence[str] = (), photos: Sequence[str] = (),
    audios: Sequence[str] = (), extend: bool = False,
) -> dict:
    """The ``POST /videos`` body. ``frames``: ``(frame_type, data_url)`` pairs (``first_frame``
    / ``last_frame``); ``references``: reference videos' HTTPS URLs (``input_references``
    ``video_url``; OpenRouter refuses any other URL, a data URL too — ``videos.references.urls``);
    ``photos``: reference photos' data URLs (``input_references`` ``image_url``, before the videos:
    what the clip shows); ``audios``: reference audio's HTTPS URLs (``input_references`` ``audio_url``,
    after the videos: the sound it follows);
    ``generate_audio`` only for a model whose sound is optional; the model's
    ``provider_options`` (Seedance: no watermark) as ``provider.options``. ``extend``: the clip continues reference
    video 1: no ``aspect_ratio`` (Seedance's extension keeps the input's shape and fails with one, real
    call 12-09), the card's ``continue_task`` as ``task`` and its ``continue_options`` merged into
    ``provider.options``. HappyWan's ``task: extend`` takes videos alone ("extend only supports reference_video", real
    call 12-13): beside a photo or a voice its continuation is a plain reference request, its shape named, that the
    card's ``continue_lead`` tells to extend the clip."""
    if model.subscription:  # made on the user's subscription (``videos.subscription``), never on OpenRouter
        raise ValueError(f"{model.id} is a subscription model: no OpenRouter request")
    if references and not model.takes_reference_video:
        raise ValueError(f"{model.id} takes no reference video")
    if photos and not model.takes_reference_photos:
        raise ValueError(f"{model.id} takes no reference photo")
    if audios and not model.takes_reference_audio:
        raise ValueError(f"{model.id} takes no reference audio")
    body: dict = {
        "model": model.id,
        "prompt": prompt,
        "duration": int(seconds),
        "resolution": resolution,
    }
    task = model.continue_task if extend and not photos and not audios else ""
    if not extend or (model.continue_task and not task):
        body["aspect_ratio"] = aspect
    if frames:
        body["frame_images"] = [
            {"type": "image_url", "image_url": {"url": url}, "frame_type": frame_type}
            for frame_type, url in frames
        ]
    if photos or references or audios:
        body["input_references"] = [
            *({"type": "image_url", "image_url": {"url": url}} for url in photos),
            *({"type": "video_url", "video_url": {"url": url}} for url in references),
            *({"type": "audio_url", "audio_url": {"url": url}} for url in audios),
        ]
    if model.sound == "optional":
        body["generate_audio"] = bool(sound)
    if model.provider_options:
        body["provider"] = {"options": json.loads(json.dumps(model.provider_options))}
    if extend:
        if not references:
            raise ValueError("an extension continues a reference video")
        if task:
            body["task"] = task
        if model.continue_options:
            options = body.setdefault("provider", {}).setdefault("options", {})
            for provider, extra in model.continue_options.items():
                options.setdefault(provider, {}).update(extra)
    return body


def _base() -> str:
    access = ai_access.openrouter_media()
    return access.url if access else settings.openrouter_base_url.rstrip("/")


def _headers() -> dict:
    access = ai_access.openrouter_media()
    if access is None:
        logger.error("AI video: OPENROUTER_API_KEY is not set", extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure(PROVIDER_UNAVAILABLE)
    return {"Authorization": f"Bearer {access.key}", "X-Title": "Postory", **ai_access.media_headers()}


def _error_of(payload: object) -> Optional[dict]:
    error = payload.get("error") if isinstance(payload, dict) else None
    return error if isinstance(error, dict) else None


def _policy_refused(error: Optional[dict]) -> bool:
    metadata = error.get("metadata") if isinstance(error, dict) else None
    code = metadata.get("provider_error_code") if isinstance(metadata, dict) else None
    return isinstance(code, str) and any(mark in code for mark in (*_POLICY_CODE_MARKS, *ALIBABA_POLICY_CODES))


def failure_for(status: int, error: Optional[dict]) -> str:
    """The failure code of a non-2xx answer (``error``: the body's ``error`` object)."""
    code = error.get("code") if isinstance(error, dict) else None
    if isinstance(code, int) and not isinstance(code, bool) and 400 <= code < 600:
        status = code
    if status in (401, 402) or openrouter_limit.is_key_limit(status, error):
        return PROVIDER_UNAVAILABLE
    message = error.get("message") if isinstance(error, dict) else None
    if status == 400 and isinstance(message, str) and REAL_PERSON_MESSAGE in message.lower():
        return "real_person_refused"
    # The FLUX changer and upscaler share their maker's filter with FLUX 3.1 Image (its sentence, no code).
    if 400 <= status < 500 and isinstance(message, str) and any(
            sentence in message.lower() for sentence in (COPYRIGHT_MESSAGE, BLOCKED_MESSAGE)):
        return "refused_by_provider"
    if _policy_refused(error) or status == 403:
        return "refused_by_provider"
    if status in (408, 504):
        return "timeout"
    if status == 429:  # our rate at OpenRouter, not the user's request
        return "provider_error"
    if 400 <= status < 500:
        return "request_rejected"
    return "provider_error"


def _fail(what: str, status: int, error: Optional[dict]) -> VideoFailure:
    code = failure_for(status, error)
    if code in ("provider_error", PROVIDER_UNAVAILABLE):
        logger.error(
            "AI video: OpenRouter answered %s to %s", status, what,
            extra={"failure_kind": "ai_video_provider", "status": status,
                   "key_limit": openrouter_limit.is_key_limit(status, error)},
        )
    return VideoFailure(code)


def _json(response: httpx.Response) -> object:
    try:
        return json.loads(response.content[:MAX_JSON_BYTES])
    except ValueError:
        return None


def _call(method: str, url: str, *, what: str, client: Optional[httpx.Client], read_timeout: float = TIMEOUT_S,
          **kwargs) -> object:
    """One JSON call; the parsed answer of a 2xx, else :class:`VideoFailure`."""
    headers = _headers()
    own = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(read_timeout, connect=10.0))
    try:
        response = http.request(method, url, headers=headers, timeout=httpx.Timeout(read_timeout, connect=10.0),
                                follow_redirects=False, **kwargs)
    except httpx.TimeoutException:
        raise VideoFailure("timeout") from None
    except httpx.HTTPError:
        logger.error("AI video: OpenRouter unreachable (%s)", what, exc_info=True,
                     extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure("provider_error") from None
    finally:
        if own:
            http.close()
    payload = _json(response)
    if not 200 <= response.status_code < 300:
        raise _fail(what, response.status_code, _error_of(payload))
    if not isinstance(payload, dict):
        raise _fail(what, 502, None)
    return payload


def submit(body: dict, *, client: Optional[httpx.Client] = None) -> str:
    """Start one job; its OpenRouter id. Never for a subscription model (``videos.subscription`` makes it)."""
    from app.services.llm.local_ai_contracts import provider_of_video

    if provider_of_video(body.get("model")):
        raise ValueError(f"{body.get('model')} is a subscription model: no OpenRouter request")
    payload = _call("POST", f"{_base()}/videos", what="submit", client=client, read_timeout=SUBMIT_TIMEOUT_S, json=body)
    error = _error_of(payload)
    if error is not None:  # an error delivered with a 2xx
        raise _fail("submit", 502, error)
    job_id = payload.get("id")
    if not isinstance(job_id, str) or not job_id:
        raise _fail("submit (no job id)", 502, None)
    return job_id


def _cost(payload: dict) -> Optional[Decimal]:
    usage = payload.get("usage")
    raw = usage.get("cost") if isinstance(usage, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        cost = Decimal(str(raw))
    except InvalidOperation:
        return None
    return cost if cost.is_finite() and cost >= 0 else None


def _job_url(job_id: str) -> str:
    return f"{_base()}/videos/{quote(job_id, safe='')}"


def status(job_id: str, *, client: Optional[httpx.Client] = None) -> JobStatus:
    """The job's state now."""
    payload = _call("GET", _job_url(job_id), what="status", client=client)
    state = payload.get("status")
    if state not in STATUSES:
        raise _fail(f"status (unknown {state!r})", 502, None)
    raw_error = payload.get("error")
    if isinstance(raw_error, dict):
        raw_error = raw_error.get("message") or json.dumps(raw_error)
    error = str(raw_error) if raw_error else None
    urls = payload.get("unsigned_urls")
    content_url = urls[0] if isinstance(urls, list) and urls and isinstance(urls[0], str) else None
    return JobStatus(status=state, error=error, cost=_cost(payload), content_url=content_url)


def content_url_for(job_id: str, url: Optional[str] = None) -> str:
    """The URL the video is fetched from: the job's ``unsigned_urls`` entry when it is on our
    OpenRouter origin (it carries the job's host and index), else the job's first output."""
    if url and url.startswith(f"{_base()}/videos/"):
        return url
    return f"{_job_url(job_id)}/content?index=0"


def download(
    job_id: str, dest_path: str, max_bytes: int = MAX_VIDEO_BYTES, *, url: Optional[str] = None,
    client: Optional[httpx.Client] = None,
) -> int:
    """Stream the job's video into ``dest_path``; the bytes written. Over ``max_bytes`` →
    ``video_too_large``, past :data:`DOWNLOAD_DEADLINE_S` → ``timeout`` (the partial file
    removed); a failure leaves no file of ours."""
    headers = _headers()
    deadline = time.monotonic() + DOWNLOAD_DEADLINE_S
    target = content_url_for(job_id, url)
    own = client is None
    timeout = httpx.Timeout(DOWNLOAD_READ_TIMEOUT_S, connect=10.0)
    http = client or httpx.Client(timeout=timeout)
    written = 0
    opened = False
    try:
        with http.stream("GET", target, headers=headers, timeout=timeout, follow_redirects=False) as response:
            if response.status_code != 200:
                response.read()
                raise _fail("download", response.status_code, _error_of(_json(response)))
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise VideoFailure("video_too_large")
            opened = True
            with open(dest_path, "wb") as out:
                for chunk in response.iter_bytes():
                    written += len(chunk)
                    if written > max_bytes:
                        raise VideoFailure("video_too_large")
                    if time.monotonic() > deadline:
                        raise VideoFailure("timeout")
                    out.write(chunk)
        if written == 0:
            raise _fail("download (empty)", 502, None)
        return written
    except BaseException as exc:
        if opened:
            try:
                os.remove(dest_path)
            except FileNotFoundError:
                pass
        if isinstance(exc, httpx.TimeoutException):
            raise VideoFailure("timeout") from None
        if isinstance(exc, httpx.HTTPError):
            logger.error("AI video: download failed", exc_info=True, extra={"failure_kind": "ai_video_provider"})
            raise VideoFailure("provider_error") from None
        raise
    finally:
        if own:
            http.close()
