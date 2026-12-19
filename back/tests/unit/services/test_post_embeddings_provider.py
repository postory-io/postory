"""The one embedding call (the Studio duplicate check)."""

from __future__ import annotations

import pytest

from app.config import settings
from app.services import post_embeddings as embeddings
from app.services.llm import openrouter_limit
from app.services.llm.base import LLMNotConfiguredError


class _Response:
    def __init__(self, vectors):
        self.data = [{"embedding": vector} for vector in vectors]


async def test_provider_uses_openrouter_config_key_and_timeout(monkeypatch):
    captured = {}
    monkeypatch.setattr(settings, "openrouter_api_key", "router-key")
    monkeypatch.setattr(settings, "post_embedding_model", "openrouter/openai/test")

    async def fake_aembedding(**kwargs):
        captured.update(kwargs)
        return _Response([[0.0] * embeddings.EMBEDDING_DIMENSION])

    monkeypatch.setattr(openrouter_limit, "aembedding", fake_aembedding)

    vectors = await embeddings._aembed(["hello"])

    assert len(vectors[0]) == 1536
    assert captured == {
        "model": "openrouter/openai/test",
        "input": ["hello"],
        "api_key": "router-key",
        "base_url": settings.openrouter_base_url,
        "timeout": embeddings._EMBED_TIMEOUT,
    }


async def test_provider_requires_openrouter_credentials(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", None)

    async def forbidden(**_kwargs):
        raise AssertionError("provider must not be called without credentials")

    monkeypatch.setattr(openrouter_limit, "aembedding", forbidden)

    with pytest.raises(LLMNotConfiguredError, match="OPENROUTER_API_KEY"):
        await embeddings._aembed(["hello"])


@pytest.mark.parametrize(
    "vectors, message",
    [
        ([], "0 vectors for 1 inputs"),
        ([[0.0] * 12], "12 dimensions"),
    ],
)
async def test_provider_validates_response_shape(monkeypatch, vectors, message):
    monkeypatch.setattr(settings, "openrouter_api_key", "router-key")

    async def fake_aembedding(**_kwargs):
        return _Response(vectors)

    monkeypatch.setattr(openrouter_limit, "aembedding", fake_aembedding)

    with pytest.raises(ValueError, match=message):
        await embeddings._aembed(["hello"])

