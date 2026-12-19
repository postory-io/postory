"""An ADK model call on the bridge: ``LlmRequest`` (system instruction, the history with its tool
calls and results, tools, output schema, images) to a ``/generate`` request, its lines back to
``LlmResponse``s — text deltas as partial responses when streaming, then one final response with the
text, the tool calls (ADK runs them, never the CLI) and the usage.

The prompt tokens ADK reads for memory compaction (``agent_v2/memory``) are the provider's count
less the bridge's estimate of the CLI's own overhead, so a chat is not folded early. An answer with
no usage (Codex counts only at its turn's end, so a tool call carries zeros) has no usage metadata:
nothing is folded or counted on a zero.
"""

from __future__ import annotations

import base64
import json
import time
from typing import Any, AsyncGenerator, Optional

from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from local_ai import bridge

ROUTE_KEY = "llm_route"
LOCAL_MODEL_KEY = "llm_local_model"


def _audit(value, supported, where):
    if value is None:
        return
    values = {name: getattr(value, name, None) for name in type(value).model_fields}
    values.update(getattr(value, "__pydantic_extra__", None) or {})
    for name, item in values.items():
        meaningful = item.model_dump(exclude_none=True) if hasattr(item, "model_dump") and not isinstance(item, type) else item
        if meaningful is not None and meaningful != [] and meaningful != {} and name not in supported:
            raise ValueError(f"{where}.{name} has meaningful unsupported data; update local_ai/adk.py to preserve it.")


def _request_contract(request):
    # CLI model/tier/effort are fixed by the selected source. API cache/transport and sampling knobs
    # have no subscription equivalent; these known settings intentionally keep CLI-native behavior.
    _audit(request, {"model", "contents", "config", "tools_dict", "cache_config", "cache_metadata",
                     "cacheable_contents_token_count", "service_tier", "live_connect_config"}, "LlmRequest")
    _audit(request.config, {"system_instruction", "tools", "response_schema", "response_json_schema",
        "response_mime_type", "temperature", "top_p", "top_k", "max_output_tokens", "thinking_config",
        "http_options", "should_return_http_response", "labels", "automatic_function_calling",
        "service_tier", "tool_config"}, "GenerateContentConfig")
    _audit(request.live_connect_config, {"system_instruction", "tools", "temperature", "top_p", "top_k", "max_output_tokens", "seed",
        "media_resolution"}, "LiveConnectConfig")
    config = request.config
    if config is not None and config.tool_config is not None:
        fc = config.tool_config.function_calling_config
        if fc is not None and (getattr(fc.mode, "value", fc.mode) not in (None, "AUTO")
                               or fc.allowed_function_names):
            raise ValueError("tool_config.function_calling_config requires support; update local_ai/adk.py.")
    for tool in (config.tools if config else None) or []:
        _audit(tool, {"function_declarations"}, "Tool")


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _text_of(instruction: Any) -> str:
    if instruction is None:
        return ""
    if isinstance(instruction, str):
        return instruction
    if isinstance(instruction, types.Content):
        return "\n".join(p.text for p in instruction.parts or [] if p.text)
    if isinstance(instruction, types.Part):
        return instruction.text or ""
    if isinstance(instruction, (list, tuple)):
        return "\n".join(_text_of(i) for i in instruction)
    return str(instruction)


def _part(part: types.Part) -> Optional[dict]:
    _audit(part, {"text", "thought", "thought_signature", "function_call", "function_response", "inline_data", "file_data"}, "Part")
    if getattr(part, "thought", False):
        return None
    if part.inline_data is not None and not (part.inline_data.mime_type or "").startswith("image/"):
        raise ValueError(f"Part.inline_data {part.inline_data.mime_type} is unsupported; update local_ai/adk.py.")
    if part.function_call is not None:
        call = part.function_call
        return {"type": "tool_call", "id": call.id or call.name, "name": call.name, "args": _jsonable(call.args or {})}
    if part.function_response is not None:
        res = part.function_response
        return {"type": "tool_result", "id": res.id or res.name, "name": res.name,
                "result": _jsonable(res.response or {})}
    blob = part.inline_data
    if blob is not None and blob.data and (blob.mime_type or "").startswith("image/"):
        return {"type": "image", "mime_type": blob.mime_type, "data": base64.b64encode(blob.data).decode()}
    if part.text:
        return {"type": "text", "text": part.text}
    if part.file_data is not None and part.file_data.file_uri:
        return {"type": "text", "text": f"[file: {part.file_data.file_uri}]"}
    return None


def messages(contents: list[types.Content]) -> list[dict]:
    """The history as the bridge's messages: ``user`` / ``model`` turns of typed parts."""
    out = []
    for content in contents or []:
        parts = [p for p in (_part(part) for part in content.parts or []) if p]
        if parts:
            out.append({"role": "model" if content.role == "model" else "user", "parts": parts})
    return out


def tools(config: Optional[types.GenerateContentConfig]) -> list[dict]:
    from google.adk.models.lite_llm import _function_declaration_to_tool_param

    out = []
    for tool in (config.tools if config else None) or []:
        for declaration in getattr(tool, "function_declarations", None) or []:
            fn = _function_declaration_to_tool_param(declaration)["function"]
            out.append({"name": fn["name"], "description": fn.get("description") or "",
                        "input_schema": fn.get("parameters") or {"type": "object", "properties": {}}})
    return out


def output_schema(config: Optional[types.GenerateContentConfig]) -> Optional[dict]:
    if config is None:
        return None
    if isinstance(config.response_json_schema, dict):
        return config.response_json_schema
    if config.response_schema is None:
        return None
    from pydantic import BaseModel

    if isinstance(config.response_schema, type) and issubclass(config.response_schema, BaseModel):
        # The model's own schema, its defaults kept: a field with nothing to say may be left out. The
        # strict form (every field required, no default) made Haiku on the CLI write an empty `error`
        # as the two-character string "" (local run 12-02: an edit plan answered the user `""`).
        return config.response_schema.model_json_schema()
    from google.adk.models.lite_llm import _to_litellm_response_format

    shaped = _to_litellm_response_format(config.response_schema, "openai/local")
    return ((shaped or {}).get("json_schema") or {}).get("schema")


def request_body(llm_request: LlmRequest, *, provider: str, tier: str, stream: bool,
                 effort: Optional[str], timeout: float, writer: Optional[str] = None) -> dict:
    _request_contract(llm_request)
    config = llm_request.config
    return {
        "provider": provider, "tier": tier, "system": _text_of(config.system_instruction if config else None),
        "messages": messages(llm_request.contents), "tools": tools(config), "output_schema": output_schema(config),
        "stream": bool(stream), "effort": bridge.effort_of(effort), "timeout": int(timeout),
        **bridge.writer_field(tier, writer),
    }


def final_response(done: dict, provider: str) -> LlmResponse:
    """The ``done`` line as ADK's final response."""
    text = done.get("text") or ""
    if done.get("structured") is not None and not text:
        text = json.dumps(done["structured"], ensure_ascii=False)
    parts = [types.Part(text=text)] if text else []
    for call in done.get("tool_calls") or []:
        parts.append(types.Part(function_call=types.FunctionCall(
            id=call.get("id") or None, name=call.get("name"), args=call.get("args") or {})))
    usage = done.get("usage") or {}
    raw_input = int(usage.get("input_tokens") or 0)
    prompt = max(raw_input - int(usage.get("overhead_tokens") or 0), 0)
    out_tokens = int(usage.get("output_tokens") or 0)
    return LlmResponse(
        content=types.Content(role="model", parts=parts),
        partial=False, turn_complete=True, finish_reason=types.FinishReason.STOP,
        model_version=done.get("model") or None,
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt, candidates_token_count=out_tokens,
            cached_content_token_count=int(usage.get("cached_input_tokens") or 0) or None,
            total_token_count=prompt + out_tokens,
        ) if raw_input or out_tokens else None,
        custom_metadata={ROUTE_KEY: f"local_ai/{provider}", LOCAL_MODEL_KEY: done.get("model")},
    )


async def generate(llm_request: LlmRequest, *, provider: str, tier: str, stream: bool = False,
                   effort: Optional[str] = None, timeout: float = 180,
                   writer: Optional[str] = None) -> AsyncGenerator[LlmResponse, None]:
    """The call's responses: each text delta (``stream`` only) as a partial one, then the final one."""
    body = request_body(llm_request, provider=provider, tier=tier, stream=stream, effort=effort, timeout=timeout,
                        writer=writer)
    started = time.monotonic()
    async for line in bridge.generate(body):
        if line.get("type") == "text_delta" and stream and line.get("text"):
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=line["text"])]), partial=True)
        elif line.get("type") == "done":
            response = final_response(line, provider)
            response.custom_metadata = {**(response.custom_metadata or {}),
                                        "llm_local_ms": round((time.monotonic() - started) * 1000, 1)}
            yield response
            return
