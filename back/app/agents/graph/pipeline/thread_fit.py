"""A thread that must fit a per-part cap: more parts, never a dead end.

A free X account (280 per part) asking for a thread of a 10-item list failed all
five writer attempts on the per-part check and the user got "Failed: could not
fit post within character limit." with nothing saved. A thread can always carry
more: this module holds what the create loop says to the writer then, the last
resort when every attempt still ran over (split the long parts where they break
naturally), and the lines that tell the user what differs from what they asked.

The edit side lives here too: a thread edit under the built-in 500 default (no
account, no platform, no limit) is never re-planned for it, but a part it leaves
past that default is named in the reply instead of a bare "Updated!".
"""

from typing import Any, Optional

from app.agents.graph.pipeline.planner import DEFAULT_MAX_CHARS, stored_char_limit
from app.agents.tools.post_limits import resolve_char_limit
from app.services.sessions.part_split import MAX_THREAD_PARTS as MAX_THREAD_PARTS
from app.services.sessions.part_split import split_to_fit as split_to_fit

# Rejections of a user-fixed part count before the writer may add parts to fit.
RELAX_AFTER = 2


def more_parts_feedback(cap: int, parts: Optional[int], relaxed: bool) -> str:
    """What the writer is told after a part ran over the cap, when more parts may carry it."""
    if parts is not None and relaxed:
        return (
            f"\n{parts} parts cannot hold everything within {cap} characters each. You MAY use more "
            f"parts than {parts} (at most {MAX_THREAD_PARTS}): move the overflow into new parts and "
            "keep every item — or tighten the wording. Every part must fit."
        )
    if parts is not None:
        return ""
    return (
        "\nThe part count is yours to choose: rather than cutting items, split the long part's "
        f"text across MORE parts (at most {MAX_THREAD_PARTS}), each within {cap} characters, "
        "and keep every item."
    )


def fit_note(asked: Optional[int], got: int, cap: int, split: bool, words: bool = False) -> str:
    """The line under the reply saying what differs from the request (English; finalize
    localizes it). ``words``: the user asked to keep every word of their text (kept_words)."""
    lines = []
    if asked is not None and got != asked and words:
        lines.append(f"You asked for {asked} parts; to keep every word within {cap} characters "
                     f"per part, this thread has {got}.")
    elif asked is not None and got != asked:
        lines.append(
            f"You asked for {asked} parts; to keep every part within {cap} characters "
            f"and nothing left out, this thread has {got}."
        )
    if split:
        lines.append(
            f"Some parts ran past {cap} characters, so they were split where they break — "
            "check the joins before you post."
        )
    return " ".join(lines)


def over_default_entries(
    state: Any, post_id: str, parts: Optional[list[str]], written: set[str],
) -> list[dict[str, Any]]:
    """The parts of thread ``post_id`` (``parts``: as this turn leaves it) that this turn
    wrote and that run past the built-in default maximum, when nothing else caps it (no
    platform, no configured or post-type limit, no limit of its own):
    [{"post": board number or None, "part": n, "length": l}], 1-based."""
    from app.agents.tools.post_limits import content_platform_for_turn
    from app.agents.tools.thread_limits import premium_x_account, thread_part_cap, thread_part_length

    posts = [p for p in state.get("posts") or [] if p.get("id")]
    post = next((p for p in posts if p["id"] == post_id), None)
    parts = [p for p in parts or [] if p]
    if post is None or len(parts) < 2 or thread_part_cap(state, post_id)[0] is not None:
        return []
    if premium_x_account(state, post):
        return []  # a paid X account has no default maximum
    platform = content_platform_for_turn(state, post)
    # A stored limit the text is over caps nothing any more.
    if resolve_char_limit(state, stored_char_limit(state, post), platform, post)[0] is not None:
        return []
    ids = [p["id"] for p in posts]
    board = ids.index(post_id) + 1 if len(ids) > 1 else None
    found = []
    for index, text in enumerate(parts, 1):
        length = thread_part_length(state, post_id, text)
        if text.rstrip() in written and length > DEFAULT_MAX_CHARS:
            found.append({"post": board, "part": index, "length": length})
    return found


def over_default_line(over: list[dict[str, Any]], lead: str = "Updated — ") -> str:
    """The reply's head when an edit left parts past the default (English); "" for none.
    ``lead``: its opening ("Heads-up: " after a line that already says what changed)."""
    if not over:
        return ""
    def where(entry: dict[str, Any]) -> str:
        post = f"post {entry['post']}, " if entry.get("post") else ""
        return f"{post}part {entry['part']} ({entry['length']} characters)"

    listed = ", ".join(where(e) for e in over)
    verb = "is" if len(over) == 1 else "are"
    return (
        f"{lead}{listed} {verb} longer than the default maximum of {DEFAULT_MAX_CHARS}. "
        "Give me a character limit or pick an account and I'll hold to it."
    )
