"""A chat's rail title, taken from its first message.

Shared by session creation (``create.py``) and the first send into an unnamed
session (``chat.py``).

The title used to be ``message[:40]``, which cut mid-word: "my X account got
banned yesterday, what". Now it stops at the last word boundary inside the same
limit and says it was cut with "…"; the limit (ellipsis included) is unchanged.
"""

from __future__ import annotations

SESSION_NAME_MAX = 40
_ELLIPSIS = "…"
# Trailing punctuation a cut would otherwise leave dangling before the "…".
_DANGLING = " \t,;:.-—–"


def session_title(text: str, limit: int = SESSION_NAME_MAX) -> str:
    """``text`` with its whitespace runs collapsed, cut to at most ``limit``
    characters at a word boundary, ending in "…" only when it was cut.

    A single word longer than the limit has no boundary to cut at, so it is cut
    where the limit falls — still with the "…".
    """
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    room = flat[: limit - len(_ELLIPSIS)]
    # A boundary right at the cut: the next character starts a new word.
    if flat[len(room)] != " ":
        space = room.rfind(" ")
        if space > 0:
            room = room[:space]
    return room.rstrip(_DANGLING) + _ELLIPSIS
