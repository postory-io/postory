"""What runs a call in OpenRouter's place while the server's OpenRouter key is over its own spend
limit: nothing in this edition — such a call fails as OpenRouter answered it (`openrouter_limit.is_key_limit`
reads that answer).

A module of this path may name a stand-in: each hook takes the call it would run and answers it,
or None for "OpenRouter as asked". Without ``refusal`` a hook answers for a limit already known;
with ``refusal`` (OpenRouter's answer: an exception, or ``(status, error)``) it reads that refusal first.
"""

from __future__ import annotations

from typing import Any, Optional


def route_instead(route, *, refusal: Optional[BaseException] = None):
    """A chat agent's OpenRouter route (`agents/llm_routes._Route`) on the stand-in, or None."""
    return None


async def chat_instead(client, payload: dict, *, purpose: str, schema: Optional[dict], timeout: Optional[float],
                       refusal: Optional[tuple[int, Any]] = None):
    """A single call's OpenRouter ``payload`` (`openrouter.OpenRouterClient`) answered by the stand-in, or None."""
    return None


def draw_instead(prompt: str, model, aspect: str, *, refusal: Optional[tuple[int, Any]] = None, **options):
    """An AI image (`images/generate.call_provider`'s arguments as ``options``) drawn by the stand-in, or None."""
    return None


async def embed_instead(model: str, input: list[str], timeout: float, *, refusal: Optional[tuple[int, Any]] = None):
    """An embeddings request (`openrouter_limit.aembedding`) answered by the stand-in, or None."""
    return None
