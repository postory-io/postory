"""Ollama as a provider of the local engine: the models an Ollama server runs — on this computer, another
machine — answer a turn's every text call. (Ollama's own cloud is not offered: it does not answer JSON schemas, which
the router, the planners and the Formatter need.)

Listing reads Ollama's own API (``GET /api/tags``, ``POST /api/show`` for each model's ``capabilities``); calls go to
its OpenAI-compatible ``/v1/chat/completions`` through LiteLLM's ``openai/`` route, which carries tools, tool calls,
streaming, images and JSON answers as ADK's other models do — with no retry (a slow local model retried doubles the
wait), no redirect followed, and the tier's deadline as the whole call's. The address and the models are the owner's
(``agent_preferences["ollama"]``); a key for a server behind auth is the server's environment's (``OLLAMA_API_KEY``),
never the database's. A call never falls back to an API model, and a refusal is a ``SubscriptionError`` with its own
line (``local_ai_errors.ollama_line``)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, AsyncGenerator, Optional
from urllib.parse import urlsplit

import httpx

from app.services.llm.local_ai_contracts import OLLAMA
from app.services.llm.local_ai_errors import (
    LOGGED_OUT, MISSING_MODEL, NO_TOOLS, NO_VISION, READY, TIMEOUT, UNAVAILABLE, SubscriptionError,
)

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://host.docker.internal:11434"
#: A read of the server's models: it answers at once or it is not answering.
LIST_TIMEOUT = httpx.Timeout(8.0, connect=3.0)
STATUS_TIMEOUT = httpx.Timeout(4.0, connect=2.0)
STATUS_TTL_S = 5.0
#: A call's deadline by tier: a local model is slow, and the first call after a pause loads it into memory.
TIER_TIMEOUT_S = {"writing": 240.0, "chat": 180.0, "fast": 120.0}
TOOLS = "tools"
_STATUS: dict[tuple, tuple[float, dict]] = {}


# --------------------------------------------------------------------------- #
# The address and the key
# --------------------------------------------------------------------------- #
def clean_base_url(raw: Optional[str]) -> str:
    """The server's address as stored: ``http(s)://host[:port][/path]``, no credentials, query or fragment, no
    trailing slash. ``ValueError`` with the reason for anything else."""
    text = (raw or "").strip() or DEFAULT_BASE_URL
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise ValueError("The address must start with http:// or https://.")
    if not parts.hostname:
        raise ValueError("The address needs a host, like http://host.docker.internal:11434.")
    if parts.username or parts.password:
        raise ValueError("The address can't hold a login: set OLLAMA_API_KEY on the server instead.")
    if parts.query or parts.fragment:
        raise ValueError("The address can't have a query or a fragment.")
    try:
        parts.port  # noqa: B018 — raises on a port that is not a number
    except ValueError as exc:
        raise ValueError("The address has a port that isn't a number.") from exc
    path = parts.path.rstrip("/")
    for tail in ("/v1", "/api"):  # a pasted API address: the server's own
        if path.endswith(tail):
            path = path[: -len(tail)]
    return f"{parts.scheme}://{parts.netloc}{path}"


#: The longest model name a row can carry: its slug (``ollama-subscription-<name>``) must fit the smallest field that
#: takes a model slug (MCP ``generate_post``'s model choice: 100 characters).
MAX_SLUG = 100


def api_key(base_url: Optional[str]) -> Optional[str]:
    """The key for ``base_url``: this installation's ``OLLAMA_API_KEY``, only when ``base_url`` is the address its
    ``OLLAMA_URL`` names (scheme, host, port and path alike); None for any other address, so a key is never sent
    to an address someone typed."""
    from app.config import settings

    key = (settings.ollama_api_key or "").strip()
    if not key or not base_url or not (settings.ollama_url or "").strip():
        return None
    try:
        own = clean_base_url(settings.ollama_url)
    except ValueError:
        return None
    return key if base_url == own else None


def default_base_url() -> str:
    """The address Settings offers first: the environment's ``OLLAMA_URL``, else Ollama on the same computer."""
    from app.config import settings

    try:
        return clean_base_url(settings.ollama_url) if (settings.ollama_url or "").strip() else DEFAULT_BASE_URL
    except ValueError:
        return DEFAULT_BASE_URL


def slug_fits(name: str) -> bool:
    from app.services.llm.local_ai_contracts import PROVIDERS

    return len(f"{PROVIDERS[OLLAMA].model_prefix}{name}") <= MAX_SLUG


def _headers(key: Optional[str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"} if key else {}


def _refusal(response: httpx.Response, model: Optional[str] = None) -> Optional[SubscriptionError]:
    if response.status_code in (401, 403):
        return SubscriptionError(OLLAMA, LOGGED_OUT, detail=model)
    if response.status_code == 404 and model:
        return SubscriptionError(OLLAMA, MISSING_MODEL, detail=model)
    if response.status_code >= 400:
        return SubscriptionError(OLLAMA, UNAVAILABLE, detail=f"HTTP {response.status_code}")
    return None


# --------------------------------------------------------------------------- #
# The server's models
# --------------------------------------------------------------------------- #
def _tags(client: httpx.Client, base_url: str, key: Optional[str]) -> list[dict]:
    try:
        response = client.get(f"{base_url}/api/tags", headers=_headers(key))
    except httpx.HTTPError as exc:
        raise SubscriptionError(OLLAMA, UNAVAILABLE, detail=type(exc).__name__) from exc
    if (refused := _refusal(response)) is not None:
        raise refused
    try:
        models = response.json().get("models")
    except (ValueError, AttributeError) as exc:
        raise SubscriptionError(OLLAMA, UNAVAILABLE, detail="not an Ollama server") from exc
    if not isinstance(models, list):
        raise SubscriptionError(OLLAMA, UNAVAILABLE, detail="not an Ollama server")
    return [m for m in models if isinstance(m, dict) and isinstance(m.get("name") or m.get("model"), str)]


def _show(client: httpx.Client, base_url: str, key: Optional[str], name: str) -> Optional[dict]:
    """``/api/show``'s answer for ``name``; None when the server does not say (an older or a remote server)."""
    try:
        response = client.post(f"{base_url}/api/show", json={"model": name}, headers=_headers(key))
        return response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def _sees(base_url: str, name: str) -> bool:
    """Whether ``name`` reads pictures: False only where its server says it does not (``/api/show``). Blocking."""
    key = api_key(base_url)
    with httpx.Client(timeout=LIST_TIMEOUT, follow_redirects=False) as client:
        shown = _show(client, base_url, key, name)
    capabilities = shown.get("capabilities") if isinstance(shown, dict) else None
    return not isinstance(capabilities, list) or "vision" in capabilities


def _context_length(shown: dict) -> Optional[int]:
    info = shown.get("model_info") if isinstance(shown.get("model_info"), dict) else {}
    for key, value in info.items():
        if key.endswith(".context_length") and isinstance(value, int):
            return value
    return None


def list_models(base_url: str) -> list[dict]:
    """The server's models: ``{name, size, family, parameters, capabilities, tools, vision, context_length}``.
    ``tools`` is True or False where the server says, None where it does not. Blocking."""
    key = api_key(base_url)
    with httpx.Client(timeout=LIST_TIMEOUT, follow_redirects=False) as client:
        tags = _tags(client, base_url, key)
        names = [str(t.get("name") or t.get("model")) for t in tags]
        with ThreadPoolExecutor(max_workers=8) as pool:
            shown = list(pool.map(lambda n: _show(client, base_url, key, n), names))
    out = []
    for tag, name, info in zip(tags, names, shown):
        details = tag.get("details") if isinstance(tag.get("details"), dict) else {}
        capabilities = info.get("capabilities") if isinstance(info, dict) else None
        capabilities = [str(c) for c in capabilities] if isinstance(capabilities, list) else None
        out.append({
            "name": name, "size": tag.get("size") if isinstance(tag.get("size"), int) else None,
            "family": details.get("family"), "parameters": details.get("parameter_size"),
            "capabilities": capabilities or [],
            "tools": (TOOLS in capabilities) if capabilities is not None else None,
            "vision": "vision" in (capabilities or []),
            "context_length": _context_length(info) if isinstance(info, dict) else None,
        })
    return sorted(out, key=lambda m: m["name"])


def forget_status() -> None:
    _STATUS.clear()


def status(config: Optional[dict]) -> dict:
    """``{state, resets_at, detail, account, models}`` of the server: ``ready`` when it lists its models (``models``:
    the names it has, which a row's readiness is read against), ``logged_out`` when it refuses the key, else
    ``unavailable``. Never raises. Cached ``STATUS_TTL_S`` by the whole config (its address and models): another
    config, or a save (``forget_status``), reads afresh. Blocking."""
    if not config:
        return {"state": UNAVAILABLE, "resets_at": None, "detail": "no Ollama server set", "account": None,
                "models": []}
    cache_key = (config["base_url"], tuple(config.get("models") or ()))
    at, cached = _STATUS.get(cache_key, (0.0, None))
    if cached is not None and time.monotonic() - at < STATUS_TTL_S:
        return cached
    try:
        with httpx.Client(timeout=STATUS_TIMEOUT, follow_redirects=False) as client:
            names = [str(t.get("name") or t.get("model")) for t in _tags(client, config["base_url"],
                                                                          api_key(config["base_url"]))]
        row = {"state": READY, "resets_at": None, "detail": None, "account": None, "models": names}
    except SubscriptionError as exc:
        logger.warning("[OLLAMA] %s: %s", exc.code, exc.detail)
        row = {"state": exc.code if exc.code == LOGGED_OUT else UNAVAILABLE, "resets_at": None,
               "detail": exc.detail, "account": None, "models": []}
    _STATUS[cache_key] = (time.monotonic(), row)
    return row


# --------------------------------------------------------------------------- #
# The calls
# --------------------------------------------------------------------------- #
def first_available(config: Optional[dict], present: Optional[list[str]]) -> Optional[str]:
    """The first model the owner turned on that the server has (``present``: its names, None when unknown)."""
    models = (config or {}).get("models") or []
    return next((m for m in models if present is None or m in present), None)


def _model_for(config: Optional[dict], model: Optional[str]) -> str:
    """The model a call runs: the one named, which must be one the owner turned on now; else the first of theirs
    the server has. Checked against the server's models (``status``, cached): one removed there is refused before
    the call. Blocking (a status read)."""
    models = (config or {}).get("models") or []
    now = status(config)
    present = now["models"] if now["state"] == READY else None
    name = model if model is not None else first_available(config, present)
    if name is None or name not in models or (present is not None and name not in present):
        raise SubscriptionError(OLLAMA, MISSING_MODEL, detail=name or (models[0] if models else None))
    return name


def _effort(effort: Optional[str], tier: str) -> str:
    """The thinking a call asks for (Ollama's ``reasoning_effort``): none for routers and chat, a little for
    writing, more only where the caller asks for it. A model that does not think ignores it."""
    if effort in ("medium", "high", "xhigh", "max"):
        return "medium" if effort == "medium" else "high"
    return "low" if tier == "writing" and effort not in ("none", "minimal") else "none"


def _client(base_url: str, timeout: float):
    """The OpenAI client of one call: no retry, no redirect followed (LiteLLM's own client follows them), the
    tier's deadline. Closed by the caller."""
    from openai import AsyncOpenAI

    return AsyncOpenAI(
        base_url=f"{base_url}/v1", api_key=api_key(base_url) or "ollama", max_retries=0, timeout=timeout,
        http_client=httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(timeout, connect=5.0)),
    )


def _route(config: dict, model: str, tier: str, effort: Optional[str], timeout: Optional[float] = None) -> dict:
    deadline = max(float(timeout or 0), TIER_TIMEOUT_S.get(tier, TIER_TIMEOUT_S["chat"]))
    return {
        "model": f"openai/{model}",
        "api_base": f"{config['base_url']}/v1",
        # The OpenAI client needs a key; a local server ignores it.
        "api_key": api_key(config["base_url"]) or "ollama",
        "timeout": deadline,
        # LiteLLM sets its own default on a client it is given: none here.
        "max_retries": 0,
        "client": _client(config["base_url"], deadline),
        # No ``keep_alive``: how long a model stays in memory after a call is its server's to say (OLLAMA_KEEP_ALIVE,
        # 5 minutes by default), and a value sent here would override it.
        "extra_body": {"reasoning_effort": _effort(effort, tier)},
    }


def error_of(exc: BaseException, model: str) -> SubscriptionError:
    """A LiteLLM failure of a call to the server as the typed refusal."""
    if isinstance(exc, SubscriptionError):
        return exc
    from litellm import exceptions as lite

    status = getattr(exc, "status_code", None)
    message = str(exc)
    if isinstance(exc, (lite.Timeout, TimeoutError)):
        return SubscriptionError(OLLAMA, TIMEOUT, detail=model)
    if isinstance(exc, (lite.AuthenticationError, lite.PermissionDeniedError)) or status in (401, 403):
        return SubscriptionError(OLLAMA, LOGGED_OUT, detail=model)
    if isinstance(exc, lite.NotFoundError) or status == 404:
        return SubscriptionError(OLLAMA, MISSING_MODEL, detail=model)
    # Ollama gives this case no code, only its fixed message (``registry.ollama.ai/… does not support tools``).
    if "does not support tools" in message:
        return SubscriptionError(OLLAMA, NO_TOOLS, detail=model)
    if isinstance(exc, (lite.APIConnectionError, lite.ServiceUnavailableError)) or status in (502, 503, 504):
        return SubscriptionError(OLLAMA, UNAVAILABLE, detail=type(exc).__name__)
    return SubscriptionError(OLLAMA, "failed", detail=message[:300])


async def generate(llm_request: Any, *, config: Optional[dict], model: Optional[str], tier: str, stream: bool,
                   effort: Optional[str] = None) -> AsyncGenerator[Any, None]:
    """An ADK model call on the server: ``LlmResponse``s, as any LiteLLM model yields them."""
    from google.adk.models.lite_llm import LiteLlm

    from app.services.loop_safe_locks import run_off_loop

    name = await run_off_loop(_model_for, config, model)
    route = _route(config or {}, name, tier, effort)
    client = route["client"]
    llm = LiteLlm(**route)
    request = llm_request.model_copy(update={"model": route["model"]})
    try:
        async with asyncio.timeout(route["timeout"]):
            async for response in LiteLlm.generate_content_async(llm, request, stream=stream):
                yield response
    except Exception as exc:  # noqa: BLE001 — every failure of the server becomes its typed refusal
        raise error_of(exc, name) from exc
    finally:
        await client.close()


async def complete(*, config: Optional[dict], model: Optional[str], prompt: str, system: Optional[str] = None,
                   schema: Optional[dict] = None, image_urls: Optional[list[str]] = None, purpose: str,
                   effort: Optional[str] = None, timeout: float, **_ignored: Any):
    """``LLMClient.complete_result``'s one call on the server: an ``LLMResult``."""
    import base64

    import litellm

    from app.services.llm.base import LLMError, LLMResult
    from app.services.llm.client import load_image
    from app.services.llm.openrouter import track_llm_call
    from app.services.llm.purpose import tuning_for

    from app.services.loop_safe_locks import run_off_loop

    name = await run_off_loop(_model_for, config, model)
    # A model that cannot see is refused here, by its own line, never sent the photo to answer blind.
    if image_urls and not await run_off_loop(_sees, (config or {})["base_url"], name):
        raise SubscriptionError(OLLAMA, NO_VISION, detail=name)
    tier = tuning_for(purpose).role
    route = _route(config or {}, name, tier, effort, timeout)
    client = route["client"]
    content: list[dict] = []
    for url in image_urls or []:
        media_type, data = await load_image(url)
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:{media_type};base64,{base64.b64encode(data).decode()}"}})
    content.append({"type": "text", "text": prompt})
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
    if schema:
        route["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
    started = time.monotonic()
    try:
        async with asyncio.timeout(route["timeout"]):
            response = await litellm.acompletion(messages=messages, **route)
    except Exception as exc:  # noqa: BLE001
        raise error_of(exc, name) from exc
    finally:
        await client.close()
    latency_ms = int((time.monotonic() - started) * 1000)
    text = (response.choices[0].message.content or "") if response.choices else ""
    usage = getattr(response, "usage", None)
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion = int(getattr(usage, "completion_tokens", 0) or 0)
    track_llm_call(purpose=purpose, model=f"ollama/{name}", provider="local_ai", key_id=None,
                   prompt_tokens=prompt_tokens, completion_tokens=completion, cached_tokens=0,
                   latency_ms=latency_ms, effort=effort)
    if not text.strip():
        raise LLMError(f"{purpose}: empty answer from the Ollama model {name}")
    parsed: Any = text
    if schema:
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = text
    return LLMResult(content=parsed, text=text, provider="local_ai", key_id=None, model=f"ollama/{name}",
                     prompt_tokens=prompt_tokens, completion_tokens=completion, cached_tokens=0, cost_usd=None,
                     latency_ms=latency_ms)
