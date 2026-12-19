"""An ``op="replace"`` the planner scoped to ONE piece of the post is an edit of that piece.

``replace`` stores the user's dictated words as the whole text (``edits._run_replace``). On ``replace "A" with "B"``
the planner wrote ``op="replace"`` with the user's message as its text, and the 437-character post became the
99-character message. Its own ``edit_reach`` says what the op changes: "part" or "move" is no
whole-text replacement, so the op runs as a polish — the edit that keeps every other word (``edit_keep``). By the
structured field alone; a "whole" replace is stored as before.
"""

from __future__ import annotations

import logging
from typing import Any

from app.agents.graph.pipeline.schemas import EditOperation

logger = logging.getLogger(__name__)


def _with_message(state: Any, op: EditOperation) -> str:
    """The polish's instruction: the replace's words may be the new piece alone, which does not say what it takes
    the place of, so the user's message goes with it. A move's is self-contained: its message names another post."""
    words, message = op.instruction.strip(), str(state.get("_turn_message") or "").strip()
    if op.edit_reach != "part" or not message or "".join(message.split()) in "".join(words.split()):
        return op.instruction
    return (f"put these words in, word for word, at the one place of the post the user's message names: {words}\n"
            f"The user's message, for what they take the place of — do only what it asks of this post's text: {message}")


def piece_replaces_as_polish(state: Any, operations: list[EditOperation]) -> list[EditOperation]:
    """``operations`` with each replace of one piece as the polish it is."""
    out = []
    for op in operations:
        if op.op == "replace" and op.keeps_rest:
            logger.info(f"[GRAPH:edit] replace of one piece ({op.edit_reach}) of {op.post_id}: runs as a polish")
            op = op.model_copy(update={"op": "polish", "instruction": _with_message(state, op)})
        out.append(op)
    return out


__all__ = ["piece_replaces_as_polish"]
