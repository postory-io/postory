"""An edit whose writer handed the post back unchanged.

Split out of ``edits.py`` on the 500-line rule. A content edit (polish,
rewrite) that returns the post's own text is no edit: it must not stage a new
version (the merge would archive a copy of an identical post), charge, or reply
"Updated!". The test is structural — the same text once whitespace runs are
collapsed, part by part for a thread — never a reading of the words.
"""

from typing import Any, Optional

# How many identical results a content op accepts before it stops asking: the
# first is fed back once ("apply the change, or return it as is if it already
# holds"), the second is believed. Bounded by the loop's MAX_ATTEMPTS too.
MAX_UNCHANGED = 2


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def is_unchanged(
    current_text: str,
    thread_parts: Optional[list[str]],
    content: str,
    new_parts: Optional[list[str]],
) -> bool:
    """The writer's result is the post as it stands, whitespace aside."""
    before = thread_parts if thread_parts else [current_text]
    after = new_parts if thread_parts and new_parts else [content]
    return [_norm(t) for t in before] == [_norm(t) for t in after]


def unchanged_feedback(instruction: str) -> str:
    """What the writer is told after it returned the post unchanged."""
    return (
        "Your text is identical to the original post — nothing was changed. "
        f"Apply the requested change: {instruction}\n"
        "Only if the post ALREADY fully satisfies that instruction as it stands, return "
        "it unchanged again."
    )


def unchanged_result(post_id: str, already_fits: bool, change: str = "") -> dict[str, Any]:
    """The op's result: no version staged. ``already_fits``: the user named a
    character limit and the post was already within it. ``change``: the planner's
    short note of the asked change ("shorter hook"), for the reply's reason."""
    return {"success": True, "kind": "unchanged", "post_id": post_id, "already_fits": already_fits,
            "change": " ".join(str(change or "").split()).rstrip(".")}


def unchanged_summary(state: Any, results: list[dict[str, Any]]) -> dict[str, Any]:
    """The summary fields for unchanged ops (empty when there are none): their
    count, their board numbers (1-based, as the user sees them), whether every
    one already fit the limit the user named, and the asked change when one."""
    unchanged = [r for r in results if r.get("success") and r.get("kind") == "unchanged"]
    if not unchanged:
        return {}
    ids = [p.get("id") for p in (state.get("posts") or [])]
    positions = sorted({ids.index(r["post_id"]) + 1 for r in unchanged if r.get("post_id") in ids})
    changes = list(dict.fromkeys(r.get("change") for r in unchanged if r.get("change")))
    return {
        "unchanged": len(unchanged),
        "unchanged_positions": positions,
        "unchanged_fits": all(r.get("already_fits") for r in unchanged),
        **({"unchanged_change": changes[0]} if len(changes) == 1 else {}),
    }


#: What to try next after a rewrite came back the same: the user's next step, never a rephrase.
NEXT_STEP = "Tell me what you'd like different — a new hook, another angle, a shorter take — and I'll change it."


def unchanged_message(summary: dict[str, Any], *, alone: bool) -> str:
    """The English reply (``alone``: nothing else changed) or note for unchanged posts: the real
    reason — the writer, asked again, kept the post as already doing what was asked — and
    the next step ("try saying how you'd like it different" read as the user's fault)."""
    count = int(summary.get("unchanged") or 0)
    fits = bool(summary.get("unchanged_fits"))
    one = count == 1
    positions = summary.get("unchanged_positions") or []
    if len(positions) == 1:
        subject = f"Post {positions[0]}"
    elif positions:
        subject = f"Posts {', '.join(str(p) for p in positions[:-1])} and {positions[-1]}"
    else:
        subject = "That post" if one else "Those posts"
    single = one or len(positions) == 1
    change = summary.get("unchanged_change")
    asked = f" ({change})" if change else ""
    if alone:
        if fits:
            return ("That post already fits that limit — nothing changed." if one
                    else "Those posts already fit that limit — nothing changed.")
        does = "already does" if single else "already do"
        return f"{subject} {does} what you asked{asked}, so I left {'it as it was' if single else 'them as they were'}. {NEXT_STEP}"
    stayed = f"{subject} stayed the same" if positions else (
        "One post stayed the same" if one else f"{count} posts stayed the same")
    if fits:
        reason = "it already fits that limit." if one else "they already fit that limit."
    else:
        reason = f"{'it already does' if one else 'they already do'} what you asked{asked}."
    return f"{stayed} — {reason}"
