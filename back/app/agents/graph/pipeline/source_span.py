"""The user's own text a FROM_TEXT / FORMAT turn writes from, taken from their message by code.

The planner copied a pasted article into ``PostPlan.source_text``; on an article that
repeats paragraphs GPT-6 Luna kept copying until its 16,000-token output cap (~82,000 characters, ~80 s an
attempt) and the plan came back as broken JSON — 2 of 3 runs on one article, the turn
failing after 3 minutes (11). It now names the text by its first and last
words (``source_start`` / ``source_end``, copied exactly) and :func:`fill_source_text`
takes the span between them out of the message: the planner writes a few words whatever
the text's length, and the source is the user's own words, never a model's copy.

The anchors are a provenance check on model output, as ``turn_quotes`` does: code
matches the model's words against the user's message, never a fixed word list.
An anchor pair found in no message leaves ``source_text`` as the planner wrote it,
or, when it wrote none, the whole message.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional, Sequence

logger = logging.getLogger(__name__)

_WORD = re.compile(r"\w+")


def _tokens(text: str) -> list[re.Match]:
    return list(_WORD.finditer(text))


def _find(tokens: list[re.Match], needle: list[str], last: bool = False) -> Optional[int]:
    """Index in ``tokens`` where ``needle`` starts (its first or ``last`` occurrence)."""
    words = [t.group(0).casefold() for t in tokens]
    starts = range(len(words) - len(needle), -1, -1) if last else range(len(words) - len(needle) + 1)
    return next((i for i in starts if words[i:i + len(needle)] == needle), None)


def source_span(text: str, start: str, end: str) -> Optional[str]:
    """The span of ``text`` from the first occurrence of ``start`` to the last of ``end``
    (case and punctuation between words ignored), with the punctuation that hugs its
    two ends; None when either is missing or they cross."""
    first = [w.casefold() for w in _WORD.findall(start or "")]
    final = [w.casefold() for w in _WORD.findall(end or "")]
    if not first or not final:
        return None
    tokens = _tokens(text)
    i, j = _find(tokens, first), _find(tokens, final, last=True)
    if i is None or j is None or j + len(final) - 1 < i:
        return None
    begin, stop = tokens[i].start(), tokens[j + len(final) - 1].end()
    while begin > 0 and not text[begin - 1].isspace() and not text[begin - 1].isalnum():
        begin -= 1
    while stop < len(text) and not text[stop].isspace() and not text[stop].isalnum():
        stop += 1
    # The signs an anchor carries past its words (" :)", "🔥 "), where the text has them too:
    # "Are you nuts?)" lost its smiley at the first space.
    first_at, last_at = tokens[i].start(), tokens[j + len(final) - 1].end()
    stop = max(stop, _signs_after(text, last_at, _WORD.split(end)[-1]))
    begin = min(begin, len(text) - _signs_after(text[::-1], len(text) - first_at, _WORD.split(start)[0][::-1]))
    return text[begin:stop].strip()


def _signs_after(text: str, at: int, signs: str) -> int:
    """``at`` moved past ``signs`` (an anchor's non-word tail) when ``text`` goes on with
    them from ``at``, spaces aside; ``at`` when it does not."""
    wanted = [c for c in signs if not c.isspace()]
    pos = at
    for sign in wanted:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text) or text[pos] != sign:
            return at
        pos += 1
    return pos if wanted else at


def fill_source_text(state: Any, plan: Any, earlier: Sequence[str] = ()) -> None:
    """``plan.source_text`` set from the anchors the planner gave: the span of this
    turn's message, else of an earlier user message ("turn my thought above into
    posts"). No anchors, or none found: as the planner wrote it."""
    start, end = getattr(plan, "source_start", "") or "", getattr(plan, "source_end", "") or ""
    if not (start.strip() and end.strip()):
        return
    for text in (state.get("_turn_message") or "", *earlier):
        span = source_span(str(text or ""), start, end)
        if span:
            logger.info(f"[GRAPH] source text: {len(span)} chars from the user's message by its anchors")
            plan.source_text = span
            return
    kept = "the planner's copy" if (plan.source_text or "").strip() else "the whole message"
    if kept == "the whole message":
        # Never an empty source: the whole message (its request too) beats writing from nothing.
        plan.source_text = str(state.get("_turn_message") or "")
    logger.warning(f"[GRAPH] source text anchors not found in the user's messages: {kept} kept")


__all__ = ["fill_source_text", "source_span"]
