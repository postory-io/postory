"""Split a post's parts where they break so each fits a per-part cap.

Pure text work, no agent stack: the writer loop's last resort (``thread_fit``,
``kept_words``) and the Studio card's "split to fit" (``post_fit``) both use it.
Measured the way the platform counts (``services/post_length``: X weighs a link 23).
"""

import re
from typing import Callable, Optional

# The most parts a thread publishes (``post_delivery_validation.MAX_PARTS``).
MAX_THREAD_PARTS = 25

# Where a long part may break, most natural first; the last resort is a hard cut.
_BREAKS = (re.compile(r"(?<=\n)\n+"), re.compile(r"(?<=\n)"), re.compile(r"(?<=[.!?…;:])\s+"),
           re.compile(r"\s+"))


def _counted(platform: Optional[str]) -> Optional[str]:
    name = (platform or "").casefold()
    return "x" if name in {"x", "twitter"} else name or None


def split_part(text: str, cap: int, platform: Optional[str]) -> list[str]:
    """``text`` as one or more pieces, each within ``cap`` (empty pieces dropped)."""
    from app.services.post_length import post_length

    counted = _counted(platform)

    def length(piece: str) -> int:
        return post_length(counted, piece)

    return [p for p in _split(text.strip(), cap, length, 0) if p.strip()]


def split_to_fit(parts: list[str], cap: int, platform: Optional[str]) -> Optional[list[str]]:
    """``parts`` with each one over ``cap`` split where it breaks naturally (a blank
    line, a line, a sentence, a word; a hard cut only for one longer word); None
    when the result would pass the thread's part maximum."""
    fitted = [piece for part in parts for piece in split_part(part, cap, platform)]
    return fitted if len(fitted) <= MAX_THREAD_PARTS else None


def _split(text: str, cap: int, length: Callable[[str], int], level: int) -> list[str]:
    if length(text) <= cap:
        return [text]
    if level >= len(_BREAKS):
        cut = cap
        while cut > 1 and length(text[:cut]) > cap:
            cut -= 1
        return [text[:cut], *_split(text[cut:], cap, length, level)]
    pieces = [p for p in _BREAKS[level].split(text) if p.strip()]
    if len(pieces) < 2:
        return _split(text, cap, length, level + 1)
    joiner = "\n\n" if level == 0 else ("\n" if level == 1 else " ")
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        piece = piece.strip()
        candidate = f"{current}{joiner}{piece}" if current else piece
        if length(candidate) <= cap:
            current = candidate
            continue
        if current:
            chunks.append(current)
        if length(piece) <= cap:
            current = piece
        else:
            *head, current = _split(piece, cap, length, level + 1)
            chunks.extend(head)
    if current:
        chunks.append(current)
    return chunks
