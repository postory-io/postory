"""LLM service clients: ``get_llm_client().complete(...)`` for every single call."""

from app.services.llm.base import (
    ImageFetchError,
    LLMError,
    LLMNotConfiguredError,
    LLMRefusalError,
    LLMResult,
    LLMUnavailableError,
)
from app.services.llm.client import LLMClient, get_llm_client
from app.services.llm.openrouter import OpenRouterClient, OpenRouterError, llm_attribution

__all__ = [
    "ImageFetchError",
    "LLMClient",
    "LLMError",
    "LLMNotConfiguredError",
    "LLMRefusalError",
    "LLMResult",
    "LLMUnavailableError",
    "OpenRouterClient",
    "OpenRouterError",
    "get_llm_client",
    "llm_attribution",
]
