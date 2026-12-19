# back/app/services/post_embeddings.py
"""One embedding call for a candidate post.

``_aembed`` serves the Studio duplicate check (``agents/graph/pipeline/angles.py``);
no post vector is stored (the archive has no vector columns and there is
no ``user_post_embeddings``). The user's own post search is MCP
``search_posts`` (``x_import_search``); the chat's ``get_my_posts`` runs it.
"""

import logging

from app.config import settings
from app.services import ai_access
from app.services.llm import openrouter_limit
from app.services.llm.base import LLMNotConfiguredError

logger = logging.getLogger(__name__)

# The dimension every caller compares vectors at.
EMBEDDING_DIMENSION = 1536

# Bound a live embedding call.
_EMBED_TIMEOUT = 30.0


async def _aembed(inputs: list[str]) -> list[list[float]]:
    """Embed inputs through OpenRouter and validate the dimension."""
    access = ai_access.openrouter()
    if access is None:
        # A keyless stack (local, e2e): nothing is called; a best-effort caller skips quietly.
        raise LLMNotConfiguredError("OPENROUTER_API_KEY is not configured")

    response = await openrouter_limit.aembedding(
        model=settings.post_embedding_model,
        input=inputs,
        api_key=access.key,
        base_url=access.url,
        timeout=_EMBED_TIMEOUT,
    )
    vectors = [item["embedding"] for item in response.data]
    if len(vectors) != len(inputs):
        raise ValueError(
            "Embedding provider returned "
            f"{len(vectors)} vectors for {len(inputs)} inputs"
        )
    for index, vector in enumerate(vectors):
        if len(vector) != EMBEDDING_DIMENSION:
            raise ValueError(
                f"Embedding {index} has {len(vector)} dimensions; "
                f"expected {EMBEDDING_DIMENSION}"
            )
    return vectors

