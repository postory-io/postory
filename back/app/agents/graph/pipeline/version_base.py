"""The shared post without the main account's own instructions, for the other networks'
versions.

The shared post is written under the instructions of the account it is for (X's own
"End every post with the word BANANA."). Told in the version brief to take out what
those put in, the adapter still kept "BANANA" 2 of 7 times (Threads once, Bluesky
once). Now one call writes the post with what those instructions put in taken out,
and every version whose account's instructions differ adapts from that text; a version
the adapter cannot write falls back to it, never to the shared text. Which words the
instructions added is the model's read; code checks only the shape: as
many parts as the post, none empty, else the shared text stays the base.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)


def neutral_brief(base_parts: list[str], source: str, base_instructions: str, request: str = "",
                  keep: str = "") -> str:
    """The brief: the post, the instructions it was written under, what the creator asked
    for this post this turn (kept), the general instructions and skills that hold for every
    account (``keep``, kept: a sign-off both they and the account ask for stays),
    and what to return."""
    numbered = "\n\n".join(f"[Part {n}] {p}" for n, p in enumerate(base_parts, 1))
    shape = ("Return it as one post in `text`, `parts` null." if len(base_parts) == 1 else
             f"Return its {len(base_parts)} parts in `parts`, in order, and the first part in `text`.")
    return "\n".join([
        f"This post was written for the {source} account under that account's own instructions (below).",
        f"Return the same post with everything those instructions put in taken out — a word, phrase, "
        "opening, ending, hashtag or sign-off they ask for — so it can be adapted for other accounts. "
        "Change nothing else: every other word, line break, link and fact stays exactly as written.",
        shape,
        "",
        f"## The {source} account's instructions",
        base_instructions.strip(),
        "",
        *(["## What the creator asked for this post this turn — keep it",
            "Whatever this asks of the text (an opening, ending, word, link or sign-off) stays, even "
            "where those instructions ask the same.", request.strip(), ""] if request.strip() else []),
        *(["## Instructions that hold for every account — keep what they ask",
            "Whatever these ask of the text (an opening, ending, word, hashtag or sign-off) stays, even "
            "where those instructions ask the same.", keep.strip(), ""] if keep.strip() else []),
        "## The post",
        numbered,
    ])


async def neutral_base(
    write: Callable[[str, str, Any], Awaitable[Optional[Any]]], target: Any, base_parts: list[str],
    source: str, base_instructions: str, run_id: str, *, request: str = "", keep: str = "",
) -> list[str]:
    """``base_parts`` with what ``base_instructions`` put in taken out (what ``keep`` asks
    stays); ``base_parts`` itself when the writer fails or returns another shape."""
    try:
        out = await write(neutral_brief(base_parts, source, base_instructions, request, keep),
                          f"{run_id}-base", target)
    except Exception:
        logger.exception("[GRAPH:versions] the neutral base failed: the shared text stays the base")
        return base_parts
    parts = [p.strip() for p in (getattr(out, "parts", None) or [getattr(out, "text", "") or ""]) if p and p.strip()]
    if len(parts) != len(base_parts):
        logger.warning("[GRAPH:versions] the neutral base came back as %d part(s) for %d: shared text kept",
                       len(parts), len(base_parts))
        return base_parts
    return parts


__all__ = ["neutral_base", "neutral_brief"]
