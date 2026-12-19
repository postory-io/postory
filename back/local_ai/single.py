"""``LLMClient.complete_result``'s one call on the bridge: the prompt (its images first), the system
prompt and the schema to a ``/generate`` request, the ``done`` line back to an ``LLMResult``. No
litellm or ADK import: the Format routes and the API process reach this (``test_format_import_boundary``)."""

from __future__ import annotations

import base64
import json
import time
from typing import Any, Optional

from app.services.llm.base import LLMResult
from app.services.llm.local_ai_contracts import ROUTE_PREFIX
from app.services.llm.purpose import tuning_for
from local_ai import bridge


def _parse(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


async def complete(
    *, provider: str, prompt: str, system: Optional[str] = None, schema: Optional[dict] = None,
    image_urls: Optional[list[str]] = None, purpose: str, effort: Optional[str] = None,
    timeout: float, writer: Optional[str] = None, **_ignored: Any,
) -> LLMResult:
    from app.services.llm.client import load_image
    from app.services.llm.openrouter import track_llm_call

    parts: list[dict] = []
    for url in image_urls or []:
        media_type, data = await load_image(url)
        parts.append({"type": "image", "mime_type": media_type, "data": base64.b64encode(data).decode()})
    parts.append({"type": "text", "text": prompt})
    tier = tuning_for(purpose).role
    body = {
        "provider": provider, "tier": tier, "system": system or "",
        "messages": [{"role": "user", "parts": parts}], "tools": [], "output_schema": schema,
        "stream": False, "effort": bridge.effort_of(effort), "timeout": int(timeout),
        **bridge.writer_field(tier, writer),
    }
    started = time.monotonic()
    done = await bridge.done_line(body)
    latency_ms = int((time.monotonic() - started) * 1000)
    text = done.get("text") or ""
    structured = done.get("structured")
    if structured is not None and not text:
        text = json.dumps(structured, ensure_ascii=False)
    usage = done.get("usage") or {}
    prompt_tokens = max(int(usage.get("input_tokens") or 0) - int(usage.get("overhead_tokens") or 0), 0)
    completion = int(usage.get("output_tokens") or 0)
    cached = int(usage.get("cached_input_tokens") or 0)
    model = done.get("model") or f"{ROUTE_PREFIX}{provider}"
    track_llm_call(purpose=purpose, model=model, provider="local_ai", key_id=None, prompt_tokens=prompt_tokens,
                   completion_tokens=completion, cached_tokens=cached, latency_ms=latency_ms, effort=effort)
    if not text.strip():
        from app.services.llm.base import LLMError

        raise LLMError(f"{purpose}: empty answer from the {provider} subscription")  # as the Anthropic route says it
    return LLMResult(
        content=structured if schema and structured is not None else _parse(text), text=text,
        provider="local_ai", key_id=None, model=model, prompt_tokens=prompt_tokens, completion_tokens=completion,
        cached_tokens=cached, cost_usd=None, latency_ms=latency_ms,
    )
