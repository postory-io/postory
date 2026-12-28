"""fal.ai's queue API, for the ByteDance video upscaler (https://fal.ai/models/fal-ai/bytedance-upscaler/
upscale/video, read 12-06; real calls 12-06, video-draft-and-upscale.md).

* :func:`upload` — a file put on fal's storage (``rest.alpha.fal.ai/storage/upload/initiate`` → PUT): a public HTTPS
  URL a provider can fetch, for storage that gives none (a local MinIO);
* :func:`submit` — ``POST https://queue.fal.run/<endpoint>``: the request id;
* :func:`status` — ``GET …/requests/<id>/status``: ``IN_QUEUE`` / ``IN_PROGRESS`` / ``COMPLETED``; once completed the
  result (``GET …/requests/<id>``): ``video.url`` and ``duration`` (the seconds billed), read as a
  :class:`generate.JobStatus` with its cost (``duration`` × the upscaler's rate — fal returns no price);
* :func:`download` — the result's bytes from fal's CDN (``*.fal.media`` only; no key is sent there).

On a development stack with a media stand-in (``ai_access.media_standin``) all four go to its address instead.

Auth is ``Authorization: Key <FAL_KEY>``. Every failure is a :class:`generate.VideoFailure` read from the HTTP status:
401 / 403 / 402 ``provider_unavailable`` (our key), 422 / other 4xx ``request_rejected``, 408 / 504
``timeout``, 429 / 5xx / network ``provider_error``; a completed request with an ``error`` or no video
``provider_failed``.
"""

from __future__ import annotations

import json
import logging
import os
import time
from decimal import Decimal
from typing import Optional
from urllib.parse import quote, urlparse

import httpx

from app.services import ai_access
from app.services.videos.generate import (
    COMPLETED,
    FAILED,
    IN_PROGRESS,
    PENDING,
    PROVIDER_UNAVAILABLE,
    JobStatus,
    VideoFailure,
)

logger = logging.getLogger(__name__)

STORAGE_URL = "https://rest.alpha.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3"
TIMEOUT_S = 60.0
UPLOAD_TIMEOUT_S = 180.0
DOWNLOAD_READ_TIMEOUT_S = 60.0
DOWNLOAD_DEADLINE_S = 180.0
MAX_VIDEO_BYTES = 300 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
#: The hosts a result is fetched from (fal's CDN).
RESULT_HOST_SUFFIX = ".fal.media"
#: fal's queue states, read as ours.
_STATES = {"IN_QUEUE": PENDING, "IN_PROGRESS": IN_PROGRESS, "COMPLETED": COMPLETED}


def _access() -> ai_access.Access:
    access = ai_access.fal()
    if access is None:
        logger.error("AI video: FAL_KEY is not set", extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure(PROVIDER_UNAVAILABLE)
    return access


def failure_for(status: int) -> str:
    if status in (401, 402, 403):
        return PROVIDER_UNAVAILABLE
    if status in (408, 504):
        return "timeout"
    if status == 429 or status >= 500:
        return "provider_error"
    return "request_rejected"


def _fail(what: str, response: httpx.Response) -> VideoFailure:
    code = failure_for(response.status_code)
    log = logger.error if code in ("provider_error", PROVIDER_UNAVAILABLE, "request_rejected") else logger.info
    log("AI video: fal answered %s to %s: %s", response.status_code, what, response.text[:300],
        extra={"failure_kind": "ai_video_provider", "status": response.status_code})
    return VideoFailure(code)


def _call(method: str, url: str, *, what: str, client: Optional[httpx.Client] = None, key: Optional[str] = None,
          **kwargs) -> dict:
    headers = {"Authorization": f"Key {key or _access().key}", **ai_access.media_headers()}
    own = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(TIMEOUT_S, connect=10.0))
    try:
        response = http.request(method, url, headers=headers, timeout=httpx.Timeout(TIMEOUT_S, connect=10.0),
                                follow_redirects=False, **kwargs)
    except httpx.TimeoutException:
        raise VideoFailure("timeout") from None
    except httpx.HTTPError:
        logger.error("AI video: fal unreachable (%s)", what, exc_info=True, extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure("provider_error") from None
    finally:
        if own:
            http.close()
    if not 200 <= response.status_code < 300:
        raise _fail(what, response)
    try:
        payload = json.loads(response.content[:MAX_JSON_BYTES])
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        logger.error("AI video: fal's answer to %s is no JSON object", what, extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure("provider_error")
    return payload


def upload(path: str, content_type: str = "video/mp4", *, client: Optional[httpx.Client] = None) -> str:
    """The file at ``path`` on fal's storage, by this server's own fal key: its public HTTPS URL. Through Postory
    Cloud a file goes up by ``ai_access.cloud_file`` instead (``references.hosted``)."""
    from app.config import settings

    standin = ai_access.media_standin()
    if not settings.fal_key and not standin:
        logger.error("AI video: FAL_KEY is not set for a file fal's storage", extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure(PROVIDER_UNAVAILABLE)
    slot = _call("POST", f"{standin}/storage/upload/initiate" if standin else STORAGE_URL, what="upload",
                 client=client, key=settings.fal_key or "stand-in",
                 json={"content_type": content_type, "file_name": os.path.basename(path)})
    upload_url, file_url = slot.get("upload_url"), slot.get("file_url")
    if not isinstance(upload_url, str) or not isinstance(file_url, str) \
            or not (file_url.startswith("https://") or _from_standin(file_url)):
        logger.error("AI video: fal gave no upload slot", extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure("provider_error")
    own = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(UPLOAD_TIMEOUT_S, connect=10.0))
    try:
        with open(path, "rb") as fh:
            put = http.put(upload_url, content=fh.read(), headers={"Content-Type": content_type},
                           timeout=httpx.Timeout(UPLOAD_TIMEOUT_S, connect=10.0))
    except httpx.TimeoutException:
        raise VideoFailure("timeout") from None
    except httpx.HTTPError:
        logger.error("AI video: fal upload failed", exc_info=True, extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure("provider_error") from None
    finally:
        if own:
            http.close()
    if not 200 <= put.status_code < 300:
        raise _fail("upload PUT", put)
    return file_url


def submit(endpoint: str, body: dict, *, client: Optional[httpx.Client] = None) -> str:
    """Queue one request on ``endpoint`` (``fal-ai/bytedance-upscaler/upscale/video``); its request id."""
    payload = _call("POST", f"{_access().url}/{endpoint}", what="submit", client=client, json=body)
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        logger.error("AI video: fal gave no request id", extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure("provider_error")
    return request_id


def _app(endpoint: str) -> str:
    """The queue's app path for status and result: the endpoint's first two parts (``fal-ai/bytedance-upscaler``)."""
    return "/".join(endpoint.split("/")[:2])


def status(endpoint: str, request_id: str, rate: Decimal, *, client: Optional[httpx.Client] = None) -> JobStatus:
    """The request's state now; once completed, its result as the job's content URL and its cost (``duration``
    billed × ``rate`` USD per second)."""
    base = f"{_access().url}/{_app(endpoint)}/requests/{quote(request_id, safe='')}"
    payload = _call("GET", f"{base}/status", what="status", client=client)
    state = _STATES.get(payload.get("status"))
    if state is None:
        logger.error("AI video: fal status %r unknown", payload.get("status"), extra={"failure_kind": "ai_video_provider"})
        raise VideoFailure("provider_error")
    if state != COMPLETED:
        return JobStatus(status=state, error=None, cost=None, content_url=None)
    if payload.get("error"):
        return JobStatus(status=FAILED, error=str(payload.get("error"))[:500], cost=None, content_url=None)
    try:
        result = _call("GET", base, what="result", client=client)
    except VideoFailure as failure:
        # A completed request whose result fal answers with a 4xx (422: the input it refused) never turns into a
        # video: it fails now, never read again until the poll's deadline (~9 min of 422s).
        if failure.code != "request_rejected":
            raise
        return JobStatus(status=FAILED, error="fal rejected the request", cost=None, content_url=None,
                         code="request_rejected")
    video = result.get("video") if isinstance(result.get("video"), dict) else {}
    url = video.get("url")
    if not isinstance(url, str) or not _fal_host(url):
        return JobStatus(status=FAILED, error="fal returned no video", cost=None, content_url=None)
    seconds = result.get("duration")
    cost = None
    if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0:
        cost = (Decimal(str(seconds)) * rate).quantize(Decimal("0.000001"))
    return JobStatus(status=COMPLETED, error=None, cost=cost, content_url=url)


def _from_standin(url: str) -> bool:
    standin = ai_access.media_standin()
    return standin is not None and url.startswith(f"{standin}/files/")


def _fal_host(url: str) -> bool:
    if _from_standin(url):
        return True
    parsed = urlparse(url)
    return parsed.scheme == "https" and bool(parsed.hostname) and parsed.hostname.endswith(RESULT_HOST_SUFFIX)


def download(url: str, dest_path: str, max_bytes: int = MAX_VIDEO_BYTES, *,
             client: Optional[httpx.Client] = None) -> int:
    """Stream the result into ``dest_path`` (fal's CDN only, no key sent); the bytes written. Over ``max_bytes``
    ``video_too_large``, past :data:`DOWNLOAD_DEADLINE_S` ``timeout``; a failure leaves no file of ours."""
    if not _fal_host(url):
        raise VideoFailure("provider_error")
    deadline = time.monotonic() + DOWNLOAD_DEADLINE_S
    timeout = httpx.Timeout(DOWNLOAD_READ_TIMEOUT_S, connect=10.0)
    own = client is None
    http = client or httpx.Client(timeout=timeout)
    written, opened = 0, False
    try:
        with http.stream("GET", url, timeout=timeout, follow_redirects=False) as response:
            if response.status_code != 200:
                response.read()
                raise _fail("download", response)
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
            raise VideoFailure("provider_error")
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
            logger.error("AI video: fal download failed", exc_info=True, extra={"failure_kind": "ai_video_provider"})
            raise VideoFailure("provider_error") from None
        raise
    finally:
        if own:
            http.close()


__all__ = ["download", "failure_for", "status", "submit", "upload"]
