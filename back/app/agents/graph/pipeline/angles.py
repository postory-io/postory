"""Collision tests for parallel post writers.

The creation pipeline fans out N writer runs on one brief. Writers cannot see
each other (each runs in its own isolation scope); each gets its own idea
(``post_ideas``), and ``post_runs.BatchGuard`` re-rolls a writer whose output
landed on a sibling's post anyway:

* ``is_near_duplicate`` is a cheap lexical collision test (no network);
* ``embed_post`` and ``cosine`` the semantic one, which catches "the same post,
  said differently".
"""

from __future__ import annotations

import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Collision detection
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[^\w\s]+", re.UNICODE)

# Word-trigram overlap above this = the same post said differently. Calibrated
# against the production corpus: genuine sibling posts on one topic land around
# 0.10-0.20, the "one idea in three slots" batches sat at 0.35+.
DUPLICATE_JACCARD = 0.30
OPENER_WORDS = 6


def _words(text: str) -> list[str]:
    cleaned = _WORD_RE.sub(" ", (text or "").lower())
    return [w for w in cleaned.split() if w]


def _trigrams(words: list[str]) -> set[tuple[str, ...]]:
    # Every word counts: no stop-word list (an English word list).
    return {tuple(words[i:i + 3]) for i in range(max(0, len(words) - 2))}


def opener(text: str, n: int = OPENER_WORDS) -> str:
    return " ".join(_words(text)[:n])


def similarity(a: str, b: str) -> float:
    """Word-trigram Jaccard. 0.0 = unrelated, 1.0 = same."""
    ta, tb = _trigrams(_words(a)), _trigrams(_words(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def is_near_duplicate(candidate: str, existing: str) -> bool:
    """True when ``candidate`` would read as a reprint of ``existing``."""
    if not candidate.strip() or not existing.strip():
        return False
    cand_open = opener(candidate)
    if cand_open and cand_open == opener(existing):
        return True
    return similarity(candidate, existing) >= DUPLICATE_JACCARD


# ---------------------------------------------------------------------------
# Semantic collision
# ---------------------------------------------------------------------------

# Lexical overlap turned out to be nearly useless for this: measured across the
# eval corpus, batches that embed at 0.93 cosine — one idea, three wordings —
# score 0.07 on trigram Jaccard. Only a literal reprint shows up lexically. So
# the real gate is the embedding, and the lexical test stays as the free
# first-pass that needs no network.
#
# Threshold from the same measurements: genuinely different siblings on one
# topic land at 0.55-0.72, the "one post three times" batches at 0.84-0.99.
SEMANTIC_DUPLICATE = 0.78
_EMBED_TIMEOUT_SECONDS = 6.0


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


async def embed_post(text: str) -> Optional[list[float]]:
    """Embedding for one candidate post, or None if embedding is unavailable.

    Fail-open on purpose: this runs inside the writer critical path, and a slow
    or broken embedding provider must cost a duplicate check, never a turn.
    """
    import asyncio

    from app.services.post_embeddings import _aembed

    try:
        vectors = await asyncio.wait_for(
            _aembed([text[:2000]]), timeout=_EMBED_TIMEOUT_SECONDS
        )
        return vectors[0]
    except Exception:
        logger.warning("[ANGLES] candidate embedding unavailable — lexical check only")
        return None
