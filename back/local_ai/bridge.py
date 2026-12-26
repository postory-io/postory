"""The bridge's HTTP contract (``local_ai/README.md``): every request a POST with the
``X-Postory-Local-AI`` header (the secret both sides hold, "1" where none is set) and a JSON body; ``/generate`` answers NDJSON lines, the last one
``done`` or ``error``."""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator, Optional

import httpx

from app.services.llm.local_ai_errors import LOGGED_OUT, READY, UNAVAILABLE, SubscriptionError
from app.services.llm.local_ai_access import allowed_providers as _allowed
from app.services.llm.local_ai_contracts import BRIDGE, PROVIDERS


def allowed_providers() -> tuple[str, ...]:
    """The allowed providers the bridge serves (an Ollama server is asked by ``local_ai/ollama.py``)."""
    return tuple(p for p in _allowed() if PROVIDERS[p].transport == BRIDGE)

logger = logging.getLogger(__name__)

STATUS_TIMEOUT = httpx.Timeout(20.0, connect=2.0)
#: The service took the request and the connection then dropped (a restart): it is no "isn't running", so these read
#: as a failed answer.
CUT = (httpx.RemoteProtocolError, httpx.ReadError)
SEARCH_TIMEOUT_S = 180.0
#: Past the bridge's own deadline (the request's ``timeout``) before this side gives up.
READ_MARGIN_S = 20.0
_STATES = (READY, LOGGED_OUT, "limited", UNAVAILABLE)
_CODES = (LOGGED_OUT, "limited", UNAVAILABLE, "bad_request", "failed")


def _headers() -> dict[str, str]:
    from app.config import settings

    return {"X-Postory-Local-AI": settings.local_ai_bridge_secret or "1"}


def _url(path: str) -> str:
    from app.config import settings

    return (settings.local_ai_bridge_url.strip() or "http://ai-bridge:8765").rstrip("/") + path


def _down(detail: str) -> dict[str, dict]:
    return {p: {"state": UNAVAILABLE, "resets_at": None, "detail": detail, "account": None} for p in allowed_providers()}


def status() -> dict[str, dict]:
    """``{provider: {state, resets_at, detail, account}}``; every provider ``unavailable`` when the
    bridge does not answer. Never raises."""
    if not allowed_providers():
        return {}
    try:
        response = httpx.post(_url("/status"), json={"providers": list(allowed_providers())}, headers=_headers(), timeout=STATUS_TIMEOUT)
        response.raise_for_status()
        providers = response.json().get("providers") or {}
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        logger.warning("[LOCAL_AI] bridge /status failed: %s", type(exc).__name__)
        return _down(f"bridge not answering ({type(exc).__name__})")
    out = {}
    for name in allowed_providers():
        row = providers.get(name) if isinstance(providers.get(name), dict) else {}
        state = row.get("state") if row.get("state") in _STATES else UNAVAILABLE
        out[name] = {"state": state, "resets_at": row.get("resets_at"), "detail": row.get("detail"),
                     "account": row.get("account") if isinstance(row.get("account"), dict) else None}
    return out


def error_from(provider: str, line: dict) -> SubscriptionError:
    """The bridge's ``error`` line (or ``/search``'s ``error`` object) as the app's error."""
    code = line.get("code") if line.get("code") in _CODES else "failed"
    return SubscriptionError(provider, code, detail=str(line.get("message") or "")[:300] or None,
                             resets_at=line.get("resets_at"))


#: ``step`` → the bridge's sign-in route.
SIGN_IN_ROUTES = {"start": "/login", "view": "/login/status", "code": "/login/code", "cancel": "/login/cancel",
                  "logout": "/logout"}
#: A logout waits for the CLI's own command and a fresh status check.
LOGOUT_TIMEOUT = httpx.Timeout(45.0, connect=2.0)


def sign_in(provider: str, step: str, code: Optional[str] = None) -> dict:
    """One step of the app's sign-in or its logout: ``{state, url, code, reason, needs_code}``. ``SubscriptionError`` for the
    bridge's refusal or no answer. Blocking."""
    body = {"provider": provider} if code is None else {"provider": provider, "code": code}
    try:
        response = httpx.post(_url(SIGN_IN_ROUTES[step]), json=body, headers=_headers(),
                              timeout=LOGOUT_TIMEOUT if step == "logout" else STATUS_TIMEOUT)
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SubscriptionError(provider, UNAVAILABLE, detail=type(exc).__name__) from exc
    if response.status_code == 404:  # a bridge built before sign-in: it needs a rebuild, as good as not running
        raise SubscriptionError(provider, UNAVAILABLE, detail="the bridge has no sign-in route")
    if response.status_code != 200 or not isinstance(data, dict) or "state" not in data:
        error = data.get("error") if isinstance(data, dict) else None
        raise error_from(provider, error if isinstance(error, dict) else {})
    return data


async def generate(body: dict[str, Any]) -> AsyncIterator[dict]:
    """``/generate``'s lines in order; the last is ``done``. A bridge error, no answer or a stream cut
    before its last line raise ``SubscriptionError``."""
    provider = body["provider"]
    timeout = httpx.Timeout(float(body.get("timeout") or 120) + READ_MARGIN_S, connect=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", _url("/generate"), json=body, headers=_headers()) as response:
                if response.status_code != 200:
                    text = (await response.aread()).decode("utf-8", "replace")[:300]
                    code = "bad_request" if 400 <= response.status_code < 500 else UNAVAILABLE
                    raise SubscriptionError(provider, code, detail=f"HTTP {response.status_code}: {text}")
                async for raw in response.aiter_lines():
                    if not raw.strip():
                        continue
                    try:
                        line = json.loads(raw)
                    except ValueError:
                        logger.warning("[LOCAL_AI] a /generate line is not JSON: %r", raw[:200])
                        continue
                    kind = line.get("type")
                    if kind == "error":
                        raise error_from(provider, line)
                    yield line
                    if kind == "done":
                        return
    except httpx.TimeoutException as exc:
        raise SubscriptionError(provider, "failed", detail=f"no answer within {timeout.read:.0f} s") from exc
    except CUT as exc:
        raise SubscriptionError(provider, "failed", detail=type(exc).__name__) from exc
    except httpx.HTTPError as exc:
        raise SubscriptionError(provider, UNAVAILABLE, detail=type(exc).__name__) from exc
    raise SubscriptionError(provider, "failed", detail="the answer ended before its last line")


async def done_line(body: dict[str, Any], on_delta=None) -> dict:
    """``/generate``'s ``done`` line; each ``text_delta`` handed to ``on_delta`` on the way."""
    async for line in generate(body):
        if line.get("type") == "text_delta" and on_delta is not None:
            on_delta(line.get("text") or "")
        elif line.get("type") == "done":
            return line
    raise SubscriptionError(body["provider"], "failed", detail="no done line")  # pragma: no cover - generate raises


async def search(provider: str, query: str) -> dict:
    """``{content, sources: [{url, title}]}``; ``SubscriptionError`` for the bridge's error or no answer."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(SEARCH_TIMEOUT_S + READ_MARGIN_S, connect=5.0)) as client:
            response = await client.post(_url("/search"), json={"provider": provider, "query": query, "timeout": SEARCH_TIMEOUT_S}, headers=_headers())
    except httpx.TimeoutException as exc:
        raise SubscriptionError(provider, "failed", detail="search: no answer in time") from exc
    except CUT as exc:
        raise SubscriptionError(provider, "failed", detail=f"search: {type(exc).__name__}") from exc
    except httpx.HTTPError as exc:
        raise SubscriptionError(provider, UNAVAILABLE, detail=type(exc).__name__) from exc
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if isinstance(data.get("error"), dict):
        raise error_from(provider, data["error"])
    if response.status_code != 200:
        code = "bad_request" if 400 <= response.status_code < 500 else UNAVAILABLE
        raise SubscriptionError(provider, code, detail=f"search: HTTP {response.status_code}")
    sources = [{"url": str(s.get("url")), "title": str(s.get("title") or "")}
               for s in data.get("sources") or [] if isinstance(s, dict) and s.get("url")]
    return {"content": str(data.get("content") or "").strip(), "sources": sources}


#: One picture takes 30-40 s on the subscription: past the bridge's own deadline before this side gives up.
IMAGE_TIMEOUT_S = 170.0
#: The bridge's own limits on ``/image`` (``local_ai/bridge/common.py``: ``IMAGE_PROMPT_MAX``, the default
#: ``LOCAL_AI_MAX_BODY_MB``), the same numbers: the longest prompt and the most photos Postory sends fit them
#: (tests on both sides).
IMAGE_PROMPT_MAX = 12000
MAX_BODY_BYTES = 64 * 1024 * 1024


def _images(images: list[tuple[str, bytes]]) -> list[dict]:
    import base64

    return [{"mime_type": mime, "data": base64.b64encode(raw).decode()} for mime, raw in images]


def image(provider: str, prompt: str, aspect: str, images: list[tuple[str, bytes]],
          timeout: float = IMAGE_TIMEOUT_S) -> tuple[bytes, str]:
    """``/image``: one picture on ``provider``'s subscription — ``(png bytes, the model that drove the tool)``.
    Blocking (the image worker's thread). ``SubscriptionError`` for the bridge's error or no answer."""
    body = {"provider": provider, "prompt": prompt, "aspect": aspect, "timeout": int(timeout),
            "images": _images(images)}
    try:
        response = httpx.post(_url("/image"), json=body, headers=_headers(),
                              timeout=httpx.Timeout(timeout + READ_MARGIN_S, connect=5.0))
    except httpx.TimeoutException as exc:
        raise SubscriptionError(provider, "failed", detail="image: no answer in time") from exc
    except CUT as exc:
        raise SubscriptionError(provider, "failed", detail=f"image: {type(exc).__name__}") from exc
    except httpx.HTTPError as exc:
        raise SubscriptionError(provider, UNAVAILABLE, detail=type(exc).__name__) from exc
    if response.status_code == 200 and response.headers.get("content-type", "").startswith("image/png"):
        return response.content, response.headers.get("x-image-model") or provider
    try:
        data = response.json()
    except ValueError:
        data = {}
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        raise error_from(provider, error)
    code = "bad_request" if 400 <= response.status_code < 500 else UNAVAILABLE
    raise SubscriptionError(provider, code, detail=f"image: HTTP {response.status_code}")


# --------------------------------------------------------------------------- #
# Video jobs (``/video``): a clip takes minutes, so one is started, polled, fetched and acknowledged.
# Unused until subscription video (Stage 4).
# --------------------------------------------------------------------------- #
#: A job the bridge no longer holds (a bridge restart, or acknowledged/expired): ``/video/*`` answered 404. The
#: caller fails its row, never regenerating.
LOST = "lost"
VIDEO_CALL_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
#: Fetching a finished clip (up to the bridge's 512 MB) over the local network.
VIDEO_RESULT_TIMEOUT = httpx.Timeout(300.0, connect=5.0)
VIDEO_STATES = ("running", "done", "failed")


def _video_post(provider: str, path: str, body: dict, timeout: httpx.Timeout = VIDEO_CALL_TIMEOUT) -> httpx.Response:
    try:
        return httpx.post(_url(path), json=body, headers=_headers(), timeout=timeout)
    except httpx.TimeoutException as exc:
        raise SubscriptionError(provider, "failed", detail=f"{path}: no answer in time") from exc
    except CUT as exc:
        # A start cut off midway reached the bridge; a status, result or ack read cut off is read again.
        raise SubscriptionError(provider, "failed" if path == "/video" else UNAVAILABLE, detail=type(exc).__name__) from exc
    except httpx.HTTPError as exc:
        raise SubscriptionError(provider, UNAVAILABLE, detail=type(exc).__name__) from exc


def _video_refusal(provider: str, path: str, response: httpx.Response) -> SubscriptionError:
    """A non-success ``/video*`` answer as the app's error: 404 the job is :data:`LOST`, else the bridge's ``error``
    object, else its HTTP status."""
    if response.status_code == 404:
        return SubscriptionError(provider, LOST, detail=f"{path}: the bridge no longer holds this job")
    try:
        data = response.json()
    except ValueError:
        data = {}
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return error_from(provider, error)
    code = "bad_request" if 400 <= response.status_code < 500 else UNAVAILABLE
    return SubscriptionError(provider, code, detail=f"{path}: HTTP {response.status_code}")


def video_start(provider: str, prompt: str, aspect: str, duration_s: int, images: list[tuple[str, bytes]],
                timeout: float, start_frame: bool = False) -> str:
    """``/video``: start one clip on ``provider``'s subscription; its job id. ``timeout`` is the bridge's own
    deadline for the clip. Blocking. ``SubscriptionError`` for the bridge's error or no answer."""
    body = {"provider": provider, "prompt": prompt, "aspect": aspect, "duration_s": int(duration_s),
            "images": _images(images), "timeout": int(timeout), "start_frame": bool(start_frame)}
    response = _video_post(provider, "/video", body)
    if response.status_code != 200:
        raise _video_refusal(provider, "/video", response)
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("job_id"), str) and data["job_id"]:
        return data["job_id"]
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        raise error_from(provider, data["error"])
    raise SubscriptionError(provider, "failed", detail="/video: no job id")


def video_status(provider: str, job_id: str) -> dict:
    """``/video/status``: ``{"state": "running" | "done" | "failed", "error": SubscriptionError | None}`` (the
    error only when failed). ``SubscriptionError`` (code :data:`LOST`) for a job the bridge no longer holds, or for
    the bridge's error or no answer."""
    response = _video_post(provider, "/video/status", {"job_id": job_id})
    if response.status_code != 200:
        raise _video_refusal(provider, "/video/status", response)
    try:
        data = response.json()
    except ValueError:
        data = {}
    state = data.get("state") if isinstance(data, dict) else None
    if state not in VIDEO_STATES:
        raise SubscriptionError(provider, "failed", detail=f"/video/status: unknown state {state!r}")
    error = None
    if state == "failed":
        error = error_from(provider, data["error"] if isinstance(data.get("error"), dict) else {})
    return {"state": state, "error": error}


def video_result(provider: str, job_id: str) -> bytes:
    """``/video/result``: the finished clip's mp4 bytes, as often as asked until :func:`video_ack`.
    ``SubscriptionError`` (code :data:`LOST`) for a job the bridge no longer holds, or for its error or no answer."""
    response = _video_post(provider, "/video/result", {"job_id": job_id}, VIDEO_RESULT_TIMEOUT)
    if response.status_code == 200 and response.headers.get("content-type", "").startswith("video/mp4"):
        return response.content
    if response.status_code == 200:
        raise SubscriptionError(provider, "failed", detail="/video/result: not an mp4")
    raise _video_refusal(provider, "/video/result", response)


def video_ack(provider: str, job_id: str) -> bool:
    """``/video/ack``: the bridge forgets the job and its clip (after the clip is stored for good; a running job is
    cancelled). False when it held no such job already. ``SubscriptionError`` for its error or no answer."""
    response = _video_post(provider, "/video/ack", {"job_id": job_id})
    if response.status_code == 404:
        return False
    if response.status_code != 200:
        raise _video_refusal(provider, "/video/ack", response)
    return True


def writer_field(tier: str, writer: Optional[str]) -> dict:
    """``{"writer": …}`` for a call the row's own model takes, its chat and its writing (the
    picked model runs the whole conversation), else {}: the bridge's own (the fast helpers, a row that names none)."""
    return {"writer": writer} if writer and tier != "fast" else {}


def effort_of(effort: Optional[str]) -> Optional[str]:
    """Our effort ladder on the bridge's ``low`` | ``medium`` | ``high``."""
    if effort in ("none", "minimal", "low"):
        return "low"
    if effort == "medium":
        return "medium"
    if effort in ("high", "xhigh", "max"):
        return "high"
    return None
