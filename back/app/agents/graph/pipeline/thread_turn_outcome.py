"""What a thread edit's turn says when it asked for the web, and when its operations changed
nothing.

QA: "Search the web and add a GitHub link under every plugin..." on the thread-edit path
came back, in 2 of 5 runs, as one sentence ("No GitHub link is known for ... so they have
none.") with no word that no search ran; and "Split part 1 into two parts" on a one-sentence
part said "Updated!" over an unchanged thread, and charged. The web ask is the planner's
structured ``web_requested``; "changed nothing" compares the posts' parts before and after,
both stored data.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline.turn_notes import EDIT_WEB_NOTHING, EDIT_WEB_OFF_NOTE, EDIT_WEB_UNCHANGED
from app.agents.tools.post_core import current_parts

# The one re-plan of a web ask planned with nothing to add.
ADD_KNOWN_FEEDBACK = (
    "\n\n## Re-plan: add what you know\n"
    "You returned no operations for a request to add to the thread. No web search runs here, "
    "so add from what you know (Links from what you know): every item whose link or detail "
    "you are confident of gets it with an edit op, and shortfall names only the items left "
    "without one. Return no operations again only if you are confident of none."
)


def web_ask_said(plan: Optional[ThreadEditPlan], output: dict[str, Any]) -> dict[str, Any]:
    """The turn's outcome with the web ask's note on it, whatever happened: applied, partial
    or nothing (an error or unchanged reply)."""
    if plan is None or not plan.web_requested:
        return output
    out = dict(output)
    error = out.get("error")
    if error:
        if error != EDIT_WEB_UNCHANGED:  # that reply already says it
            out["error"] = f"{error}\n\n{EDIT_WEB_NOTHING}"
        return out
    note = EDIT_WEB_OFF_NOTE if out.get("updated") else EDIT_WEB_NOTHING
    out["notes"] = [*(out.get("notes") or []), note]
    return out


def parts_of(state: Any, post_ids: list[str]) -> dict[str, list[str]]:
    """Each post's parts as they stand (a snapshot to compare after the operations)."""
    posts = {p.get("id"): p for p in state.get("posts") or []}
    return {pid: list(current_parts(posts[pid])) for pid in post_ids if pid in posts}


def changed_nothing(state: Any, before: dict[str, list[str]], turn_stamp: str) -> bool:
    """True when every post the operations touched holds the parts it held before; then this
    turn's history snapshots of them are dropped, so no version is kept."""
    from app.agents.tools.post_core import current_part_delays

    posts = {p.get("id"): p for p in state.get("posts") or []}
    for old in state.get("archived_posts") or []:
        if old.get("archived_at") == turn_stamp and old.get("original_post_id") in before:
            current = posts.get(old["original_post_id"], {})
            if current_part_delays(old) != current_part_delays(current):
                return False
    if parts_of(state, list(before)) != before:
        return False
    state["archived_posts"] = [
        p for p in state.get("archived_posts") or []
        if not (p.get("archived_at") == turn_stamp and p.get("original_post_id") in before)
    ]
    return True


NO_THREAD = "There is no thread post to edit in this chat."
#: A move or swap of text between a thread and another post (the planner's ``between_posts``):
#: two posts change, which a thread edit cannot do — said plainly, nothing charged,
#: never a part overwritten with the other post's text.
BETWEEN_POSTS = (
    "Nothing was changed: I can't move or swap text between a thread and another post in one "
    "step. Ask for each post's change on its own — what to remove from one, what to add to the other."
)
NOTHING_CHANGED = (
    "Nothing was changed in your thread: I couldn't tell what to change. Try rephrasing — "
    "name the part and what you'd like different."
)


def nothing_planned(state: Any) -> str:
    """The reply to a plan with no operations, no shortfall and no web ask: a thread
    on the board (the selected post, else any) was left as it is; "no thread" only when the
    board holds none. Read off the posts' parts, never the message."""
    posts = [p for p in state.get("posts") or [] if p.get("id")]
    selected = state.get("selected_post_id")
    if selected:
        posts = [p for p in posts if p["id"] == selected]
    return NOTHING_CHANGED if any(len(current_parts(p)) > 1 for p in posts) else NO_THREAD
